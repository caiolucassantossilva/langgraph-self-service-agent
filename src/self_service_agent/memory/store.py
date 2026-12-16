"""Leitura e escrita da memória de longo prazo.

Esta classe é o único caminho até o Store: o namespace sai sempre da identidade recebida
na construção, nunca do modelo. Assim, um cliente não alcança a memória de outro.
"""

import logging
from typing import get_args
from uuid import UUID

from langgraph.store.base import BaseStore
from pydantic import ValidationError

from self_service_agent.contracts.memory import (
    CustomerMemories,
    Forgettable,
    MemoryDraft,
    MemoryUpdate,
    PreferenceKind,
    Preferences,
    ResolvedIssue,
)

logger = logging.getLogger(__name__)

PREFERENCE_KINDS: tuple[PreferenceKind, ...] = get_args(PreferenceKind)
_PAGE = 100


class CustomerMemory:
    def __init__(self, store: BaseStore, *, tenant_id: UUID, user_id: UUID) -> None:
        self._store = store
        owner = (str(tenant_id), "users", str(user_id))
        self._preferences = (*owner, "preferences")
        self._episodes = (*owner, "episodes")

    async def load(self, *, max_issues: int) -> CustomerMemories:
        """Ler também renova o prazo de expiração dos itens lidos."""
        values = {
            item.key: item.value.get("value")
            for item in await self._store.asearch(self._preferences, limit=_PAGE)
        }
        preferences = Preferences()
        for kind in PREFERENCE_KINDS:
            if kind not in values:
                continue
            try:
                valid = Preferences.model_validate({kind: values[kind]})
            except ValidationError:  # valor de uma versão antiga do contrato
                logger.warning("preferência %s gravada com valor inválido, ignorada", kind)
                continue
            preferences = preferences.model_copy(update={kind: getattr(valid, kind)})

        issues: list[ResolvedIssue] = []
        for item in await self._store.asearch(self._episodes, limit=_PAGE):
            try:
                issues.append(ResolvedIssue.model_validate(item.value))
            except ValidationError:
                logger.warning("episódio gravado com formato inválido, ignorado")
        issues.sort(key=lambda issue: issue.answered_on, reverse=True)
        return CustomerMemories(preferences=preferences, resolved_issues=issues[:max_issues])

    async def apply(self, draft: MemoryDraft) -> MemoryUpdate:
        forgotten: list[Forgettable] = list(dict.fromkeys(draft.forget))
        for kind in PREFERENCE_KINDS:
            if kind in forgotten or "all" in forgotten:
                await self._store.adelete(self._preferences, kind)
        if "resolved_issue" in forgotten or "all" in forgotten:
            await self._delete_episodes()

        saved: list[PreferenceKind] = []
        for kind in PREFERENCE_KINDS:
            if (value := getattr(draft, kind)) is not None:
                await self._store.aput(self._preferences, kind, {"value": value})
                saved.append(kind)
        return MemoryUpdate(saved=saved, forgotten=forgotten)

    async def remember_issue(self, issue: ResolvedIssue) -> None:
        """Um item por artigo: repetir a dúvida só atualiza a data."""
        await self._store.aput(self._episodes, str(issue.article_id), issue.model_dump(mode="json"))

    async def _delete_episodes(self) -> None:
        while items := await self._store.asearch(self._episodes, limit=_PAGE):
            for item in items:
                await self._store.adelete(self._episodes, item.key)
