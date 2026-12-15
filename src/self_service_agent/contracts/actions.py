"""Ações que o agente pode propor. Nenhuma tem tenant: ele vem sempre do token."""

import hashlib
import json
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal, Self
from uuid import UUID, uuid5

from pydantic import Field, model_validator

from self_service_agent.contracts.base import Contract

_PROPOSAL_NAMESPACE = UUID("6f1c1c53-7a0e-4b52-9a55-0f0f4d1f2b6e")


class OpenTicket(Contract):
    type: Literal["open_ticket"]
    subject: str = Field(max_length=120)
    description: str = Field(max_length=2000)


class ReissueInvoice(Contract):
    type: Literal["reissue_invoice"]
    invoice_number: str
    new_due_date: date


class GrantCredit(Contract):
    type: Literal["grant_credit"]
    invoice_number: str
    amount: Decimal = Field(gt=0, decimal_places=2)


class ResetUserAccess(Contract):
    type: Literal["reset_user_access"]
    target_user_id: UUID


class ChangeLicenseSeats(Contract):
    type: Literal["change_license_seats"]
    module_code: str
    new_quantity: int = Field(gt=0)


class CancelContract(Contract):
    type: Literal["cancel_contract"]
    contract_id: UUID


Action = Annotated[
    OpenTicket
    | ReissueInvoice
    | GrantCredit
    | ResetUserAccess
    | ChangeLicenseSeats
    | CancelContract,
    Field(discriminator="type"),
]


class ActionDraft(Contract):
    """A parte da proposta que o modelo preenche."""

    action: Action
    justification: str = Field(max_length=500)


def hash_action(action: Action) -> str:
    """Identifica o conteúdo exato de uma ação, sem depender da ordem dos campos."""
    data = action.model_dump(mode="json")
    if isinstance(action, GrantCredit):
        data["amount"] = f"{action.amount:.2f}"  # 10, 10.0 e 10.00 são o mesmo valor
    canonical = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return f"sha256:{hashlib.sha256(canonical.encode()).hexdigest()}"


class ActionProposal(ActionDraft):
    """Proposta completa. O código gera a identidade e o hash, nunca o modelo."""

    proposal_id: UUID
    payload_hash: str

    @classmethod
    def from_draft(cls, draft: ActionDraft, *, thread_id: str, turn_id: str) -> Self:
        """Gera sempre o mesmo ID para a mesma ação no mesmo turno."""
        payload_hash = hash_action(draft.action)
        return cls(
            proposal_id=uuid5(_PROPOSAL_NAMESPACE, f"{thread_id}:{turn_id}:{payload_hash}"),
            payload_hash=payload_hash,
            action=draft.action,
            justification=draft.justification,
        )

    @model_validator(mode="after")
    def _hash_matches_action(self) -> Self:
        if self.payload_hash != hash_action(self.action):
            raise ValueError("payload_hash não corresponde à ação")
        return self
