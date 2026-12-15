"""Confere com modelos reais o que o gateway supõe. Rode com `make test-llm`."""

import json
from typing import Any

import pytest

from self_service_agent.contracts.actions import ActionDraft, ChangeLicenseSeats
from self_service_agent.contracts.triage import Intent, TriageResult
from self_service_agent.llm.gateway import Message
from self_service_agent.llm.litellm_gateway import LiteLLMGateway, build_router
from self_service_agent.llm.models import Provider
from self_service_agent.settings import Settings

pytestmark = pytest.mark.llm

TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "get_invoice",
            "description": "Consulta uma fatura do cliente pelo número.",
            "parameters": {
                "type": "object",
                "properties": {"invoice_number": {"type": "string"}},
                "required": ["invoice_number"],
                "additionalProperties": False,
            },
        },
    }
]
QUESTION: list[Message] = [
    {"role": "system", "content": "Consulte a ferramenta antes de responder sobre faturas."},
    {"role": "user", "content": "Qual é o valor da fatura 1042?"},
]


def gateway_for(provider: Provider) -> LiteLLMGateway:
    """Cria um gateway com um único provedor.

    Pode haver fallback entre modelos dele. O gateway registra um aviso quando isso ocorre,
    e `make test-llm` o exibe.
    """
    settings = Settings()
    key = settings.anthropic_api_key if provider == "anthropic" else settings.gemini_api_key
    if key is None:
        pytest.skip(f"sem chave para {provider}")
    return LiteLLMGateway(build_router({provider: key}))


def answer_tool_calls(message: Message) -> list[Message]:
    return [
        {
            "role": "tool",
            "tool_call_id": call["id"],
            "content": json.dumps({"number": "1042", "amount_brl": "731.90"}),
        }
        for call in message["tool_calls"]
    ]


@pytest.mark.parametrize("provider", ["anthropic", "gemini"])
async def test_triage_is_structured(provider: Provider) -> None:
    result, usage = await gateway_for(provider).parse(
        alias="triage",
        messages=[
            {
                "role": "system",
                "content": "Classifique a demanda de um cliente de ERP. 'billing' é faturas, "
                "'access' é usuários, licenças e contrato, 'knowledge' é dúvida de uso.",
            },
            {"role": "user", "content": "Preciso da segunda via da fatura 1042"},
        ],
        schema=TriageResult,
    )

    assert result.intent is Intent.BILLING
    assert usage.input_tokens > 0
    assert usage.output_tokens > 0
    assert usage.cost_usd is not None


@pytest.mark.parametrize("provider", ["anthropic", "gemini"])
async def test_discriminated_union_is_structured(provider: Provider) -> None:
    result, _ = await gateway_for(provider).parse(
        alias="specialist",
        messages=[
            {"role": "system", "content": "Transforme o pedido do cliente em uma ação proposta."},
            {"role": "user", "content": "Aumente as licenças do módulo FISCAL de 50 para 80"},
        ],
        schema=ActionDraft,
    )

    assert isinstance(result.action, ChangeLicenseSeats)
    assert result.action.new_quantity == 80


@pytest.mark.parametrize("provider", ["anthropic", "gemini"])
async def test_tool_loop_completes(provider: Provider) -> None:
    gateway = gateway_for(provider)

    request, _ = await gateway.chat(alias="specialist", messages=QUESTION, tools=TOOLS)
    assert request.get("tool_calls"), request
    final, _ = await gateway.chat(
        alias="specialist", messages=[*QUESTION, request, *answer_tool_calls(request)], tools=TOOLS
    )

    assert "731" in final["content"]


@pytest.mark.parametrize(("first", "second"), [("anthropic", "gemini"), ("gemini", "anthropic")])
async def test_tool_loop_survives_a_provider_change(first: Provider, second: Provider) -> None:
    """Simula o fallback no meio do laço: o histórico de um provedor vai para o outro."""
    start, finish = gateway_for(first), gateway_for(second)

    request, _ = await start.chat(alias="specialist", messages=QUESTION, tools=TOOLS)
    assert request.get("tool_calls"), request
    final, _ = await finish.chat(
        alias="specialist", messages=[*QUESTION, request, *answer_tool_calls(request)], tools=TOOLS
    )

    assert "731" in final["content"]
