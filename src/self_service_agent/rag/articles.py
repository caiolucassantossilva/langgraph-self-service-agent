"""Leitura dos artigos em Markdown e divisão em trechos (chunks).

Formato de um artigo em data/kb/:

    ---
    slug: fechamento-fiscal-mensal
    title: Como fazer o fechamento fiscal mensal
    module: FIS
    ---
    Parágrafo de introdução.

    ## Primeira seção
    ...

Cada seção `##` vira um trecho; a introdução entra no primeiro. O título do artigo vai
junto no cabeçalho de cada trecho, para o trecho fazer sentido sozinho na busca.
"""

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid5

_NAMESPACE = UUID("8d6f2b0e-4c1a-4e5b-9f3d-2a7c6e1b5d90")
_FRONT_MATTER = re.compile(r"\A---\n(?P<meta>.*?)\n---\n(?P<body>.*)\Z", re.DOTALL)
_REQUIRED = ("slug", "title", "module")
# Seções maiores que isso são divididas por parágrafo.
MAX_CHUNK_CHARS = 1500


class ArticleFormatError(ValueError):
    pass


@dataclass(frozen=True)
class Chunk:
    id: UUID
    position: int
    heading: str
    content: str

    @property
    def text_for_embedding(self) -> str:
        return f"{self.heading}\n\n{self.content}"


@dataclass(frozen=True)
class Article:
    id: UUID
    slug: str
    title: str
    module: str
    content_hash: str
    chunks: tuple[Chunk, ...]


def article_id(slug: str) -> UUID:
    return uuid5(_NAMESPACE, f"article:{slug}")


def parse_article(text: str, *, source: str = "<texto>") -> Article:
    match = _FRONT_MATTER.match(text.replace("\r\n", "\n"))
    if match is None:
        raise ArticleFormatError(f"{source}: falta o cabeçalho entre linhas ---")
    meta = dict(line.split(":", 1) for line in match["meta"].splitlines() if ":" in line)
    meta = {key.strip(): value.strip() for key, value in meta.items()}
    if missing := [key for key in _REQUIRED if not meta.get(key)]:
        raise ArticleFormatError(f"{source}: faltam os campos {', '.join(missing)}")

    slug, title = meta["slug"], meta["title"]
    content_hash = "sha256:" + hashlib.sha256(text.encode()).hexdigest()
    sections = _split_sections(match["body"])
    if not sections:
        raise ArticleFormatError(f"{source}: artigo sem conteúdo")

    chunks: list[Chunk] = []
    for section, content in sections:
        for part in _split_long(content):
            position = len(chunks)
            chunks.append(
                Chunk(
                    # O ID muda quando o texto muda: uma citação antiga não aponta para
                    # um conteúdo diferente do que foi citado.
                    id=uuid5(_NAMESPACE, f"chunk:{slug}:{position}:{_short_hash(part)}"),
                    position=position,
                    heading=f"{title} — {section}",
                    content=part,
                )
            )
    return Article(
        id=article_id(slug),
        slug=slug,
        title=title,
        module=meta["module"],
        content_hash=content_hash,
        chunks=tuple(chunks),
    )


def load_articles(directory: Path) -> list[Article]:
    articles = [
        parse_article(path.read_text(encoding="utf-8"), source=path.name)
        for path in sorted(directory.glob("*.md"))
    ]
    slugs = [article.slug for article in articles]
    if duplicated := {slug for slug in slugs if slugs.count(slug) > 1}:
        raise ArticleFormatError(f"slugs repetidos: {', '.join(sorted(duplicated))}")
    return articles


def _split_sections(body: str) -> list[tuple[str, str]]:
    """Devolve (título da seção, texto). A introdução vai para a primeira seção."""
    intro, *rest = re.split(r"^## +", body.strip(), flags=re.MULTILINE)
    sections: list[tuple[str, str]] = []
    for block in rest:
        heading, _, content = block.partition("\n")
        sections.append((heading.strip(), content.strip()))
    intro = intro.strip()
    if not sections:
        return [("Visão geral", intro)] if intro else []
    if intro:
        heading, content = sections[0]
        sections[0] = (heading, f"{intro}\n\n{content}")
    return [(heading, content) for heading, content in sections if content]


def _split_long(content: str) -> list[str]:
    if len(content) <= MAX_CHUNK_CHARS:
        return [content]
    parts: list[str] = []
    current = ""
    for paragraph in content.split("\n\n"):
        if current and len(current) + len(paragraph) + 2 > MAX_CHUNK_CHARS:
            parts.append(current)
            current = paragraph
        else:
            current = f"{current}\n\n{paragraph}" if current else paragraph
    parts.append(current)
    return parts


def _short_hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]
