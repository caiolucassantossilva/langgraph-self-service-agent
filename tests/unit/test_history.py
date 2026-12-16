"""Projeção do histórico: nada some da visão do modelo sem antes entrar no resumo."""

from self_service_agent.graph.history import (
    HistoryState,
    messages_to_summarize,
    project_history,
)
from self_service_agent.graph.state import ChatMessage
from self_service_agent.policy.limits import TurnLimits

LIMITS = TurnLimits(history_messages=6, history_keep_recent=2, max_history_tokens=100)


def conversation(count: int, size: int = 5) -> list[ChatMessage]:
    return [
        {"role": "user" if i % 2 == 0 else "assistant", "content": f"{i}".ljust(size, ".")}
        for i in range(count)
    ]


def test_short_history_goes_whole_and_without_summary() -> None:
    state: HistoryState = {"messages": conversation(4)}

    assert project_history(state, LIMITS) == state["messages"]
    assert messages_to_summarize(state, LIMITS) == []


def test_summary_replaces_only_what_it_covers() -> None:
    messages = conversation(7)
    state: HistoryState = {
        "messages": messages,
        "conversation_summary": "Quer a fatura 1042.",
        "summarized_messages": 4,
    }

    note, *recent = project_history(state, LIMITS)

    assert note["role"] == "user"  # nunca como instrução do sistema
    assert "Quer a fatura 1042." in note["content"]
    assert recent == messages[4:]


def test_summarizes_before_the_window_overflows() -> None:
    """Com o resumo em dia, a mensagem seguinte do cliente cabe sem empurrar nada."""
    messages = conversation(6)

    old = messages_to_summarize({"messages": messages}, LIMITS)

    assert old == messages[:4]
    following: HistoryState = {
        "messages": [*messages, {"role": "user", "content": "nova"}],
        "conversation_summary": "resumo",
        "summarized_messages": len(old),
    }
    assert len(project_history(following, LIMITS)) == 1 + 3


def test_long_messages_are_summarized_by_size() -> None:
    messages = conversation(4, size=200)

    assert messages_to_summarize({"messages": messages}, LIMITS) == messages[:2]


def test_without_a_summary_the_window_still_limits_the_prompt() -> None:
    assert len(project_history({"messages": conversation(20)}, LIMITS)) == 6
