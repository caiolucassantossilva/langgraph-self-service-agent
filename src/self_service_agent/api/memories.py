"""Rotas da memória de longo prazo de quem está autenticado."""

from fastapi import APIRouter

from self_service_agent.api.auth import Customer
from self_service_agent.api.deps import Services
from self_service_agent.api.errors import problems
from self_service_agent.contracts.identity import Principal
from self_service_agent.contracts.memory import CustomerMemories, MemoryDraft
from self_service_agent.memory.store import CustomerMemory

router = APIRouter(prefix="/v1/me/memories", tags=["memories"])

MAX_ISSUES = 100


def _memory(services: Services, customer: Principal) -> CustomerMemory:
    assert customer.tenant_id is not None  # noqa: S101  # só operadores não têm cliente
    return CustomerMemory(services.store, tenant_id=customer.tenant_id, user_id=customer.user_id)


@router.get("", responses=problems(403))
async def get_memories(services: Services, customer: Customer) -> CustomerMemories:
    """Tudo o que o atendimento lembra sobre a pessoa."""
    return await _memory(services, customer).load(max_issues=MAX_ISSUES)


@router.delete("", status_code=204, responses=problems(403))
async def delete_memories(services: Services, customer: Customer) -> None:
    """Apaga todas as memórias de longo prazo. As conversas continuam."""
    await _memory(services, customer).apply(
        MemoryDraft(language=None, response_style=None, product_focus=None, forget=["all"])
    )
