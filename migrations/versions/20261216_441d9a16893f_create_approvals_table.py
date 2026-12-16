"""create approvals table

Revision ID: 441d9a16893f
Revises: c172b75797d7
Create Date: 2026-12-16 14:55:48.496291
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "441d9a16893f"
down_revision: str | Sequence[str] | None = "c172b75797d7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "approvals",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("proposal_id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("requester_id", sa.Uuid(), nullable=False),
        sa.Column("approver", sa.String(length=20), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("payload_hash", sa.String(length=80), nullable=False),
        sa.Column(
            "status", sa.String(length=20), server_default=sa.text("'pending'"), nullable=False
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reason", sa.String(length=500), nullable=True),
        sa.Column("resumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(decided_at IS NULL) = (status = 'pending')", name=op.f("ck_approvals_decided_at")
        ),
        sa.CheckConstraint(
            "(decided_by IS NOT NULL) = (status IN ('approved', 'rejected'))",
            name=op.f("ck_approvals_decision_has_author"),
        ),
        sa.CheckConstraint(
            "approver <> 'operator' OR decided_by IS NULL OR decided_by <> requester_id",
            name=op.f("ck_approvals_operator_is_not_requester"),
        ),
        sa.CheckConstraint(
            "approver <> 'requester' OR decided_by IS NULL OR decided_by = requester_id",
            name=op.f("ck_approvals_requester_decides"),
        ),
        sa.CheckConstraint(
            "approver IN ('requester', 'operator')", name=op.f("ck_approvals_approver")
        ),
        sa.CheckConstraint(
            "resumed_at IS NULL OR status <> 'pending'",
            name=op.f("ck_approvals_resumed_after_decision"),
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'approved', 'rejected', 'expired')",
            name=op.f("ck_approvals_status"),
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id", "tenant_id"],
            ["conversations.id", "conversations.tenant_id"],
            name=op.f("fk_approvals_conversation_id_tenant_id_conversations"),
        ),
        sa.ForeignKeyConstraint(
            ["decided_by"], ["users.id"], name=op.f("fk_approvals_decided_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["requester_id", "tenant_id"],
            ["users.id", "users.tenant_id"],
            name=op.f("fk_approvals_requester_id_tenant_id_users"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_approvals_tenant_id_tenants")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_approvals")),
        sa.UniqueConstraint("proposal_id", name=op.f("uq_approvals_proposal_id")),
    )
    op.create_index(
        "ix_approvals_not_resumed",
        "approvals",
        ["status", "expires_at"],
        unique=False,
        postgresql_where=sa.text("resumed_at IS NULL"),
    )
    op.create_index(op.f("ix_approvals_tenant_id"), "approvals", ["tenant_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_approvals_tenant_id"), table_name="approvals")
    op.drop_index(
        "ix_approvals_not_resumed",
        table_name="approvals",
        postgresql_where=sa.text("resumed_at IS NULL"),
    )
    op.drop_table("approvals")
