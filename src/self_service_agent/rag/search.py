"""Busca híbrida na base: texto em português e vetores, combinados por RRF.

Reciprocal Rank Fusion soma 1 / (k + posição) de cada lista. Usa só a posição, então
não precisa tornar comparáveis a nota do texto e a similaridade do vetor.

A fusão ordena, mas não diz se algum trecho responde à pergunta. Por isso há um corte
de evidência pela similaridade do vetor; sem vetor (modelo fora), vale a busca textual.
"""

import logging
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from typing import Protocol
from uuid import UUID

from sqlalchemy import Select, Text, cast, func, select
from sqlalchemy.dialects.postgresql import REGCONFIG

from self_service_agent.infra.db import Sessions
from self_service_agent.rag.articles import Article
from self_service_agent.rag.embeddings import Embedder, EmbeddingUnavailable, normalize_words
from self_service_agent.rag.tables import TEXT_SEARCH_CONFIG, KbArticleRow, KbChunkRow

logger = logging.getLogger(__name__)

RRF_K = 60  # valor usual na literatura; reduz o peso das primeiras posições


@dataclass(frozen=True)
class KbHit:
    chunk_id: UUID
    article_id: UUID
    title: str  # título do artigo
    heading: str  # título do artigo e da seção
    content: str
    score: float  # RRF: só serve para ordenar
    similarity: float | None = None  # cosseno com a pergunta; None se não houve vetor
    text_match: bool = False


class KnowledgeBase(Protocol):
    async def search(self, query: str, *, limit: int = 5) -> list[KbHit]:
        """Trechos com evidência suficiente, do mais para o menos relevante."""
        ...


def reciprocal_rank_fusion(
    rankings: Iterable[Sequence[UUID]], *, k: int = RRF_K
) -> dict[UUID, float]:
    scores: dict[UUID, float] = {}
    for ranking in rankings:
        for position, item in enumerate(ranking, start=1):
            scores[item] = scores.get(item, 0.0) + 1.0 / (k + position)
    return scores


@dataclass(frozen=True)
class EvidencePolicy:
    """Quando um trecho conta como evidência (calibração no ADR 0005).

    Com o bge-m3, os trechos que respondiam às perguntas de teste tiveram similaridade de
    0,56 a 0,72; os de perguntas fora da base, até 0,54. A busca textual com OU casa
    quase qualquer pergunta, então ela só ajuda a ordenar, não a aceitar.
    """

    min_similarity: float = 0.55

    def accepts(self, hit: KbHit) -> bool:
        if hit.similarity is None:  # sem vetor, a busca textual decide sozinha
            return hit.text_match
        return hit.similarity >= self.min_similarity


class PostgresKnowledgeBase:
    def __init__(
        self,
        sessions: Sessions,
        embedder: Embedder,
        *,
        candidates: int = 20,
        evidence: EvidencePolicy | None = None,
    ) -> None:
        self._sessions = sessions
        self._embedder = embedder
        self._candidates = candidates
        self._evidence = evidence or EvidencePolicy()

    async def search(self, query: str, *, limit: int = 5) -> list[KbHit]:
        if not query.strip():
            return []
        vector = await self._embed(query)

        async with self._sessions() as session:
            text_ids = list(await session.scalars(_text_query(query, self._candidates)))
            similarities: dict[UUID, float] = {}
            if vector is not None:
                distance = KbChunkRow.embedding.cosine_distance(vector)
                rows = await session.execute(
                    select(KbChunkRow.id, distance).order_by(distance).limit(self._candidates)
                )
                similarities = {chunk_id: 1.0 - float(d) for chunk_id, d in rows}

            scores = reciprocal_rank_fusion([text_ids, list(similarities)])
            if not scores:
                return []
            rows = await session.execute(
                select(KbChunkRow, KbArticleRow.title)
                .join(KbArticleRow, KbArticleRow.id == KbChunkRow.article_id)
                .where(KbChunkRow.id.in_(scores))
            )
            found = {
                chunk.id: KbHit(
                    chunk_id=chunk.id,
                    article_id=chunk.article_id,
                    title=title,
                    heading=chunk.heading,
                    content=chunk.content,
                    score=scores[chunk.id],
                    text_match=chunk.id in text_ids,
                )
                for chunk, title in rows
            }

        if vector is not None:
            # Trechos achados só pelo texto também precisam da similaridade para o corte.
            missing = [chunk_id for chunk_id in found if chunk_id not in similarities]
            similarities |= await self._similarities(missing, vector)
            found = {cid: replace(hit, similarity=similarities[cid]) for cid, hit in found.items()}

        hits = sorted(found.values(), key=lambda hit: hit.score, reverse=True)
        return [hit for hit in hits if self._evidence.accepts(hit)][:limit]

    async def _embed(self, query: str) -> list[float] | None:
        try:
            [vector] = await self._embedder.embed([query])
        except EmbeddingUnavailable:
            logger.warning("embeddings indisponíveis; busca só por texto")
            return None
        return vector

    async def _similarities(self, chunk_ids: list[UUID], vector: list[float]) -> dict[UUID, float]:
        if not chunk_ids:
            return {}
        distance = KbChunkRow.embedding.cosine_distance(vector)
        async with self._sessions() as session:
            rows = await session.execute(
                select(KbChunkRow.id, distance).where(KbChunkRow.id.in_(chunk_ids))
            )
            return {chunk_id: 1.0 - float(d) for chunk_id, d in rows}


def _text_query(query: str, limit: int) -> Select[UUID]:
    """Busca textual com OU entre as palavras.

    `plainto_tsquery` exige todas as palavras (E). Uma pergunta em linguagem natural
    raramente aparece inteira em um trecho, então o E é trocado por OU e a nota
    (`ts_rank_cd`) favorece quem tem mais palavras e as tem no título.
    """
    config = cast(TEXT_SEARCH_CONFIG, REGCONFIG)
    all_words = cast(func.plainto_tsquery(config, query), Text)
    any_word = func.to_tsquery(config, func.replace(all_words, " & ", " | "))
    rank = func.ts_rank_cd(KbChunkRow.tsv, any_word)
    return (
        select(KbChunkRow.id)
        .where(KbChunkRow.tsv.bool_op("@@")(any_word))
        .order_by(rank.desc(), KbChunkRow.id)
        .limit(limit)
    )


class InMemoryKnowledgeBase:
    """Busca por palavras em comum, sem banco nem vetores. Para testes do grafo."""

    def __init__(self, articles: Iterable[Article] = (), *, min_shared_words: int = 2) -> None:
        self._chunks = [(article, chunk) for article in articles for chunk in article.chunks]
        self._min_shared = min_shared_words
        self.queries: list[str] = []

    async def search(self, query: str, *, limit: int = 5) -> list[KbHit]:
        self.queries.append(query)
        words = set(normalize_words(query))
        scored: list[tuple[int, KbHit]] = []
        for article, chunk in self._chunks:
            shared = len(words & set(normalize_words(chunk.text_for_embedding)))
            if shared >= self._min_shared:
                hit = KbHit(
                    chunk_id=chunk.id,
                    article_id=article.id,
                    title=article.title,
                    heading=chunk.heading,
                    content=chunk.content,
                    score=float(shared),
                    text_match=True,
                )
                scored.append((shared, hit))
        scored.sort(key=lambda item: item[0], reverse=True)
        return [hit for _, hit in scored[:limit]]
