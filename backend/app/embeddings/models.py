"""The models behind search: dense and sparse encoders and the cross-encoder reranker.

A model that cannot be loaded raises `ModelUnavailableError`. There is no substitute
model: callers fail visibly instead of ranking with something else.
"""

from __future__ import annotations

import hashlib
import math
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import structlog

from app.core.config import Settings, get_settings

logger = structlog.get_logger(__name__)

HASH_MODEL_ID = "test-hash-encoder"


class ModelUnavailableError(RuntimeError):
    """A search model could not be loaded."""


@dataclass(frozen=True)
class SparseValues:
    indices: list[int]
    values: list[float]


class DenseEncoder(Protocol):
    model_id: str

    def documents(self, texts: list[str]) -> list[list[float]]: ...

    def query(self, text: str) -> list[float]: ...


class SparseEncoder(Protocol):
    model_id: str

    def documents(self, texts: list[str]) -> list[SparseValues]: ...

    def query(self, text: str) -> SparseValues: ...


class Reranker(Protocol):
    model_id: str

    def score(self, query: str, texts: list[str]) -> list[float]: ...


def model_cache_dir(settings: Settings) -> str:
    """A durable location; the library default is the temporary directory."""
    configured = settings.fastembed_cache_dir
    return configured or str(Path.home() / ".cache" / "papertrail" / "models")


class FastEmbedDense:
    def __init__(self, settings: Settings) -> None:
        from fastembed import TextEmbedding

        self.model_id = settings.embedding_model
        self._model = TextEmbedding(model_name=self.model_id, cache_dir=model_cache_dir(settings))
        self._dimensions = settings.embedding_dimensions
        size = len(self.query("dimension check"))
        if size != self._dimensions:
            raise ValueError(f"{self.model_id} produces {size} dimensions, not {self._dimensions}")

    def documents(self, texts: list[str]) -> list[list[float]]:
        return [vector.tolist() for vector in self._model.passage_embed(texts)]

    def query(self, text: str) -> list[float]:
        return [float(v) for v in next(iter(self._model.query_embed(text)))]


class HashDense:
    """Deterministic bag-of-words vectors, for tests only. Carries no meaning."""

    model_id = HASH_MODEL_ID

    def __init__(self, dimensions: int) -> None:
        self._dimensions = dimensions

    def documents(self, texts: list[str]) -> list[list[float]]:
        return [self.query(text) for text in texts]

    def query(self, text: str) -> list[float]:
        vector = [0.0] * self._dimensions
        for token in text.lower().split():
            digest = hashlib.sha256(token.encode("utf-8")).digest()
            index = int.from_bytes(digest[:4], "big") % self._dimensions
            vector[index] += 1.0 if digest[4] % 2 == 0 else -1.0
        norm = math.sqrt(sum(v * v for v in vector))
        if norm == 0:
            vector[0], norm = 1.0, 1.0
        return [v / norm for v in vector]


class FastEmbedSparse:
    """BM25 term weights. Qdrant applies the inverse document frequency."""

    def __init__(self, settings: Settings) -> None:
        from fastembed import SparseTextEmbedding

        self.model_id = settings.bm25_model
        self._model = SparseTextEmbedding(
            model_name=self.model_id,
            cache_dir=model_cache_dir(settings),
            k=settings.bm25_k1,
            b=settings.bm25_b,
            avg_len=settings.bm25_avg_len,
        )

    @staticmethod
    def _values(embedding: Any) -> SparseValues:
        return SparseValues(
            [int(i) for i in embedding.indices], [float(v) for v in embedding.values]
        )

    def documents(self, texts: list[str]) -> list[SparseValues]:
        return [self._values(e) for e in self._model.passage_embed(texts)]

    def query(self, text: str) -> SparseValues:
        return self._values(next(iter(self._model.query_embed(text))))


class FastEmbedReranker:
    def __init__(self, settings: Settings) -> None:
        from fastembed.rerank.cross_encoder import TextCrossEncoder

        self.model_id = settings.reranker_model
        self._model = TextCrossEncoder(
            model_name=self.model_id, cache_dir=model_cache_dir(settings)
        )

    def score(self, query: str, texts: list[str]) -> list[float]:
        return [float(score) for score in self._model.rerank(query, texts)]


class ModelProvider:
    """Loads each model once, on first use. Safe to call from worker threads."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self._loaded: dict[str, Any] = {}
        self._lock = threading.Lock()

    def _load(self, kind: str, name: str, factory: Any) -> Any:
        # A loaded model is returned without the lock, so the event loop never waits
        # behind another model that is still loading.
        if (model := self._loaded.get(kind)) is not None:
            return model
        with self._lock:
            if kind not in self._loaded:
                try:
                    self._loaded[kind] = factory()
                except Exception as exc:
                    logger.error("model_load_failed", model=name, error=str(exc))
                    raise ModelUnavailableError(f"Cannot load {name}: {exc}") from exc
                logger.info("model_loaded", model=name)
            return self._loaded[kind]

    def _dense_factory(self) -> DenseEncoder:
        backend = self.settings.embedding_backend
        if backend == "fastembed":
            return FastEmbedDense(self.settings)
        if backend == "hash" and self.settings.environment == "test":
            return HashDense(self.settings.embedding_dimensions)
        raise ValueError(
            f"EMBEDDING_BACKEND={backend} is not allowed; use fastembed "
            "(hash vectors are only for ENVIRONMENT=test)"
        )

    def dense(self) -> DenseEncoder:
        name = self.settings.embedding_model
        encoder: DenseEncoder = self._load("dense", name, self._dense_factory)
        return encoder

    def sparse(self) -> SparseEncoder:
        encoder: SparseEncoder = self._load(
            "sparse", self.settings.bm25_model, lambda: FastEmbedSparse(self.settings)
        )
        return encoder

    def reranker(self) -> Reranker:
        model: Reranker = self._load(
            "reranker", self.settings.reranker_model, lambda: FastEmbedReranker(self.settings)
        )
        return model


_provider: ModelProvider | None = None


def get_model_provider() -> ModelProvider:
    global _provider
    if _provider is None:
        _provider = ModelProvider()
    return _provider
