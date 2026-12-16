"""Memória entre conversas, exclusão a pedido e resumo da conversa."""

import json
from collections.abc import Callable
from typing import Any
from uuid import UUID

import pytest
from tests.graph.conftest import OTHER_TENANT, TENANT
from tests.graph.scripted import text

from self_service_agent.contracts.memory import ConversationSummary, MemoryDraft
from self_service_agent.contracts.specialist import KnowledgeDraft
from self_service_agent.contracts.triage import Intent, TriageResult
from self_service_agent.graph.conversation import Conversation
from self_service_agent.llm.fake import FakeLLMGateway, RecordedCall
from self_service_agent.llm.gateway import LLMUnavailable
from self_service_agent.memory.store import CustomerMemory
from self_service_agent.policy.limits import TurnLimits

Start = Callable[..., Conversation]
MakeTriage = Callable[..., TriageResult]


def draft(**values: Any) -> MemoryDraft:
    empty: dict[str, Any] = {
        "language": None,
        "response_style": None,
        "product_focus": None,
        "forget": [],
    }
    return MemoryDraft.model_validate(empty | values)


def calls(conversation: Conversation, alias: str) -> list[RecordedCall]:
    assert isinstance(conversation.context.llm, FakeLLMGateway)
    return [call for call in conversation.context.llm.calls if call.alias == alias]


def specialist_prompt(conversation: Conversation) -> str:
    return str(calls(conversation, "specialist")[-1].messages[0]["content"])


async def test_preference_from_one_conversation_is_used_in_another_and_forgotten_on_request(
    start: Start, triage: MakeTriage
) -> None:
    """Critério de pronto da Fase 5."""
    first = start([triage(Intent.PREFERENCES)], memory=[draft(response_style="concise")])
    saved = await first.send("Prefiro respostas curtas")
    assert saved.nodes[-3:] == ["manage_memory", "compose_response", "persist_memory"]
    assert saved.reply.status == "completed"
    assert "respostas curtas" in saved.reply.message

    second = start([triage(Intent.BILLING)], specialist=[text("Duas.")])
    await second.send("Quais faturas estão em aberto?")
    assert "estilo: respostas curtas" in specialist_prompt(second)

    third = start([triage(Intent.PREFERENCES)], memory=[draft(forget=["all"])])
    forgotten = await third.send("Esqueça minhas preferências")
    assert "apaguei" in forgotten.reply.message
    assert "Não guardo nenhuma preferência" in forgotten.reply.message

    fourth = start([triage(Intent.BILLING)], specialist=[text("Duas.")])
    await fourth.send("Quais faturas estão em aberto?")
    assert "<memoria_do_cliente>\n" not in specialist_prompt(fourth)


@pytest.mark.parametrize(
    "other", [{"user_id": UUID(int=77)}, {"tenant_id": OTHER_TENANT}], ids=["usuario", "tenant"]
)
async def test_memory_does_not_reach_another_customer(
    start: Start, triage: MakeTriage, other: dict[str, UUID]
) -> None:
    first = start([triage(Intent.PREFERENCES)], memory=[draft(product_focus="FIS")])
    await first.send("Uso mais o Fiscal")

    stranger = start([triage(Intent.BILLING)], specialist=[text("Duas.")], **other)
    await stranger.send("Quais faturas estão em aberto?")

    assert "módulo que mais usa" not in specialist_prompt(stranger)


async def test_preference_said_along_with_a_request_is_saved_after_the_answer(
    start: Start, triage: MakeTriage
) -> None:
    conversation = start(
        [triage(Intent.BILLING, secondary=(Intent.PREFERENCES,))],
        specialist=[text("Duas.")],
        memory=[draft(language="en")],
    )

    result = await conversation.send("Quais faturas em aberto? E responda sempre em inglês")

    assert result.reply.message == "Duas."
    assert result.state.get("memory_update") == {"saved": ["language"], "forgotten": []}
    assert result.state.get("turn_llm_calls") == 3


async def test_turns_without_preferences_do_not_pay_for_extraction(
    start: Start, triage: MakeTriage
) -> None:
    conversation = start([triage(Intent.BILLING)], specialist=[text("Duas.")])

    await conversation.send("Quais faturas estão em aberto?")

    assert calls(conversation, "memory") == []


async def test_failed_deletion_is_never_reported_as_done(
    start: Start, triage: MakeTriage, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(*_: Any, **__: Any) -> None:
        raise ConnectionError("store fora")

    monkeypatch.setattr(CustomerMemory, "apply", broken)
    conversation = start([triage(Intent.PREFERENCES)], memory=[draft(forget=["all"])])

    result = await conversation.send("Apague o que sabe de mim")

    assert "apaguei" not in result.reply.message
    handoff = result.state.get("handoff")
    assert handoff is not None
    assert handoff["code"] == "E6"


async def test_unavailable_model_hands_the_memory_request_to_a_human(
    start: Start, triage: MakeTriage
) -> None:
    conversation = start([triage(Intent.PREFERENCES)], memory=[LLMUnavailable("fora")])

    result = await conversation.send("Apague o que sabe de mim")

    handoff = result.state.get("handoff")
    assert handoff is not None
    assert handoff["code"] == "E7"


async def test_service_continues_without_the_memory_store(
    start: Start, triage: MakeTriage, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(*_: Any, **__: Any) -> None:
        raise ConnectionError("store fora")

    monkeypatch.setattr(CustomerMemory, "load", broken)
    conversation = start([triage(Intent.BILLING)], specialist=[text("Duas.")])

    assert (await conversation.send("Faturas em aberto?")).reply.message == "Duas."


async def test_answered_question_is_remembered_by_its_article_title(
    start: Start, triage: MakeTriage
) -> None:
    answer = KnowledgeDraft(grounded=True, answer="Acesse Fiscal.", sources=[1])
    first = start([triage(Intent.KNOWLEDGE)], specialist=[answer])
    await first.send("Como faço o fechamento fiscal mensal?")

    second = start([triage(Intent.BILLING)], specialist=[text("Duas.")])
    await second.send("Quais faturas estão em aberto?")
    assert "Como fazer o fechamento fiscal mensal (10/03/2026)" in specialist_prompt(second)

    # Uma resposta sobre faturas não deixa rastro na memória.
    third = start([triage(Intent.PREFERENCES)], memory=[draft()])
    reply = (await third.send("O que você sabe de mim?")).reply.message
    assert "fechamento fiscal" in reply
    assert "fatura" not in reply.lower()


async def test_forgetting_also_skips_the_question_of_the_same_turn(
    start: Start, triage: MakeTriage
) -> None:
    answer = KnowledgeDraft(grounded=True, answer="Acesse Fiscal.", sources=[1])
    conversation = start(
        [triage(Intent.KNOWLEDGE, secondary=(Intent.PREFERENCES,))],
        specialist=[answer],
        memory=[draft(forget=["all"])],
    )
    await conversation.send("Esqueça tudo. Como faço o fechamento fiscal mensal?")

    other = start([triage(Intent.PREFERENCES)], memory=[draft()])
    assert "Não guardo" in (await other.send("O que você sabe de mim?")).reply.message


LIMITS = TurnLimits(history_messages=4, history_keep_recent=2)


async def test_old_messages_become_a_summary_and_stay_in_the_checkpoint(
    start: Start, triage: MakeTriage
) -> None:
    conversation = start(
        [triage(Intent.BILLING)] * 3,
        specialist=[text(f"Resposta {n}") for n in (1, 2, 3)],
        memory=[
            ConversationSummary(summary="Perguntou da fatura 1042."),
            ConversationSummary(summary="Perguntou da 1042 e da 1041."),
        ],
        limits=LIMITS,
    )

    await conversation.send("Pergunta 1")
    await conversation.send("Pergunta 2")
    result = await conversation.send("Pergunta 3")

    seen = json.dumps(calls(conversation, "triage")[2].messages[1:], ensure_ascii=False)
    assert "Perguntou da fatura 1042." in seen
    assert "Pergunta 1" not in seen
    assert "Pergunta 2" in seen and "Pergunta 3" in seen
    assert len(result.state.get("messages", [])) == 6
    # O resumo seguinte parte do anterior, e não da conversa inteira.
    second_summary = calls(conversation, "memory")[1].messages[1]["content"]
    assert "Perguntou da fatura 1042." in second_summary
    assert "Pergunta 1" not in second_summary
    to_specialist = calls(conversation, "specialist")[2].messages
    assert "Perguntou da fatura 1042." in json.dumps(to_specialist, ensure_ascii=False)


async def test_failed_summary_keeps_the_turn_and_is_retried(
    start: Start, triage: MakeTriage
) -> None:
    conversation = start(
        [triage(Intent.BILLING)] * 3,
        specialist=[text(f"Resposta {n}") for n in (1, 2, 3)],
        memory=[LLMUnavailable("fora"), ConversationSummary(summary="Três perguntas.")],
        limits=LIMITS,
    )

    await conversation.send("Pergunta 1")
    second = await conversation.send("Pergunta 2")
    assert second.reply.message == "Resposta 2"
    assert second.state.get("conversation_summary") is None

    third = await conversation.send("Pergunta 3")
    assert third.state.get("conversation_summary") == "Três perguntas."
    assert third.state.get("summarized_messages") == 4


async def test_handoff_ticket_points_to_the_conversation(
    start: Start, triage: MakeTriage, services: Any
) -> None:
    conversation = start([triage(Intent.HUMAN_REQUEST)])

    await conversation.send("Quero falar com uma pessoa")

    assert services.tickets[0].tenant_id == TENANT
    assert str(services.tickets[0].conversation_id) == conversation.thread_id
