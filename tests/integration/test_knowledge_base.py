"""Ingestão e busca híbrida no Postgres, com embeddings falsos (sem Ollama no CI)."""

from collections.abc import AsyncIterator

import pytest
from sqlalchemy import func, select, text
from tests.integration.conftest import REFERENCE_DATE, ROOT

from self_service_agent.infra.db import Sessions
from self_service_agent.infra.seed import build_seed, load_seed
from self_service_agent.rag.articles import load_articles, parse_article
from self_service_agent.rag.embeddings import EmbeddingUnavailable, HashingEmbedder, Vector
from self_service_agent.rag.ingest import ingest
from self_service_agent.rag.search import EvidencePolicy, PostgresKnowledgeBase
from self_service_agent.rag.tables import KbArticleRow, KbChunkRow

pytestmark = pytest.mark.integration

ARTICLES = load_articles(ROOT / "data" / "kb")
# Os vetores por palavras ficam bem menos próximos que os do bge-m3.
LENIENT = EvidencePolicy(min_similarity=0.15)


class CountingEmbedder(HashingEmbedder):
    def __init__(self) -> None:
        self.embedded = 0

    async def embed(self, texts: list[str]) -> list[Vector]:
        self.embedded += len(texts)
        return await super().embed(texts)


class OfflineEmbedder(HashingEmbedder):
    async def embed(self, texts: list[str]) -> list[Vector]:
        raise EmbeddingUnavailable("Ollama fora")


@pytest.fixture
async def kb_sessions(sessions: Sessions) -> AsyncIterator[Sessions]:
    """Base vazia no começo e no fim: as tabelas kb_* não são recriadas pelo seed."""
    async with sessions.begin() as session:
        await session.execute(text("TRUNCATE kb_articles CASCADE"))
    yield sessions
    async with sessions.begin() as session:
        await session.execute(text("TRUNCATE kb_articles CASCADE"))


async def count_rows(sessions: Sessions, table: type[KbArticleRow] | type[KbChunkRow]) -> int:
    async with sessions() as session:
        return int(await session.scalar(select(func.count()).select_from(table)) or 0)


async def test_ingestion_is_idempotent(kb_sessions: Sessions) -> None:
    embedder = CountingEmbedder()

    first = await ingest(kb_sessions, embedder, ARTICLES)
    second = await ingest(kb_sessions, embedder, ARTICLES)

    chunks = sum(len(a.chunks) for a in ARTICLES)
    assert (first.added, first.chunks_embedded) == (len(ARTICLES), chunks)
    assert (second.added, second.updated, second.unchanged) == (0, 0, len(ARTICLES))
    assert embedder.embedded == chunks  # a segunda rodada não chamou o modelo
    assert await count_rows(kb_sessions, KbChunkRow) == chunks


async def test_changed_and_removed_articles_are_updated(kb_sessions: Sessions) -> None:
    await ingest(kb_sessions, HashingEmbedder(), ARTICLES)
    [first, second, *rest] = ARTICLES
    original = next(
        path.read_text()
        for path in (ROOT / "data" / "kb").glob("*.md")
        if f"slug: {first.slug}\n" in path.read_text()
    )
    edited = parse_article(original + "\nParágrafo novo.\n")

    report = await ingest(kb_sessions, HashingEmbedder(), [edited, *rest])

    assert (report.updated, report.removed, report.added) == (1, 1, 0)
    async with kb_sessions() as session:
        slugs = set(await session.scalars(select(KbArticleRow.slug)))
        chunk_ids = set(
            await session.scalars(select(KbChunkRow.id).where(KbChunkRow.article_id == edited.id))
        )
    assert second.slug not in slugs
    assert chunk_ids == {c.id for c in edited.chunks}


async def test_a_new_embedding_model_reprocesses_everything(kb_sessions: Sessions) -> None:
    class OtherModel(HashingEmbedder):
        @property
        def model(self) -> str:
            return "outro-modelo"

    await ingest(kb_sessions, HashingEmbedder(), ARTICLES)
    report = await ingest(kb_sessions, OtherModel(), ARTICLES)

    assert report.updated == len(ARTICLES)


async def test_hybrid_search_finds_the_article_of_j1(kb_sessions: Sessions) -> None:
    await ingest(kb_sessions, HashingEmbedder(), ARTICLES)
    kb = PostgresKnowledgeBase(kb_sessions, HashingEmbedder(), evidence=LENIENT)

    hits = await kb.search("Como configuro o fechamento fiscal mensal?", limit=3)

    assert hits[0].title == "Como fazer o fechamento fiscal mensal"
    assert all(h.similarity is not None for h in hits)
    assert hits == sorted(hits, key=lambda h: h.score, reverse=True)


async def test_text_search_ignores_accents_and_works_without_embeddings(
    kb_sessions: Sessions,
) -> None:
    await ingest(kb_sessions, HashingEmbedder(), ARTICLES)
    kb = PostgresKnowledgeBase(kb_sessions, OfflineEmbedder())

    hits = await kb.search("conciliacao bancaria extrato", limit=3)

    assert hits[0].title == "Como fazer a conciliação bancária"
    assert all(h.similarity is None and h.text_match for h in hits)


async def test_unrelated_question_has_no_evidence(kb_sessions: Sessions) -> None:
    await ingest(kb_sessions, HashingEmbedder(), ARTICLES)
    kb = PostgresKnowledgeBase(kb_sessions, HashingEmbedder())

    assert await kb.search("receita de bolo de cenoura com cobertura") == []
    assert await kb.search("   ") == []


async def test_reloading_the_seed_keeps_the_knowledge_base(kb_sessions: Sessions) -> None:
    await ingest(kb_sessions, HashingEmbedder(), ARTICLES)

    async with kb_sessions.begin() as session:
        await load_seed(session, build_seed(REFERENCE_DATE))

    assert await count_rows(kb_sessions, KbArticleRow) == len(ARTICLES)
