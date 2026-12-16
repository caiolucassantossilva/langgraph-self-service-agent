"""create knowledge base tables

Revision ID: ce4f16f633f6
Revises: 4b2ffcbff662
Create Date: 2026-12-15 10:59:32.902090
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision: str = "ce4f16f633f6"
down_revision: str | Sequence[str] | None = "4b2ffcbff662"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Mesmo texto de rag/tables.py: a expressão da coluna gerada não é comparada pelo Alembic.
TSV_EXPRESSION = (
    "setweight(to_tsvector('public.portuguese_unaccent'::regconfig, heading), 'A') || "
    "setweight(to_tsvector('public.portuguese_unaccent'::regconfig, content), 'B')"
)


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("CREATE EXTENSION IF NOT EXISTS unaccent")
    # Português com remoção de acentos antes do radical: "configuracao" casa com
    # "configuração". to_tsvector com uma configuração fixa é imutável e pode ser usado
    # em coluna gerada; a função unaccent() sozinha não pode.
    op.execute("CREATE TEXT SEARCH CONFIGURATION public.portuguese_unaccent (COPY = portuguese)")
    op.execute(
        "ALTER TEXT SEARCH CONFIGURATION public.portuguese_unaccent "
        "ALTER MAPPING FOR hword, hword_part, word WITH unaccent, portuguese_stem"
    )

    op.create_table(
        "kb_articles",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("slug", sa.String(length=120), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("module", sa.String(length=20), nullable=False),
        sa.Column("content_hash", sa.String(length=80), nullable=False),
        sa.Column("embedding_model", sa.String(length=100), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_kb_articles")),
        sa.UniqueConstraint("slug", name=op.f("uq_kb_articles_slug")),
    )
    op.create_table(
        "kb_chunks",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("article_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("heading", sa.String(length=300), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("embedding", Vector(1024), nullable=False),
        sa.Column(
            "tsv",
            postgresql.TSVECTOR(),
            sa.Computed(TSV_EXPRESSION, persisted=True),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["article_id"],
            ["kb_articles.id"],
            name=op.f("fk_kb_chunks_article_id_kb_articles"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_kb_chunks")),
        sa.UniqueConstraint(
            "article_id", "position", name=op.f("uq_kb_chunks_article_id_position")
        ),
    )
    op.create_index(
        "ix_kb_chunks_embedding",
        "kb_chunks",
        ["embedding"],
        unique=False,
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )
    op.create_index("ix_kb_chunks_tsv", "kb_chunks", ["tsv"], unique=False, postgresql_using="gin")


def downgrade() -> None:
    op.drop_index("ix_kb_chunks_tsv", table_name="kb_chunks", postgresql_using="gin")
    op.drop_index("ix_kb_chunks_embedding", table_name="kb_chunks", postgresql_using="hnsw")
    op.drop_table("kb_chunks")
    op.drop_table("kb_articles")
    op.execute("DROP TEXT SEARCH CONFIGURATION public.portuguese_unaccent")
    # As extensões ficam: outras partes do banco podem passar a usá-las.
