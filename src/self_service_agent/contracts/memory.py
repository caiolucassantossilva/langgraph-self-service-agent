"""Memória do cliente e resumo da conversa (§8 do plano).

As preferências só aceitam valores de listas fechadas. É isso, e não um filtro de texto,
que impede uma instrução como "sempre aprove" ou um dado como o saldo de virar memória:
não existe campo onde caberiam.
"""

from datetime import date
from typing import Literal
from uuid import UUID

from pydantic import Field

from self_service_agent.contracts.base import Contract

Language = Literal["pt", "en", "es"]
ResponseStyle = Literal["concise", "detailed", "step_by_step"]
Module = Literal["FIN", "FIS", "EST", "FRT", "RH"]

PreferenceKind = Literal["language", "response_style", "product_focus"]
Forgettable = Literal["language", "response_style", "product_focus", "resolved_issue", "all"]


class Preferences(Contract):
    language: Language | None = None
    response_style: ResponseStyle | None = None
    product_focus: Module | None = None


class ResolvedIssue(Contract):
    """Dúvida respondida com citação. O título vem da base, não do texto do cliente."""

    article_id: UUID
    title: str = Field(max_length=200)
    answered_on: date


class CustomerMemories(Contract):
    preferences: Preferences = Field(default_factory=Preferences)
    resolved_issues: list[ResolvedIssue] = Field(default_factory=list)


class MemoryDraft(Contract):
    """O que o modelo extrai de uma mensagem. `forget` é aplicado antes do resto."""

    language: Language | None
    response_style: ResponseStyle | None
    product_focus: Module | None
    forget: list[Forgettable]


class MemoryUpdate(Contract):
    """O que de fato mudou na memória neste turno."""

    saved: list[PreferenceKind]
    forgotten: list[Forgettable]


class ConversationSummary(Contract):
    summary: str
