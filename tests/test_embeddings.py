"""Tests for lazy-loaded local embedding layer."""

from __future__ import annotations

import math
import sys
import types

from study_buddy_mcp.config import Settings
from study_buddy_mcp.retrieval.embeddings import (
    FastEmbedProvider,
    create_embedding_provider,
)


class _DummyTextEmbedding:
    init_calls: list[str] = []
    embed_inputs: list[list[str]] = []

    def __init__(self, model_name: str) -> None:
        _DummyTextEmbedding.init_calls.append(model_name)

    def embed(self, texts: list[str]):
        _DummyTextEmbedding.embed_inputs.append(list(texts))
        for _ in texts:
            yield [3.0, 4.0, 0.0, 0.0]


def test_fastembed_provider_lazy_load_prefixes_and_l2_norm(monkeypatch) -> None:
    _DummyTextEmbedding.init_calls.clear()
    _DummyTextEmbedding.embed_inputs.clear()

    fake_module = types.ModuleType("fastembed")
    fake_module.TextEmbedding = _DummyTextEmbedding  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "fastembed", fake_module)

    provider = FastEmbedProvider(model_name="test/e5", dimension=4)
    # Must NOT initialize model during __init__
    assert provider._model is None
    assert _DummyTextEmbedding.init_calls == []

    # Empty passages must return [] without loading model
    assert provider.embed_passages([]) == []
    assert provider._model is None
    assert _DummyTextEmbedding.init_calls == []

    # First real embed call lazily loads model and prepends passage:
    vecs = provider.embed_passages(["Estetik nedir?", "passage: Zaten önekli"])
    assert len(_DummyTextEmbedding.init_calls) == 1
    assert _DummyTextEmbedding.init_calls[0] == "test/e5"
    assert _DummyTextEmbedding.embed_inputs[-1] == [
        "passage: Estetik nedir?",
        "passage: Zaten önekli",
    ]
    assert len(vecs) == 2
    assert math.isclose(math.sqrt(sum(x * x for x in vecs[0])), 1.0, rel_tol=1e-6)
    assert math.isclose(vecs[0][0], 0.6, rel_tol=1e-6)
    assert math.isclose(vecs[0][1], 0.8, rel_tol=1e-6)

    # Query reuses already-loaded model and prepends query:
    qvec = provider.embed_query("Fenomen kavramı")
    assert len(_DummyTextEmbedding.init_calls) == 1
    assert _DummyTextEmbedding.embed_inputs[-1] == ["query: Fenomen kavramı"]
    assert math.isclose(math.sqrt(sum(x * x for x in qvec)), 1.0, rel_tol=1e-6)

    # Already-prefixed query is not double-prefixed
    provider.embed_query("query: Kiç nedir?")
    assert _DummyTextEmbedding.embed_inputs[-1] == ["query: Kiç nedir?"]


def test_create_embedding_provider_uses_settings() -> None:
    settings = Settings(embedding_model="custom/e5", embedding_dim=768)
    provider = create_embedding_provider(settings)
    assert isinstance(provider, FastEmbedProvider)
    assert provider.model_name == "custom/e5"
    assert provider.dimension == 768
    assert provider._model is None
