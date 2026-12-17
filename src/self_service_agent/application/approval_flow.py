"""Liga a decisão gravada no banco à retomada do grafo.

A ordem é sempre: gravar a decisão, retomar, marcar como retomada. Uma queda em qualquer
ponto deixa a decisão gravada com `resumed_at` nulo, e `reconcile` termina o trabalho.
"""

import asyncio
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
        """Decide e retoma.

        None se a decisão foi gravada, mas a conversa ainda não continuou: outro processo a
        está usando ou a retomada falhou. A reconciliação termina o trabalho.
        """
        try:
            await self._approvals.decide(
                approval_id,
                actor_id=actor_id,
                decision=decision,
                payload_hash=payload_hash,
                reason=reason,
            )
        except ApprovalExpired:
            await self.try_resume(approval_id)  # o cliente precisa saber que o prazo acabou
            raise
        return await self.try_resume(approval_id)

    async def try_resume(self, approval_id: UUID) -> TurnResult | None:
        """Como `resume`, mas uma falha não esconde que a decisão já está gravada."""
        try:
            return await self.resume(approval_id)
        except Exception:
            logger.exception("falha ao retomar a aprovação %s", approval_id)
            return None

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
            # Uma conversa com problema não impede as outras.
            if await self.try_resume(record.request.approval_id) is not None:
                resumed += 1
        return resumed

    async def reconcile_forever(self, interval_seconds: float) -> None:
        while True:
            try:
                await self.reconcile()
            except Exception:  # ex.: banco fora do ar. A próxima volta tenta de novo.
                logger.exception("falha na reconciliação")
            await asyncio.sleep(interval_seconds)
