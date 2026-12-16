"""Especialista de conhecimento: busca na base e responde com citações validadas.

Não usa laço de ferramentas: o código busca primeiro e o modelo responde uma vez, com
os trechos no prompt. É mais barato e previsível, e a busca não depende de o modelo
decidir procurar (ADR 0005).

O modelo indica os trechos pelo número com que foram apresentados. Só números que
existem viram citação; sem citação válida, a resposta é descartada e o caso escala (E5).
"""

import logging

from langgraph.runtime import Runtime

from self_service_agent.contracts.specialist import (
    Answer,
    CannotResolve,
    Citation,
    KnowledgeDraft,
    SpecialistResult,
)
from self_service_agent.contracts.triage import TriageResult
from self_service_agent.domain.models import ComponentState, ServiceStatus
from self_service_agent.graph.history import last_user_message, project_history
from self_service_agent.graph.specialists.result import memories_of, set_result
from self_service_agent.graph.state import SupportContext, SupportState
from self_service_agent.graph.usage import add_usage, can_call_llm
from self_service_agent.llm.gateway import LLMOutputInvalid, LLMUnavailable, Message
from self_service_agent.llm.prompts import knowledge_system
from self_service_agent.rag.search import KbHit

logger = logging.getLogger(__name__)


async def knowledge_agent(state: SupportState, runtime: Runtime[SupportContext]) -> SupportState:
    context = runtime.context
    try:
        hits = await context.kb.search(search_query(state), limit=context.limits.kb_results)
        status = await context.services.service_status()
    except Exception:
        logger.exception("busca na base falhou")
        return _result(CannotResolve(kind="cannot_resolve", reason="tool_failure"))
    if not hits:  # nada passou do corte de evidência: nem vale chamar o modelo
        return _result(CannotResolve(kind="cannot_resolve", reason="no_evidence"))
    if not can_call_llm(state, context.limits):
        return _result(CannotResolve(kind="cannot_resolve", reason="step_limit"))

    messages: list[Message] = [
        {
            "role": "system",
            "content": knowledge_system(
                sources=format_sources(hits),
                status=format_status(status),
                memories=memories_of(state.get("memories")),
            ),
        },
        *project_history(state, context.limits),
    ]
    try:
        draft, usage = await context.llm.parse(
            alias="specialist", messages=messages, schema=KnowledgeDraft
        )
    except LLMUnavailable:
        return _result(CannotResolve(kind="cannot_resolve", reason="llm_unavailable"))
    except LLMOutputInvalid as error:
        failed = _result(CannotResolve(kind="cannot_resolve", reason="llm_unavailable"))
        return add_usage(failed, state, error.usage)
    return add_usage(_result(build_answer(draft, hits)), state, usage)


def search_query(state: SupportState) -> str:
    """A última mensagem e o resumo da triagem, que completa respostas curtas ("e no RH?")."""
    message = last_user_message(state)
    parts = [message] if message is not None else []
    if (raw := state.get("triage")) is not None:
        parts.append(TriageResult.model_validate(raw).summary)
    return "\n".join(parts)


def build_answer(draft: KnowledgeDraft, hits: list[KbHit]) -> SpecialistResult:
    citations: list[Citation] = []
    for number in dict.fromkeys(draft.sources):  # sem repetir, na ordem dada
        if 1 <= number <= len(hits):
            hit = hits[number - 1]
            citations.append(
                Citation(article_id=hit.article_id, chunk_id=hit.chunk_id, title=hit.title)
            )
        else:
            logger.warning("citação %s não corresponde a nenhum trecho apresentado", number)
    if not draft.grounded or not citations or not draft.answer.strip():
        return CannotResolve(kind="cannot_resolve", reason="no_evidence")
    return Answer(kind="answer", text=draft.answer.strip(), citations=citations)


def format_sources(hits: list[KbHit]) -> str:
    return "\n\n".join(
        f"[{number}] {hit.heading}\n{hit.content}" for number, hit in enumerate(hits, start=1)
    )


def format_status(status: list[ServiceStatus]) -> str:
    incidents = [s for s in status if s.state is not ComponentState.OPERATIONAL]
    if not incidents:
        return "Nenhum incidente em andamento."
    return "\n".join(f"- {s.component}: {s.state.value}. {s.message or ''}" for s in incidents)


def _result(result: SpecialistResult) -> SupportState:
    return set_result(SupportState(), result)
