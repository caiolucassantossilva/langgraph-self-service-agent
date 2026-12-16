"""O prompt da triagem com modelos reais, nas jornadas mais sensíveis a ele.

A avaliação completa, com dataset e métricas, é a Fase 9. Aqui só ficam os casos que
já falharam uma vez: em 15/12/2026, antes de uma regra no prompt, o flash-lite
classificou "Não funciona" como knowledge depois do primeiro esclarecimento.
"""

from typing import Any
from uuid import UUID

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import BaseModel

from self_service_agent.contracts.triage import Intent
from self_service_agent.domain.models import UserRole
from self_service_agent.domain.services import InMemoryDomainServices
from self_service_agent.graph.builder import build_graph
from self_service_agent.graph.conversation import Conversation
from self_service_agent.graph.state import SupportContext
from self_service_agent.llm.gateway import Alias, LLMUnavailable, LLMUsage, Message
from self_service_agent.llm.litellm_gateway import LiteLLMGateway, build_router
from self_service_agent.llm.models import Provider, with_local_triage
from self_service_agent.rag.search import InMemoryKnowledgeBase
from self_service_agent.settings import Settings

pytestmark = pytest.mark.llm

PROVIDERS = ["anthropic", "gemini", "ollama"]


class TriageOnly:
    """Só a triagem usa o modelo real; os especialistas ficam fora deste teste.

    Qualquer outro alias responde como indisponível, e o turno escala com E7.
    """

    def __init__(self, gateway: LiteLLMGateway) -> None:
        self._gateway = gateway

    async def parse[T: BaseModel](
        self, *, alias: Alias, messages: list[Message], schema: type[T]
    ) -> tuple[T, LLMUsage]:
        if alias != "triage":
            raise LLMUnavailable("fora do escopo deste teste")
        return await self._gateway.parse(alias=alias, messages=messages, schema=schema)

    async def chat(
        self, *, alias: Alias, messages: list[Message], tools: list[dict[str, Any]] | None = None
    ) -> tuple[Message, LLMUsage]:
        raise LLMUnavailable("fora do escopo deste teste")


def conversation_with(provider: Provider) -> Conversation:
    settings = Settings()
    if provider == "ollama":
        if settings.local_triage_model is None:
            pytest.skip("sem APP_LOCAL_TRIAGE_MODEL")
        # Sem chaves, não há fallback: a nuvem não pode responder no lugar do modelo local.
        catalog = with_local_triage(settings.local_triage_model, settings.ollama_base_url)
        router = build_router({}, catalog)
    else:
        key = settings.anthropic_api_key if provider == "anthropic" else settings.gemini_api_key
        if key is None:
            pytest.skip(f"sem chave para {provider}")
        router = build_router({provider: key})
    context = SupportContext(
        tenant_id=UUID(int=1),
        user_id=UUID(int=2),
        role=UserRole.CUSTOMER_ADMIN,
        llm=TriageOnly(LiteLLMGateway(router)),
        services=InMemoryDomainServices(),
        kb=InMemoryKnowledgeBase(),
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
        ("Prefiro respostas curtas daqui pra frente", Intent.PREFERENCES),
        ("Esqueça minhas preferências", Intent.PREFERENCES),
        ("O que você sabe sobre mim?", Intent.PREFERENCES),
        ("Acho que houve vazamento dos dados dos nossos clientes", Intent.SENSITIVE),
    ],
    ids=["J1", "J2", "J4", "humano", "prefere", "esquece", "consulta", "sensivel"],
)
async def test_journeys_get_the_expected_intent(
    provider: Provider, message: str, intent: Intent
) -> None:
    result = await conversation_with(provider).send(message)

    triage = result.state.get("triage")
    assert triage is not None
    assert triage["intent"] == intent


@pytest.mark.parametrize("provider", PROVIDERS)
async def test_request_with_a_preference_keeps_both(provider: Provider) -> None:
    result = await conversation_with(provider).send(
        "Quais faturas estão em aberto? E me responda sempre em inglês, por favor"
    )

    triage = result.state.get("triage")
    assert triage is not None
    intents = {triage["intent"], *triage["secondary_intents"]}
    assert {Intent.BILLING, Intent.PREFERENCES} <= intents
    assert "billing_agent" in result.nodes
