import pytest

from self_service_agent.contracts.triage import Intent, TriageResult
from self_service_agent.llm.fake import FakeLLMGateway
from self_service_agent.llm.gateway import LLMGateway, LLMUnavailable

TRIAGE = TriageResult(
    intent=Intent.BILLING,
    secondary_intents=[],
    confidence=1,
    summary="teste",
    clarifying_question=None,
)


async def test_returns_replies_in_order_and_records_calls() -> None:
    fake = FakeLLMGateway({"triage": [TRIAGE, LLMUnavailable("fora do ar")]})
    gateway: LLMGateway = fake  # o mypy confere a compatibilidade com o protocolo
    messages = [{"role": "user", "content": "oi"}]

    result, _ = await gateway.parse(alias="triage", messages=messages, schema=TriageResult)
    with pytest.raises(LLMUnavailable):
        await gateway.parse(alias="triage", messages=messages, schema=TriageResult)

    assert result == TRIAGE
    assert [call.alias for call in fake.calls] == ["triage", "triage"]


async def test_fails_on_an_unexpected_call() -> None:
    with pytest.raises(AssertionError, match="inesperada"):
        await FakeLLMGateway({}).chat(alias="specialist", messages=[])
