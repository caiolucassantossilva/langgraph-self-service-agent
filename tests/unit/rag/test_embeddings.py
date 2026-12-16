from typing import Any

import litellm
import pytest

from self_service_agent.rag.embeddings import DIMENSIONS, LiteLLMEmbedder


@pytest.mark.parametrize(("on_cpu", "expected"), [(True, 0), (False, None)])
async def test_embedder_leaves_the_gpu_only_when_asked(
    monkeypatch: pytest.MonkeyPatch, on_cpu: bool, expected: int | None
) -> None:
    sent: dict[str, Any] = {}

    async def fake(**kwargs: Any) -> litellm.EmbeddingResponse:
        sent.update(kwargs)
        return litellm.EmbeddingResponse(data=[{"embedding": [0.0] * DIMENSIONS}])

    monkeypatch.setattr(litellm, "aembedding", fake)

    await LiteLLMEmbedder(model="ollama/teste", api_base="http://teste", on_cpu=on_cpu).embed(["a"])

    assert sent.get("num_gpu") == expected
