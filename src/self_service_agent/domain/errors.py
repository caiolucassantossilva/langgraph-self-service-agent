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


class ConversationNotFound(DomainError):
    """Não existe ou é de outra pessoa, sem dizer qual dos dois."""


class ConversationBusy(DomainError):
    """Um turno ou uma retomada está em andamento na conversa."""


class IdempotencyKeyReused(DomainError):
    """A mesma chave chegou com outra mensagem."""


class ApprovalError(DomainError):
    """Base das recusas de uma decisão de aprovação."""


class ApprovalNotFound(ApprovalError):
    """Não existe ou é de outro cliente, sem dizer qual dos dois."""


class ApprovalForbidden(ApprovalError):
    """Quem decide não tem o papel exigido, ou é o próprio solicitante em um R3."""


class ApprovalAlreadyDecided(ApprovalError):
    """Outra decisão chegou antes."""


class ApprovalExpired(ApprovalError):
    """O prazo terminou. Silêncio nunca é consentimento."""


class PayloadMismatch(ApprovalError):
    """O que foi exibido a quem decide não é o que está gravado."""
