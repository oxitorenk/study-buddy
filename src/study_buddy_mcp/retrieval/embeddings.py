"""Pluggable local embedding layer with strict lazy-loading via fastembed."""

from __future__ import annotations

import math
from typing import Any, Protocol

from study_buddy_mcp.config import Settings


class EmbeddingProvider(Protocol):
    """Protocol for pluggable text embedding backends."""

    dimension: int

    def embed_passages(self, texts: list[str]) -> list[list[float]]:
        """Embed a batch of document passages into L2-normalized vectors."""
        ...

    def embed_query(self, text: str) -> list[float]:
        """Embed a single search query into an L2-normalized vector."""
        ...


def _l2_normalize(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vec))
    if norm == 0.0:
        return vec
    return [x / norm for x in vec]


def _ensure_prefix(text: str, prefix: str) -> str:
    if text.startswith(prefix):
        return text
    return f"{prefix}{text}"


class FastEmbedProvider:
    """Local ONNX embedding provider using fastembed with lazy model initialization."""

    def __init__(
        self,
        model_name: str = "intfloat/multilingual-e5-large",
        dimension: int = 1024,
    ) -> None:
        self.model_name = model_name
        self.dimension = dimension
        self._model: Any = None

    def _ensure_model(self) -> Any:
        if self._model is None:
            from fastembed import TextEmbedding

            self._model = TextEmbedding(model_name=self.model_name)
        return self._model

    def embed_passages(self, texts: list[str]) -> list[list[float]]:
        """Embed passages, prepending 'passage: ' when absent, L2-normalized."""
        if not texts:
            return []
        prefixed = [_ensure_prefix(t, "passage: ") for t in texts]
        model = self._ensure_model()
        return [_l2_normalize([float(x) for x in vec]) for vec in model.embed(prefixed)]

    def embed_query(self, text: str) -> list[float]:
        """Embed a query, prepending 'query: ' when absent, L2-normalized."""
        prefixed = _ensure_prefix(text, "query: ")
        model = self._ensure_model()
        raw = next(iter(model.embed([prefixed])))
        return _l2_normalize([float(x) for x in raw])


def create_embedding_provider(settings: Settings) -> EmbeddingProvider:
    """Factory that constructs the configured EmbeddingProvider."""
    return FastEmbedProvider(
        model_name=settings.embedding_model,
        dimension=settings.embedding_dim,
    )
