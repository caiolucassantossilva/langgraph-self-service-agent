"""Subgrafo genérico de especialista: modelo e ferramentas em laço.

    START -> call_model -> run_tools -> call_model -> ... -> END

O laço termina quando o modelo responde em texto (Answer), chama uma ferramenta
terminal (NeedsInfo ou Proposes) ou bate um limite (CannotResolve). O histórico do
laço, com as chamadas de ferramentas, fica no estado do subgrafo e não vaza para o
grafo principal (§7.5): só o resultado e o uso do modelo voltam.
"""

import json
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from pydantic import ValidationError

from self_service_agent.contracts.actions import ActionProposal
from self_service_agent.contracts.memory import CustomerMemories
from self_service_agent.contracts.specialist import (
    Answer,
    CannotResolve,
    NeedsInfo,
    Proposes,
    SpecialistResult,
)
from self_service_agent.graph.history import project_history
from self_service_agent.graph.runtime import current_thread_id
from self_service_agent.graph.specialists.result import memories_of, set_result
from self_service_agent.graph.specialists.tools import (
    ASK_CUSTOMER,
    ASK_CUSTOMER_DEFINITION,
    AskCustomer,
    Json,
    ProposalTool,
    ReadTool,
    ToolContext,
    describe_errors,
)
from self_service_agent.graph.state import ChatMessage, Route, SupportContext
from self_service_agent.graph.usage import add_usage, can_call_llm
from self_service_agent.llm.gateway import LLMOutputInvalid, LLMUnavailable, Message

logger = logging.getLogger(__name__)

NextStep = Literal["run_tools", "call_model", "done"]


class AgentInput(TypedDict, total=False):
    """O que o subgrafo lê do grafo principal."""

    turn_id: str
    messages: list[ChatMessage]
    conversation_summary: str
    summarized_messages: int
    memories: Json | None
    llm_usage: list[Json]
    turn_cost_usd: float
    turn_llm_calls: int


class AgentOutput(TypedDict, total=False):
    """O que volta para o grafo principal."""

    specialist_result: Json | None
    route: Route | None
    escalation: Json | None
    llm_usage: list[Json]
    turn_cost_usd: float
    turn_llm_calls: int


class AgentState(AgentInput, AgentOutput, total=False):
    agent_messages: list[Message]  # formato da OpenAI, com as chamadas de ferramentas
    agent_steps: int  # chamadas ao modelo neste laço
    next_step: NextStep


@dataclass(frozen=True)
class AgentSpec:
    name: str
    system_prompt: Callable[[str, CustomerMemories], str]  # data de hoje formatada e memória
    read_tools: Sequence[ReadTool[Any]]
    proposals: Sequence[ProposalTool]


AgentGraph = CompiledStateGraph[AgentState, SupportContext, AgentInput, AgentOutput]


def build_tool_agent(spec: AgentSpec) -> AgentGraph:
    read_tools = {tool.name: tool for tool in spec.read_tools}
    proposals = {tool.name: tool for tool in spec.proposals}
    definitions = [
        *(tool.definition() for tool in spec.read_tools),
        *(tool.definition() for tool in spec.proposals),
        ASK_CUSTOMER_DEFINITION,
    ]

    async def call_model(state: AgentState, runtime: Runtime[SupportContext]) -> AgentState:
        context = runtime.context
        messages = state.get("agent_messages") or [
            {
                "role": "system",
                "content": spec.system_prompt(
                    context.today().strftime("%d/%m/%Y"), memories_of(state.get("memories"))
                ),
            },
            *project_history(state, context.limits),
        ]
        steps = state.get("agent_steps", 0)
        if steps >= context.limits.max_agent_steps or not can_call_llm(state, context.limits):
            return _finish(CannotResolve(kind="cannot_resolve", reason="step_limit"))

        try:
            reply, usage = await context.llm.chat(
                alias="specialist", messages=messages, tools=definitions
            )
        except LLMUnavailable:
            return _finish(CannotResolve(kind="cannot_resolve", reason="llm_unavailable"))
        except LLMOutputInvalid as error:
            failed = _finish(CannotResolve(kind="cannot_resolve", reason="llm_unavailable"))
            return add_usage(failed, state, error.usage)

        # D6: o checkpoint guarda só JSON. A mensagem volta intacta ao modelo, inclusive
        # blocos de raciocínio e assinaturas que alguns provedores exigem.
        reply = json.loads(json.dumps(reply))
        update: AgentState = {"agent_messages": [*messages, reply], "agent_steps": steps + 1}
        add_usage(update, state, usage)
        if reply.get("tool_calls"):
            update["next_step"] = "run_tools"
            return update
        answer = Answer(kind="answer", text=_text(reply.get("content")), citations=[])
        return _finish(answer, update)

    async def run_tools(state: AgentState, runtime: Runtime[SupportContext]) -> AgentState:
        context = runtime.context
        tool_context = ToolContext(context.tenant_id, context.services, context.today())
        messages = state["agent_messages"]
        results: list[Message] = []

        for call in messages[-1]["tool_calls"]:
            name = call["function"]["name"]
            arguments = call["function"].get("arguments") or "{}"

            if name == ASK_CUSTOMER or name in proposals:
                outcome = _terminal(name, arguments, proposals, state["turn_id"])
                if not isinstance(outcome, str):
                    return _finish(outcome)
                results.append(
                    _tool_message(call, {"error": "invalid_arguments", "details": outcome})
                )
            elif (tool := read_tools.get(name)) is not None:
                try:
                    data = await tool.call(arguments, tool_context)
                except Exception:
                    logger.exception("ferramenta %s falhou", name)
                    return _finish(CannotResolve(kind="cannot_resolve", reason="tool_failure"))
                results.append(_tool_message(call, data))
            else:
                results.append(_tool_message(call, {"error": f"ferramenta desconhecida: {name}"}))

        return {"agent_messages": [*messages, *results], "next_step": "call_model"}

    graph = StateGraph(
        AgentState,
        context_schema=SupportContext,
        input_schema=AgentInput,
        output_schema=AgentOutput,
    )
    graph.add_node("call_model", call_model)
    graph.add_node("run_tools", run_tools)
    graph.add_edge(START, "call_model")
    graph.add_conditional_edges("call_model", _next, {"run_tools": "run_tools", "done": END})
    graph.add_conditional_edges("run_tools", _next, {"call_model": "call_model", "done": END})
    return graph.compile(name=spec.name)


def _terminal(
    name: str, arguments: str, proposals: dict[str, ProposalTool], turn_id: str
) -> SpecialistResult | str:
    """Converte a chamada terminal em resultado, ou devolve a descrição do erro."""
    try:
        if name == ASK_CUSTOMER:
            question = AskCustomer.model_validate_json(arguments).question
            return NeedsInfo(kind="needs_info", question=question)
        draft = proposals[name].parse(arguments)
    except ValidationError as error:
        return describe_errors(error)
    except ValueError as error:  # JSON malformado
        return str(error)
    proposal = ActionProposal.from_draft(draft, thread_id=current_thread_id(), turn_id=turn_id)
    return Proposes(kind="proposal", proposal=proposal)


def _finish(result: SpecialistResult, update: AgentState | None = None) -> AgentState:
    finished = set_result(update if update is not None else AgentState(), result)
    finished["next_step"] = "done"
    return finished


def _next(state: AgentState) -> NextStep:
    return state.get("next_step", "done")


def _tool_message(call: Message, data: Json) -> Message:
    return {
        "role": "tool",
        "tool_call_id": call["id"],
        "content": json.dumps(data, ensure_ascii=False, default=str),
    }


def _text(content: Any) -> str:
    """O conteúdo costuma ser texto; alguns provedores mandam uma lista de partes."""
    if isinstance(content, list):
        return "".join(part.get("text", "") for part in content if isinstance(part, dict))
    return str(content or "").strip()
