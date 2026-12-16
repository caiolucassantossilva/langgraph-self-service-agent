"""Embeddings: interface própria, implementação local (Ollama) e uma falsa para testes.

O alias `embed` não tem fallback para outro modelo (§10): vetores de modelos diferentes
não são comparáveis. Se o modelo falhar, a busca segue só com texto.
"""

import hashlib
import math
import re
import unicodedata
from typing import Any, Protocol

import litellm
import openai

DIMENSIONS = 1024  # bge-m3; a coluna kb_chunks.embedding tem este tamanho

Vector = list[float]


class EmbeddingUnavailable(Exception):
    """O modelo de embeddings não respondeu ou respondeu algo inutilizável."""


class Embedder(Protocol):
    @property
    def model(self) -> str:
        """Identifica o modelo, para saber quando os vetores gravados ficaram obsoletos."""
        ...

    async def embed(self, texts: list[str]) -> list[Vector]: ...


class LiteLLMEmbedder:
    """bge-m3 servido pelo Ollama local, chamado pelo LiteLLM."""

    def __init__(
        self, *, model: str, api_base: str, timeout_s: float = 60, on_cpu: bool = False
    ) -> None:
        """`on_cpu` libera a placa de vídeo para um modelo de chat local (ADR 0006)."""
        self._model = model
        self._api_base = api_base
        self._timeout_s = timeout_s
        self._options = {"num_gpu": 0} if on_cpu else {}

    @property
    def model(self) -> str:
        return self._model

    async def embed(self, texts: list[str]) -> list[Vector]:
        if not texts:
            return []
        try:
            response: Any = await litellm.aembedding(
                model=self._model,
                input=texts,
                api_base=self._api_base,
                timeout=self._timeout_s,
                **self._options,
            )
        # O LiteLLM converte falhas de conexão e de HTTP nas exceções do SDK da OpenAI.
        except (openai.APIError, litellm.exceptions.APIConnectionError) as error:
            raise EmbeddingUnavailable(f"{self._model} indisponível") from error
        vectors: list[Vector] = [item["embedding"] for item in response.data]
        if len(vectors) != len(texts) or any(len(v) != DIMENSIONS for v in vectors):
            raise EmbeddingUnavailable(f"{self._model} devolveu vetores de tamanho inesperado")
        return vectors


class HashingEmbedder:
    """Vetores derivados das palavras do texto. Sem rede: para testes e para o CI.

    Textos com palavras em comum ficam próximos, o que basta para testar a busca sem o
    Ollama. Não captura sinônimos nem significado.
    """

    @property
    def model(self) -> str:
        return "hashing-test"

    async def embed(self, texts: list[str]) -> list[Vector]:
        return [_hash_vector(text) for text in texts]


def normalize_words(text: str) -> list[str]:
    """Minúsculas, sem acentos, só palavras com 3 letras ou mais."""
    plain = unicodedata.normalize("NFKD", text.lower()).encode("ascii", "ignore").decode()
    return [word for word in re.findall(r"[a-z0-9]+", plain) if len(word) >= 3]


def _hash_vector(text: str) -> Vector:
    vector = [0.0] * DIMENSIONS
    for word in normalize_words(text):
        digest = hashlib.blake2b(word.encode(), digest_size=8).digest()
        index = int.from_bytes(digest[:4], "big") % DIMENSIONS
        vector[index] += 1.0 if digest[4] % 2 else -1.0
    norm = math.sqrt(sum(x * x for x in vector))
    if norm == 0:
        vector[0] = 1.0  # texto sem palavras: um vetor qualquer, mas válido
        return vector
    return [x / norm for x in vector]
