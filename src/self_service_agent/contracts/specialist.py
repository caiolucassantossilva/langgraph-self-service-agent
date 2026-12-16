"""Resultado devolvido por um agente especialista."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field

from self_service_agent.contracts.actions import ActionProposal
from self_service_agent.contracts.base import Contract


class Citation(Contract):
    article_id: UUID
    chunk_id: UUID
    title: str


class KnowledgeDraft(Contract):
    """O que o modelo devolve ao especialista de conhecimento. O código monta as citações."""

    grounded: bool  # os trechos respondem à pergunta?
    answer: str = Field(max_length=3000)
    sources: list[int]  # números dos trechos usados, como foram apresentados


class Answer(Contract):
    kind: Literal["answer"]
    text: str
    citations: list[Citation]


class NeedsInfo(Contract):
    kind: Literal["needs_info"]
    question: str


class Proposes(Contract):
    kind: Literal["proposal"]
    proposal: ActionProposal


class CannotResolve(Contract):
    kind: Literal["cannot_resolve"]
    reason: Literal["no_evidence", "tool_failure", "llm_unavailable", "step_limit"]


SpecialistResult = Annotated[
    Answer | NeedsInfo | Proposes | CannotResolve,
    Field(discriminator="kind"),
]
