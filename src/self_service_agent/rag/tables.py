"""Tabelas da base de conhecimento.

Ficam em um metadata próprio: o seed apaga e recria todas as tabelas de domínio, e a
base não deve sumir com ele. A base é do produto e vale para todos os clientes, por
isso não tem `tenant_id`.
"""

from datetime import datetime
from uuid import UUID

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    Computed,
    DateTime,
    ForeignKey,
    Index,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import TSVECTOR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from self_service_agent.infra.tables import NAMING_CONVENTION
from self_service_agent.rag.embeddings import DIMENSIONS

# Português sem acentos: "configuracao" encontra "configuração". Criada na migração.
TEXT_SEARCH_CONFIG = "public.portuguese_unaccent"


class KbBase(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class KbArticleRow(KbBase):
    __tablename__ = "kb_articles"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(120), unique=True)
    title: Mapped[str] = mapped_column(String(200))
    module: Mapped[str] = mapped_column(String(20))
    # Detectam o que mudou desde a última ingestão: o texto ou o modelo de embeddings.
    content_hash: Mapped[str] = mapped_column(String(80))
    embedding_model: Mapped[str] = mapped_column(String(100))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class KbChunkRow(KbBase):
    __tablename__ = "kb_chunks"
    __table_args__ = (
        UniqueConstraint("article_id", "position"),
        Index(
            "ix_kb_chunks_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index("ix_kb_chunks_tsv", "tsv", postgresql_using="gin"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    article_id: Mapped[UUID] = mapped_column(ForeignKey("kb_articles.id", ondelete="CASCADE"))
    position: Mapped[int]
    heading: Mapped[str] = mapped_column(String(300))
    content: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list[float]] = mapped_column(Vector(DIMENSIONS))
    # O título da seção pesa mais que o corpo na busca textual.
    tsv: Mapped[str] = mapped_column(
        TSVECTOR,
        Computed(
            f"setweight(to_tsvector('{TEXT_SEARCH_CONFIG}'::regconfig, heading), 'A') || "
            f"setweight(to_tsvector('{TEXT_SEARCH_CONFIG}'::regconfig, content), 'B')",
            persisted=True,
        ),
    )
