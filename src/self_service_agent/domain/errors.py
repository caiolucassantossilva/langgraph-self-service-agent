"""Erros do domínio. O código é estável e pode ser exibido ao cliente ou gravado."""

from typing import Literal

RuleViolationCode = Literal[
    "invoice_not_found",
    "invoice_not_open",
    "due_date_not_in_future",
    "credit_exceeds_balance",
    "user_not_found",
    "user_disabled",
    "contract_not_found",
    "module_not_found",
    "seats_unchanged",
]


class DomainError(Exception):
    """Base dos erros de negócio."""


class RuleViolation(DomainError):
    """A ação é válida no formato, mas o estado atual do negócio não a permite.

    É uma falha definitiva: repetir a mesma proposta dá o mesmo resultado.
    "Não encontrado" também cai aqui e não diz se o recurso existe em outro tenant.
    """

    def __init__(self, code: RuleViolationCode, message: str) -> None:
        super().__init__(message)
        self.code: RuleViolationCode = code


class ActionNotExecutable(DomainError):
    """A ação nunca é executada pelo agente (risco R4 por definição)."""


class ProposalConflict(DomainError):
    """O mesmo proposal_id já foi usado para outra ação ou outro tenant."""
