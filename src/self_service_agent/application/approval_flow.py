"""Liga a decisão gravada no banco à retomada do grafo.

A ordem é sempre: gravar a decisão, retomar, marcar como retomada. Uma queda em qualquer
ponto deixa a decisão gravada com `resumed_at` nulo, e `reconcile` termina o trabalho.
"""

import logging
from collections.abc import Awaitable, Callable
from typing import Literal
from uuid import UUID

from self_service_agent.domain.errors import ApprovalExpired
from self_service_agent.graph.builder import SupportGraph
from self_service_agent.graph.conversation import Conversation, TurnResult
from self_service_agent.graph.state import SupportContext
from self_service_agent.infra.approvals import ApprovalService

logger = logging.getLogger(__name__)

# Recebe tenant e usuário do solicitante e monta o contexto dele.
ContextFactory = Callable[[UUID, UUID], Awaitable[SupportContext]]


class ApprovalFlow:
    def __init__(
        self, graph: SupportGraph, approvals: ApprovalService, make_context: ContextFactory
    ) -> None:
        self._graph = graph
        self._approvals = approvals
        self._make_context = make_context

    async def decide(
        self,
        approval_id: UUID,
        *,
        actor_id: UUID,
        decision: Literal["approved", "rejected"],
        payload_hash: str,
        reason: str | None = None,
    ) -> TurnResult | None:
        """Decide e retoma. None se outro processo já está retomando a conversa."""
        try:
            await self._approvals.decide(
                approval_id,
                actor_id=actor_id,
                decision=decision,
                payload_hash=payload_hash,
                reason=reason,
            )
        except ApprovalExpired:
            await self.resume(approval_id)  # o cliente precisa saber que o prazo acabou
            raise
        return await self.resume(approval_id)

    async def resume(self, approval_id: UUID) -> TurnResult | None:
        async with self._approvals.resuming(approval_id) as record:
            if record is None:
                return None
            # O grafo continua como o solicitante. Quem decidiu fica em `decided_by`.
            context = await self._make_context(record.tenant_id, record.requester_id)
            conversation = Conversation(self._graph, context, str(record.conversation_id))
            return await conversation.resume(approval_id, record.decision)

    async def reconcile(self) -> int:
        """Expira o que venceu e retoma decisões que ficaram para trás.

        Deve rodar de tempos em tempos e quando o processo sobe.
        """
        await self._approvals.expire_due()
        resumed = 0
        for record in await self._approvals.list_not_resumed():
            try:
                if await self.resume(record.request.approval_id) is not None:
                    resumed += 1
            except Exception:  # uma conversa com problema não impede as outras
                logger.exception("falha ao retomar a aprovação %s", record.request.approval_id)
        return resumed
