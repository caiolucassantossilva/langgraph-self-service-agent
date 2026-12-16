"""Leitura dos artigos e divisão em trechos."""

from pathlib import Path

import pytest

from self_service_agent.rag.articles import (
    MAX_CHUNK_CHARS,
    ArticleFormatError,
    article_id,
    load_articles,
    parse_article,
)

KB_DIR = Path(__file__).resolve().parents[3] / "data" / "kb"

ARTICLE = """---
slug: exemplo
title: Artigo de exemplo
module: FIN
---
Introdução do artigo.

## Primeira seção

Texto da primeira.

## Segunda seção

Texto da segunda.
"""


def test_each_section_becomes_a_chunk_with_the_intro_in_the_first() -> None:
    article = parse_article(ARTICLE)

    assert (article.slug, article.title, article.module) == ("exemplo", "Artigo de exemplo", "FIN")
    assert [c.heading for c in article.chunks] == [
        "Artigo de exemplo — Primeira seção",
        "Artigo de exemplo — Segunda seção",
    ]
    assert article.chunks[0].content == "Introdução do artigo.\n\nTexto da primeira."
    assert article.chunks[0].text_for_embedding.startswith("Artigo de exemplo — Primeira seção")


def test_article_without_sections_is_a_single_chunk() -> None:
    article = parse_article("---\nslug: s\ntitle: T\nmodule: M\n---\nSó um parágrafo.\n")

    [chunk] = article.chunks
    assert chunk.heading == "T — Visão geral"


def test_ids_are_stable_and_chunk_ids_follow_the_text() -> None:
    first, again = parse_article(ARTICLE), parse_article(ARTICLE)
    edited = parse_article(ARTICLE.replace("Texto da segunda.", "Texto novo."))

    assert first == again
    assert first.id == edited.id == article_id("exemplo")
    assert first.chunks[0].id == edited.chunks[0].id
    # Uma citação antiga não passa a apontar para um texto diferente do citado.
    assert first.chunks[1].id != edited.chunks[1].id
    assert first.content_hash != edited.content_hash


def test_long_sections_are_split_by_paragraph() -> None:
    paragraphs = "\n\n".join(f"Parágrafo {n}. " + "x" * 400 for n in range(8))
    article = parse_article(f"---\nslug: s\ntitle: T\nmodule: M\n---\n## Longa\n\n{paragraphs}\n")

    assert len(article.chunks) > 1
    assert all(len(c.content) <= MAX_CHUNK_CHARS for c in article.chunks)
    assert [c.position for c in article.chunks] == list(range(len(article.chunks)))


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("sem cabeçalho", "cabeçalho"),
        ("---\nslug: s\ntitle: T\n---\nTexto", "module"),
        ("---\nslug: s\ntitle: T\nmodule: M\n---\n", "sem conteúdo"),
    ],
)
def test_malformed_articles_are_rejected(text: str, message: str) -> None:
    with pytest.raises(ArticleFormatError, match=message):
        parse_article(text)


def test_repository_articles_are_valid() -> None:
    articles = load_articles(KB_DIR)

    assert 25 <= len(articles) <= 30  # §5 do plano
    assert {a.module for a in articles} >= {"FIN", "FIS", "EST", "FRT", "RH", "ACESSO"}
    assert all(len(c.content) <= MAX_CHUNK_CHARS for a in articles for c in a.chunks)
    # J1 depende deste artigo.
    assert "fechamento-fiscal-mensal" in {a.slug for a in articles}


def test_duplicated_slugs_are_rejected(tmp_path: Path) -> None:
    (tmp_path / "a.md").write_text(ARTICLE)
    (tmp_path / "b.md").write_text(ARTICLE)

    with pytest.raises(ArticleFormatError, match="exemplo"):
        load_articles(tmp_path)
