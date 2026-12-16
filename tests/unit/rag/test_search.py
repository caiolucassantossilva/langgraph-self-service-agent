"""Partes da busca que não dependem do banco."""

from uuid import UUID

from self_service_agent.rag.articles import parse_article
from self_service_agent.rag.embeddings import DIMENSIONS, HashingEmbedder, normalize_words
from self_service_agent.rag.search import (
    EvidencePolicy,
    InMemoryKnowledgeBase,
    KbHit,
    reciprocal_rank_fusion,
)

A, B, C = UUID(int=1), UUID(int=2), UUID(int=3)


def test_rrf_rewards_items_found_by_both_searches() -> None:
    scores = reciprocal_rank_fusion([[A, B], [C, B]], k=60)

    assert max(scores, key=lambda item: scores[item]) == B
    assert scores[A] == scores[C] == 1 / 61
    assert scores[B] == 1 / 62 + 1 / 62


def test_rrf_with_one_empty_list_keeps_the_other_order() -> None:
    scores = reciprocal_rank_fusion([[], [C, A]])

    assert sorted(scores, key=lambda item: scores[item], reverse=True) == [C, A]


def hit(*, similarity: float | None, text_match: bool) -> KbHit:
    return KbHit(A, B, "T", "T — S", "conteúdo", 0.1, similarity, text_match)


def test_evidence_needs_similarity_when_there_is_a_vector() -> None:
    policy = EvidencePolicy(min_similarity=0.55)

    assert policy.accepts(hit(similarity=0.60, text_match=False))
    # Casar no texto não basta: a busca com OU casa quase qualquer pergunta.
    assert not policy.accepts(hit(similarity=0.50, text_match=True))


def test_without_vector_the_text_search_decides() -> None:
    policy = EvidencePolicy()

    assert policy.accepts(hit(similarity=None, text_match=True))
    assert not policy.accepts(hit(similarity=None, text_match=False))


async def test_hashing_embedder_is_deterministic_and_normalized() -> None:
    embedder = HashingEmbedder()

    [first, same, other] = await embedder.embed(
        ["Fechamento fiscal mensal", "fechamento FISCAL mensal", "Cadastro de veículo"]
    )

    assert len(first) == DIMENSIONS
    assert first == same  # sem diferença de caixa
    assert abs(sum(x * x for x in first) - 1) < 1e-9
    assert sum(x * y for x, y in zip(first, other, strict=True)) < 0.5


def test_words_are_normalized_without_accents() -> None:
    assert normalize_words("Configuração do Período, NF-e!") == [
        "configuracao",
        "periodo",
    ]


async def test_in_memory_kb_needs_shared_words() -> None:
    article = parse_article(
        "---\nslug: s\ntitle: Fechamento fiscal\nmodule: FIS\n---\nComo fechar o mês.\n"
    )
    kb = InMemoryKnowledgeBase([article])

    [found] = await kb.search("Como faço o fechamento fiscal?")
    assert found.title == "Fechamento fiscal"
    assert await kb.search("Previsão do tempo") == []
