"""Projeção do histórico: o que da conversa vai para o modelo (§8 do plano).

O checkpoint guarda todas as mensagens. Para o modelo vão o resumo do que é antigo e as
mensagens que o resumo ainda não cobre.
"""

from typing import TypedDict

from self_service_agent.graph.state import ChatMessage
from self_service_agent.llm.gateway import Message
from self_service_agent.policy.limits import TurnLimits

_CHARS_PER_TOKEN = 3  # estimativa conservadora para português


class HistoryState(TypedDict, total=False):
    """Campos presentes no grafo principal e nos subgrafos de especialista."""

    messages: list[ChatMessage]
    conversation_summary: str
    summarized_messages: int


def project_history(state: HistoryState, limits: TurnLimits) -> list[Message]:
    messages = state.get("messages", [])
    start = max(state.get("summarized_messages", 0), len(messages) - limits.history_messages)
    recent: list[Message] = [{"role": m["role"], "content": m["content"]} for m in messages[start:]]
    summary = state.get("conversation_summary", "")
    if not summary:
        return recent
    # O resumo nasce do que o cliente escreveu: entra como mensagem do usuário, e não no
    # prompt do sistema, para não ganhar autoridade de instrução.
    note = f"<resumo_da_conversa_ate_aqui>\n{summary}\n</resumo_da_conversa_ate_aqui>"
    return [{"role": "user", "content": note}, *recent]


def messages_to_summarize(state: HistoryState, limits: TurnLimits) -> list[ChatMessage]:
    """As mensagens que devem entrar no resumo agora, ou uma lista vazia.

    Age antes de a janela estourar: a próxima mensagem do cliente ainda precisa caber sem
    empurrar para fora algo que o resumo não cobre.
    """
    pending = state.get("messages", [])[state.get("summarized_messages", 0) :]
    tokens = sum(len(m["content"]) for m in pending) // _CHARS_PER_TOKEN
    if len(pending) < limits.history_messages and tokens <= limits.max_history_tokens:
        return []
    return pending[: -limits.history_keep_recent]


def last_user_message(state: HistoryState) -> str | None:
    return next(
        (m["content"] for m in reversed(state.get("messages", [])) if m["role"] == "user"), None
    )
