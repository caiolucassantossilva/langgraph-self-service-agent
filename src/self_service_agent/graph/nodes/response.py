"""Resposta final do turno, por template. Sem LLM, como o handoff.

O texto do especialista é repassado como veio; o resto é montado aqui.
"""

from pydantic import TypeAdapter

from self_service_agent.contracts.handoff import Handoff
from self_service_agent.contracts.memory import CustomerMemories, MemoryUpdate
from self_service_agent.contracts.specialist import (
    Answer,
    CannotResolve,
    NeedsInfo,
    Proposes,
    SpecialistResult,
)
from self_service_agent.contracts.triage import Intent, TriageResult
from self_service_agent.contracts.turn import TurnReply
from self_service_agent.graph.state import SupportState
from self_service_agent.memory.text import memory_reply

_SPECIALIST: TypeAdapter[SpecialistResult] = TypeAdapter(SpecialistResult)

REJECTED_EMPTY = "Não recebi nenhum texto. Como posso ajudar?"
REJECTED_TOO_LONG = (
    "Sua mensagem passou do limite de tamanho. Pode resumir o pedido em poucas frases?"
)
OUT_OF_SCOPE = (
    "Posso ajudar com dúvidas de uso do Nexo ERP, faturas, acessos e licenças. "
    "Esse assunto está fora do que consigo atender por aqui."
)


async def compose_response(state: SupportState) -> SupportState:
    reply = build_reply(state)
    return {
        "reply": reply.model_dump(mode="json"),
        "messages": [{"role": "assistant", "content": reply.message}],
    }


def build_reply(state: SupportState) -> TurnReply:
    if (raw_handoff := state.get("handoff")) is not None:
        handoff = Handoff.model_validate(raw_handoff)
        return _reply(
            "handed_off",
            "Transferi seu atendimento para a nossa equipe. "
            f"O número do chamado é {str(handoff.ticket_id)[:8].upper()}. "
            "Você receberá o retorno por aqui.",
        )
    if (rejection := state.get("input_rejection")) is not None:
        return _reply(
            "awaiting_user", REJECTED_EMPTY if rejection == "empty" else REJECTED_TOO_LONG
        )
    if (question := state.get("clarification")) is not None:
        return _reply("awaiting_user", question)
    if (raw_update := state.get("memory_update")) is not None:
        memories = CustomerMemories.model_validate(state.get("memories"))
        return _reply("completed", memory_reply(MemoryUpdate.model_validate(raw_update), memories))
    if (raw_result := state.get("specialist_result")) is not None:
        return _from_specialist(_SPECIALIST.validate_python(raw_result))
    raw_triage = state.get("triage")
    if raw_triage and TriageResult.model_validate(raw_triage).intent is Intent.OUT_OF_SCOPE:
        return _reply("completed", OUT_OF_SCOPE)
    raise RuntimeError("compose_response sem nada a responder")


def _from_specialist(result: SpecialistResult) -> TurnReply:
    match result:
        case Answer():
            return TurnReply(status="completed", message=result.text, citations=result.citations)
        case NeedsInfo():
            return _reply("awaiting_user", result.question)  # D8: pergunta encerra o turno
        case Proposes() | CannotResolve():
            # Estes resultados vão para handoff antes de chegar aqui.
            raise RuntimeError(f"resultado {result.kind!r} deveria ter passado pelo handoff")
    raise AssertionError(f"resultado desconhecido: {result!r}")  # pragma: no cover


def _reply(status: str, message: str) -> TurnReply:
    return TurnReply.model_validate({"status": status, "message": message, "citations": []})
