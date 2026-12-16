"""Ingestão dos artigos de data/kb/ no Postgres, com embeddings.

Idempotente: só reprocessa artigos cujo texto ou modelo de embeddings mudou, e remove
os que saíram da pasta. Os embeddings são calculados antes de abrir a transação, para
ela não ficar aberta esperando o modelo.

Uso: `make kb-ingest` ou `python -m self_service_agent.rag.ingest [--dir data/kb]`.
"""

import argparse
import asyncio
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert

from self_service_agent.infra.db import Sessions, create_engine, create_sessions
from self_service_agent.rag.articles import Article, load_articles
from self_service_agent.rag.embeddings import Embedder, LiteLLMEmbedder
from self_service_agent.rag.tables import KbArticleRow, KbChunkRow
from self_service_agent.settings import get_settings

DEFAULT_DIR = Path("data/kb")
BATCH_SIZE = 16


@dataclass(frozen=True)
class IngestReport:
    added: int
    updated: int
    unchanged: int
    removed: int
    chunks_embedded: int


async def ingest(sessions: Sessions, embedder: Embedder, articles: list[Article]) -> IngestReport:
    async with sessions() as session:
        stored = {
            slug: (content_hash, model)
            for slug, content_hash, model in await session.execute(
                select(KbArticleRow.slug, KbArticleRow.content_hash, KbArticleRow.embedding_model)
            )
        }

    pending = [a for a in articles if stored.get(a.slug) != (a.content_hash, embedder.model)]
    chunks = [chunk for article in pending for chunk in article.chunks]
    vectors: list[list[float]] = []
    for start in range(0, len(chunks), BATCH_SIZE):
        batch = chunks[start : start + BATCH_SIZE]
        vectors += await embedder.embed([chunk.text_for_embedding for chunk in batch])
    vector_of = {chunk.id: vector for chunk, vector in zip(chunks, vectors, strict=True)}

    current = {article.slug for article in articles}
    removed = [slug for slug in stored if slug not in current]

    async with sessions.begin() as session:
        if removed:
            await session.execute(delete(KbArticleRow).where(KbArticleRow.slug.in_(removed)))
        for article in pending:
            values = {
                "title": article.title,
                "module": article.module,
                "content_hash": article.content_hash,
                "embedding_model": embedder.model,
            }
            await session.execute(
                insert(KbArticleRow)
                .values(id=article.id, slug=article.slug, **values)
                .on_conflict_do_update(index_elements=["slug"], set_=values)
            )
            await session.execute(delete(KbChunkRow).where(KbChunkRow.article_id == article.id))
            await session.execute(
                insert(KbChunkRow),
                [
                    {
                        "id": chunk.id,
                        "article_id": article.id,
                        "position": chunk.position,
                        "heading": chunk.heading,
                        "content": chunk.content,
                        "embedding": vector_of[chunk.id],
                    }
                    for chunk in article.chunks
                ],
            )

    return IngestReport(
        added=sum(1 for a in pending if a.slug not in stored),
        updated=sum(1 for a in pending if a.slug in stored),
        unchanged=len(articles) - len(pending),
        removed=len(removed),
        chunks_embedded=len(chunks),
    )


async def _main(directory: Path) -> None:
    settings = get_settings()
    embedder = LiteLLMEmbedder(model=settings.embedding_model, api_base=settings.ollama_base_url)
    engine = create_engine(settings.database_url.get_secret_value())
    try:
        report = await ingest(create_sessions(engine), embedder, load_articles(directory))
    finally:
        await engine.dispose()
    print(
        f"Base de conhecimento: {report.added} novos, {report.updated} atualizados, "
        f"{report.unchanged} sem mudança, {report.removed} removidos "
        f"({report.chunks_embedded} trechos com embedding novo)."
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Ingere os artigos da base de conhecimento.")
    parser.add_argument("--dir", type=Path, default=DEFAULT_DIR)
    asyncio.run(_main(parser.parse_args().dir))
