"""Estado e contexto do grafo (§7.5 do plano).

O estado vai para o checkpoint e guarda só tipos JSON (D6): cada dicionário é o
`model_dump(mode="json")` de um contrato. Identidade e dependências ficam no contexto,
que é passado a cada execução e nunca é gravado.
"""

import operator
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Annotated, Any, Literal, TypedDict
from uuid import UUID

from self_service_agent.domain.models import UserRole
from self_service_agent.domain.services import DomainServices
from self_service_agent.llm.gateway import LLMGateway
from self_service_agent.policy.limits import TurnLimits
from self_service_agent.rag.search import KnowledgeBase

Json = dict[str, Any]

# Destinos possíveis depois de um nó de decisão.
Route = Literal[
    "triage",
    "knowledge_agent",
    "billing_agent",
    "access_agent",
    "manage_memory",
    "evaluate_policy",
    "request_approval",
    "await_approval",
    "revalidate_action",
    "execute_action",
    "handoff",
    "compose_response",
]
InputRejection = Literal["empty", "too_long"]


class ChatMessage(TypedDict):
    role: Literal["user", "assistant"]
    content: str  # mensagens do usuário são gravadas já mascaradas


class TurnInput(TypedDict):
    """O que quem chama o grafo envia a cada turno."""

    turn_id: str
    user_input: str


class SupportState(TypedDict, total=False):
    # Persistem entre turnos.
    messages: Annotated[list[ChatMessage], operator.add]
    clarification_count: int
    conversation_summary: str
    summarized_messages: int  # quantas mensagens, do início, o resumo já cobre

    # Entrada do turno.
    turn_id: str
    user_input: str

    # Campos do turno: load_context zera todos (ver TURN_DEFAULTS).
    memories: Json | None  # CustomerMemories
    memory_update: Json | None  # MemoryUpdate
    input_rejection: InputRejection | None
    triage: Json | None  # TriageResult
    route: Route | None
    clarification: str | None  # pergunta a fazer ao cliente
    specialist_result: Json | None  # SpecialistResult
    policy: Json | None  # PolicyDecision
    action_preview: Json | None  # {"before": ..., "after": ...}, lidos do banco
    approval: Json | None  # ApprovalRequest
    approval_decision: Json | None  # ApprovalDecision
    action_refusal: Json | None  # ActionRefusal
    execution: Json | None  # ExecutionResult
    escalation: Json | None  # Escalation
    handoff: Json | None  # Handoff
    reply: Json | None  # TurnReply
    llm_usage: list[Json]  # LLMUsage de cada chamada do turno
    turn_cost_usd: float
    turn_llm_calls: int


TURN_DEFAULTS: SupportState = {
    "memories": None,
    "memory_update": None,
    "input_rejection": None,
    "triage": None,
    "route": None,
    "clarification": None,
    "specialist_result": None,
    "policy": None,
    "action_preview": None,
    "approval": None,
    "approval_decision": None,
    "action_refusal": None,
    "execution": None,
    "escalation": None,
    "handoff": None,
    "reply": None,
    "llm_usage": [],
    "turn_cost_usd": 0.0,
    "turn_llm_calls": 0,
}


@dataclass(frozen=True)
class SupportContext:
    """Quem fala e com o que o grafo conta. Não é persistido no checkpoint."""

    tenant_id: UUID
    user_id: UUID
    role: UserRole
    llm: LLMGateway
    services: DomainServices
    kb: KnowledgeBase
    limits: TurnLimits = field(default_factory=TurnLimits)
    # Data de hoje para prompts e ferramentas. Os testes fixam uma data.
    today: Callable[[], date] = date.today
    now: Callable[[], datetime] = lambda: datetime.now(UTC)
