"""Nós de memória: pedidos explícitos do cliente e atualização no fim do turno."""

import logging

from langgraph.runtime import Runtime

from self_service_agent.contracts.memory import (
    ConversationSummary,
    CustomerMemories,
    MemoryDraft,
    ResolvedIssue,
)
from self_service_agent.contracts.triage import Intent
from self_service_agent.graph.history import last_user_message, messages_to_summarize
from self_service_agent.graph.routing import BUDGET_EXHAUSTED, LLM_UNAVAILABLE, TOOL_FAILURE
from self_service_agent.graph.runtime import customer_memory
from self_service_agent.graph.state import Json, SupportContext, SupportState
from self_service_agent.graph.usage import add_usage, can_call_llm
from self_service_agent.llm.gateway import LLMOutputInvalid, LLMUnavailable, LLMUsage
from self_service_agent.llm.prompts import MEMORY_SYSTEM, SUMMARY_SYSTEM

logger = logging.getLogger(__name__)


async def manage_memory(state: SupportState, runtime: Runtime[SupportContext]) -> SupportState:
    """O cliente falou da própria memória. Grava antes de responder.

    A resposta só pode dizer "apaguei" depois de apagar. Se não der, um humano assume.
    """
    context = runtime.context
    if not can_call_llm(state, context.limits):
        return {"route": "handoff", "escalation": BUDGET_EXHAUSTED.model_dump(mode="json")}
    unavailable: SupportState = {
        "route": "handoff",
        "escalation": LLM_UNAVAILABLE.model_dump(mode="json"),
    }
    try:
        draft, usage = await _extract(state, context)
    except LLMUnavailable:
        return unavailable
    except LLMOutputInvalid as error:
        return add_usage(unavailable, state, error.usage)

    memory = customer_memory(runtime)
    try:
        changed = await memory.apply(draft)
        memories = await memory.load(max_issues=context.limits.max_resolved_issues)
    except Exception:
        logger.exception("falha ao atualizar a memória do cliente")
        failed: SupportState = {
            "route": "handoff",
            "escalation": TOOL_FAILURE.model_dump(mode="json"),
        }
        return add_usage(failed, state, usage)
    update: SupportState = {
        "route": "compose_response",
        "memories": memories.model_dump(mode="json"),
        "memory_update": changed.model_dump(mode="json"),
    }
    return add_usage(update, state, usage)


async def persist_memory(state: SupportState, runtime: Runtime[SupportContext]) -> SupportState:
    """Fim do turno: preferências ditas de passagem, dúvida respondida e resumo.

    A resposta já foi montada, então nada aqui derruba o turno: uma falha é registrada e
    o resumo é tentado de novo no turno seguinte.
    """
    update: SupportState = {}
    issue_allowed = True
    if state.get("memory_update") is None and _mentions_preferences(state):
        try:
            issue_allowed = await _save_preferences(state, update, runtime)
        except Exception:
            logger.exception("falha ao gravar preferências do cliente")

    issue = resolved_issue(state, runtime.context)
    if issue is not None and issue_allowed:
        try:
            await customer_memory(runtime).remember_issue(issue)
        except Exception:
            logger.exception("falha ao gravar a dúvida respondida")

    await _summarize(state, update, runtime.context)
    return update


def resolved_issue(state: SupportState, context: SupportContext) -> ResolvedIssue | None:
    """Só respostas com citação contam: o título vem da base, e nenhum dado de fatura ou
    de contrato entra na memória."""
    result = state.get("specialist_result")
    if result is None or result["kind"] != "answer" or not result["citations"]:
        return None
    main = result["citations"][0]
    return ResolvedIssue(
        article_id=main["article_id"], title=main["title"], answered_on=context.today()
    )


async def load_memories(runtime: Runtime[SupportContext]) -> Json:
    """Sem a memória, o atendimento segue: ela só ajusta a forma da resposta."""
    try:
        memories = await customer_memory(runtime).load(
            max_issues=runtime.context.limits.max_resolved_issues
        )
    except Exception:
        logger.exception("falha ao ler a memória do cliente")
        memories = CustomerMemories()
    return memories.model_dump(mode="json")


def _mentions_preferences(state: SupportState) -> bool:
    triage = state.get("triage")
    return triage is not None and (
        triage["intent"] == Intent.PREFERENCES or Intent.PREFERENCES in triage["secondary_intents"]
    )


async def _save_preferences(
    state: SupportState, update: SupportState, runtime: Runtime[SupportContext]
) -> bool:
    """Devolve False se o cliente pediu para esquecer o que já perguntou."""
    if not can_call_llm(state, runtime.context.limits):
        logger.warning("orçamento esgotado: preferências do turno não foram gravadas")
        return True
    try:
        draft, usage = await _extract(state, runtime.context)
    except LLMUnavailable:
        logger.warning("modelo indisponível: preferências do turno não foram gravadas")
        return True
    except LLMOutputInvalid as error:
        logger.warning("extração inválida: preferências do turno não foram gravadas")
        add_usage(update, state, error.usage)
        return True
    add_usage(update, state, usage)
    changed = await customer_memory(runtime).apply(draft)
    update["memory_update"] = changed.model_dump(mode="json")
    return not {"resolved_issue", "all"} & set(changed.forgotten)


async def _extract(state: SupportState, context: SupportContext) -> tuple[MemoryDraft, LLMUsage]:
    """Só a mensagem atual é lida. Reler o histórico traria de volta o que foi apagado."""
    return await context.llm.parse(
        alias="memory",
        messages=[
            {"role": "system", "content": MEMORY_SYSTEM},
            {"role": "user", "content": last_user_message(state) or ""},
        ],
        schema=MemoryDraft,
    )


async def _summarize(state: SupportState, update: SupportState, context: SupportContext) -> None:
    old = messages_to_summarize(state, context.limits)
    if not old:
        return
    so_far = state.copy()
    so_far.update(update)  # já conta a chamada da extração, se houve
    if not can_call_llm(so_far, context.limits):
        return
    previous = state.get("conversation_summary", "")
    lines = [f"{'Cliente' if m['role'] == 'user' else 'Nexo'}: {m['content']}" for m in old]
    content = f"<resumo_anterior>\n{previous or '(nenhum)'}\n</resumo_anterior>\n\n" + (
        "<mensagens>\n" + "\n".join(lines) + "\n</mensagens>"
    )
    try:
        result, usage = await context.llm.parse(
            alias="memory",
            messages=[
                {"role": "system", "content": SUMMARY_SYSTEM},
                {"role": "user", "content": content},
            ],
            schema=ConversationSummary,
        )
    except LLMUnavailable:
        logger.warning("modelo indisponível: o resumo fica para o próximo turno")
        return
    except LLMOutputInvalid as error:
        logger.warning("resumo inválido: fica para o próximo turno")
        add_usage(update, so_far, error.usage)
        return
    add_usage(update, so_far, usage)
    summary = result.summary.strip()[: context.limits.max_summary_chars]
    if summary:
        update["conversation_summary"] = summary
        update["summarized_messages"] = state.get("summarized_messages", 0) + len(old)
