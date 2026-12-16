"""create conversations table

Revision ID: c172b75797d7
Revises: ce4f16f633f6
Create Date: 2026-12-16 13:57:35.625193
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c172b75797d7"
down_revision: str | Sequence[str] | None = "ce4f16f633f6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Antes da tabela: é o alvo da chave estrangeira composta de conversations.
    op.create_unique_constraint(op.f("uq_users_id_tenant_id"), "users", ["id", "tenant_id"])
    op.create_table(
        "conversations",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_conversations_tenant_id_tenants")
        ),
        sa.ForeignKeyConstraint(
            ["user_id", "tenant_id"],
            ["users.id", "users.tenant_id"],
            name=op.f("fk_conversations_user_id_tenant_id_users"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_conversations")),
        sa.UniqueConstraint("id", "tenant_id", name=op.f("uq_conversations_id_tenant_id")),
    )
    op.create_index(
        op.f("ix_conversations_tenant_id"), "conversations", ["tenant_id"], unique=False
    )
    op.create_index(
        "ix_conversations_user_id_created_at",
        "conversations",
        ["user_id", "created_at"],
        unique=False,
    )
    op.create_foreign_key(
        op.f("fk_tickets_conversation_id_tenant_id_conversations"),
        "tickets",
        "conversations",
        ["conversation_id", "tenant_id"],
        ["id", "tenant_id"],
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("fk_tickets_conversation_id_tenant_id_conversations"), "tickets", type_="foreignkey"
    )
    op.drop_index("ix_conversations_user_id_created_at", table_name="conversations")
    op.drop_index(op.f("ix_conversations_tenant_id"), table_name="conversations")
    op.drop_table("conversations")
    op.drop_constraint(op.f("uq_users_id_tenant_id"), "users", type_="unique")
