"""Quem faz uma requisição."""

from uuid import UUID

from self_service_agent.contracts.base import Contract
from self_service_agent.domain.models import UserRole


class Principal(Contract):
    """Pessoa autenticada. `tenant_id` é nulo só para operadores, que são da Nexo."""

    user_id: UUID
    tenant_id: UUID | None
    role: UserRole

    @property
    def is_operator(self) -> bool:
        return self.role is UserRole.SUPPORT_OPERATOR
