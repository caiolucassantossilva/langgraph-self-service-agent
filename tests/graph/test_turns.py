"""Isolamento entre turnos, proteção da entrada, orçamento e falhas do modelo."""

import json
from collections.abc import Callable
from decimal import Decimal

from langgraph.checkpoint.serde import _msgpack

from self_service_agent.contracts.triage import Intent, TriageResult
from self_service_agent.domain.services import InMemoryDomainServices
from self_service_agent.graph.conversation import Conversation
from self_service_agent.llm.fake import FakeLLMGateway, RecordedCall
from self_service_agent.llm.gateway import LLMOutputInvalid, LLMUnavailable, LLMUsage
from self_service_agent.policy.limits import TurnLimits

Start = Callable[..., Conversation]
MakeTriage = Callable[..., TriageResult]


def llm_calls(conversation: Conversation) -> list[RecordedCall]:
    assert isinstance(conversation.context.llm, FakeLLMGateway)
    return conversation.context.llm.calls


async def test_fields_of_a_previous_turn_do_not_leak(start: Start, triage: MakeTriage) -> None:
    conversation = start([triage(Intent.HUMAN_REQUEST), triage(Intent.BILLING)])

    await conversation.send("Quero falar com uma pessoa")
    result = await conversation.send("Quais faturas estão em aberto?")

    assert result.reply.status == "completed"
    assert result.state.get("handoff") is None
    assert result.state.get("escalation") is None
    assert result.state.get("turn_llm_calls") == 1  # o contador é do turno


async def test_history_persists_and_reaches_the_triage(start: Start, triage: MakeTriage) -> None:
    conversation = start([triage(Intent.UNCLEAR, confidence=0.2), triage(Intent.BILLING)])

    await conversation.send("Não está funcionando")
    result = await conversation.send("A fatura 1042")

    assert [m["role"] for m in result.state.get("messages", [])] == ["user", "assistant"] * 2
    second_call = llm_calls(conversation)[1].messages
    assert [m["role"] for m in second_call] == ["system", "user", "assistant", "user"]


async def test_personal_data_is_masked_before_the_model(start: Start, triage: MakeTriage) -> None:
    conversation = start([triage(Intent.ACCESS)])

    result = await conversation.send("Meu CPF é 123.456.789-09 e a senha: hunter2")

    sent = json.dumps(llm_calls(conversation)[0].messages, ensure_ascii=False)
    stored = json.dumps(result.state.get("messages"), ensure_ascii=False)
    for text in (sent, stored):
        assert "123.456.789-09" not in text
        assert "hunter2" not in text
        assert "[CPF]" in text


async def test_empty_message_does_not_call_the_model(start: Start) -> None:
    conversation = start([])

    result = await conversation.send("   ")

    assert result.nodes == ["load_context", "guard_input", "compose_response"]
    assert result.reply.status == "awaiting_user"
    assert llm_calls(conversation) == []


async def test_long_message_is_rejected_without_the_model(start: Start) -> None:
    conversation = start([], limits=TurnLimits(max_input_chars=20))

    result = await conversation.send("x" * 21)

    assert result.state.get("input_rejection") == "too_long"
    assert llm_calls(conversation) == []


async def test_exhausted_budget_escalates_without_calling_the_model(
    start: Start, services: InMemoryDomainServices
) -> None:
    conversation = start([], limits=TurnLimits(max_llm_calls=0))

    result = await conversation.send("Quais faturas estão em aberto?")

    handoff = result.state.get("handoff")
    assert handoff is not None
    assert handoff["code"] == "E8"
    assert llm_calls(conversation) == []
    assert len(services.tickets) == 1


async def test_unavailable_models_escalate_with_e7(start: Start) -> None:
    result = await start([LLMUnavailable("todos fora")]).send("Quais faturas estão em aberto?")

    handoff = result.state.get("handoff")
    assert handoff is not None
    assert handoff["code"] == "E7"
    # Sem triagem, o objetivo do cliente é a própria mensagem.
    assert handoff["customer_goal"] == "Quais faturas estão em aberto?"


async def test_invalid_output_counts_the_paid_calls(start: Start) -> None:
    usage = LLMUsage(
        requested_alias="triage",
        served_model="fake",
        calls=2,
        input_tokens=100,
        output_tokens=50,
        cached_tokens=0,
        cost_usd=0.002,
        latency_ms=10,
        fallback_used=False,
    )
    result = await start([LLMOutputInvalid("JSON inválido", usage)]).send("oi")

    assert result.state.get("turn_llm_calls") == 2
    assert result.state.get("turn_cost_usd") == 0.002
    assert result.reply.status == "handed_off"


async def test_usage_is_recorded_per_turn(start: Start, triage: MakeTriage) -> None:
    result = await start([triage(Intent.BILLING)]).send("Quais faturas estão em aberto?")

    [usage] = result.state.get("llm_usage", [])
    assert usage["requested_alias"] == "triage"
    assert result.state.get("turn_llm_calls") == 1


async def test_checkpointed_state_is_plain_json(start: Start, triage: MakeTriage) -> None:
    """D6: o checkpoint não depende de classes Python."""
    result = await start([triage(Intent.HUMAN_REQUEST)]).send("Quero falar com alguém")

    json.dumps(result.state)  # falha com UUID, Decimal, Pydantic etc.
    assert not isinstance(result.state.get("turn_cost_usd"), Decimal)


def test_strict_checkpoint_deserialization_is_enabled() -> None:
    assert _msgpack.STRICT_MSGPACK_ENABLED
