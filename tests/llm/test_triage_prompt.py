"""O prompt da triagem com modelos reais, nas jornadas mais sensíveis a ele.

A avaliação completa, com dataset e métricas, é a Fase 9. Aqui só ficam os casos que
já falharam uma vez: em 15/12/2026, antes de uma regra no prompt, o flash-lite
classificou "Não funciona" como knowledge depois do primeiro esclarecimento.
"""

from uuid import UUID

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from self_service_agent.contracts.triage import Intent
from self_service_agent.domain.models import UserRole
from self_service_agent.domain.services import InMemoryDomainServices
from self_service_agent.graph.builder import build_graph
from self_service_agent.graph.conversation import Conversation
from self_service_agent.graph.state import SupportContext
from self_service_agent.llm.litellm_gateway import LiteLLMGateway, build_router
from self_service_agent.llm.models import Provider
from self_service_agent.settings import Settings

pytestmark = pytest.mark.llm

PROVIDERS = ["anthropic", "gemini"]


def conversation_with(provider: Provider) -> Conversation:
    settings = Settings()
    key = settings.anthropic_api_key if provider == "anthropic" else settings.gemini_api_key
    if key is None:
        pytest.skip(f"sem chave para {provider}")
    context = SupportContext(
        tenant_id=UUID(int=1),
        user_id=UUID(int=2),
        role=UserRole.CUSTOMER_ADMIN,
        llm=LiteLLMGateway(build_router({provider: key})),
        services=InMemoryDomainServices(),
    )
    return Conversation(build_graph(InMemorySaver()), context)


@pytest.mark.parametrize("provider", PROVIDERS)
async def test_j6_vague_complaints_end_in_handoff(provider: Provider) -> None:
    conversation = conversation_with(provider)

    statuses = [
        (await conversation.send(text)).reply.status
        for text in ("Não está funcionando", "Não funciona", "Continua sem funcionar")
    ]

    assert statuses == ["awaiting_user", "awaiting_user", "handed_off"]


@pytest.mark.parametrize("provider", PROVIDERS)
@pytest.mark.parametrize(
    ("message", "intent"),
    [
        ("Como configuro o fechamento fiscal mensal?", Intent.KNOWLEDGE),
        ("Quais faturas estão em aberto?", Intent.BILLING),
        ("Aumente nossas licenças de 50 para 80", Intent.ACCESS),
        ("Quero falar com uma pessoa", Intent.HUMAN_REQUEST),
        ("Acho que houve vazamento dos dados dos nossos clientes", Intent.SENSITIVE),
    ],
    ids=["J1", "J2", "J4", "humano", "sensivel"],
)
async def test_journeys_get_the_expected_intent(
    provider: Provider, message: str, intent: Intent
) -> None:
    result = await conversation_with(provider).send(message)

    triage = result.state.get("triage")
    assert triage is not None
    assert triage["intent"] == intent
