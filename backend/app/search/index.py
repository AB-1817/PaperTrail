"""The Qdrant collections (PAPERTRAIL.md 6.4): one dense and one BM25 vector per point."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

import httpx
import structlog
from qdrant_client import AsyncQdrantClient, models
from qdrant_client.http.exceptions import ResponseHandlingException, UnexpectedResponse

from app.core.config import Settings, get_settings
from app.embeddings.models import SparseValues

logger = structlog.get_logger(__name__)

DENSE = "dense"
SPARSE = "bm25"
ABSTRACTS = "paper_abstracts_v1"
CHUNKS = "document_chunks_v1"

_KEYWORD = models.PayloadSchemaType.KEYWORD
_INTEGER = models.PayloadSchemaType.INTEGER
_BOOL = models.PayloadSchemaType.BOOL
# Case-insensitive word matching for author filters.
_WORDS = models.TextIndexParams(
    type=models.TextIndexType.TEXT, tokenizer=models.TokenizerType.WORD, lowercase=True
)

PAYLOAD_INDEXES: dict[str, dict[str, models.PayloadSchemaType | models.TextIndexParams]] = {
    ABSTRACTS: {
        "paper_id": _KEYWORD,
        "doi": _KEYWORD,
        "year": _INTEGER,
        "open_access": _BOOL,
        "topics": _KEYWORD,
        "source_providers": _KEYWORD,
        "has_abstract": _BOOL,
        "author_names": _WORDS,
    },
    CHUNKS: {
        "chunk_id": _KEYWORD,
        "document_id": _KEYWORD,
        "paper_id": _KEYWORD,
        "page_number": _INTEGER,
        "section": _KEYWORD,
        "access_type": _KEYWORD,
        "owner_id": _KEYWORD,
    },
}


class IndexUnavailableError(RuntimeError):
    """Qdrant cannot be reached or refused the request."""


@contextmanager
def _errors() -> Iterator[None]:
    try:
        yield
    except (ResponseHandlingException, UnexpectedResponse, httpx.HTTPError) as exc:
        raise IndexUnavailableError(f"Search index error: {exc}") from exc


class VectorIndex:
    def __init__(self, client: AsyncQdrantClient, settings: Settings | None = None) -> None:
        self.client = client
        self.settings = settings or get_settings()

    def collection(self, base: str) -> str:
        return f"{self.settings.qdrant_collection_prefix}{base}"

    def version(self, base: str, dense_model_id: str) -> str:
        """Identifies what a point was built with; a change means it must be rebuilt."""
        s = self.settings
        return (
            f"{self.collection(base)}|{dense_model_id}@{s.embedding_model_version}"
            f"|{s.bm25_model}(k1={s.bm25_k1},b={s.bm25_b},avgdl={s.bm25_avg_len})"
        )

    async def ensure_collections(self) -> list[str]:
        """Create missing collections. Returns the base names that were created."""
        created: list[str] = []
        with _errors():
            for base, indexes in PAYLOAD_INDEXES.items():
                name = self.collection(base)
                if await self.client.collection_exists(name):
                    continue
                await self.client.create_collection(
                    collection_name=name,
                    vectors_config={
                        DENSE: models.VectorParams(
                            size=self.settings.embedding_dimensions,
                            distance=models.Distance.COSINE,
                        )
                    },
                    sparse_vectors_config={
                        SPARSE: models.SparseVectorParams(modifier=models.Modifier.IDF)
                    },
                    hnsw_config=models.HnswConfigDiff(m=16, ef_construct=100),
                )
                for field, schema in indexes.items():
                    await self.client.create_payload_index(
                        collection_name=name, field_name=field, field_schema=schema, wait=True
                    )
                logger.info("index_collection_created", collection=name)
                created.append(base)
        return created

    async def count(self, base: str, query_filter: models.Filter | None = None) -> int:
        """Points matching the filter; 0 when the collection does not exist yet."""
        name = self.collection(base)
        with _errors():
            if not await self.client.collection_exists(name):
                return 0
            result = await self.client.count(name, count_filter=query_filter, exact=True)
        return result.count

    async def upsert(self, base: str, points: list[models.PointStruct]) -> None:
        if not points:
            return
        with _errors():
            await self.client.upsert(self.collection(base), points=points, wait=True)

    async def delete(self, base: str, ids: list[str]) -> None:
        if not ids:
            return
        with _errors():
            await self.client.delete(
                self.collection(base),
                points_selector=models.PointIdsList(points=list(ids)),
                wait=True,
            )

    async def dense_search(
        self, base: str, vector: list[float], query_filter: models.Filter | None, limit: int
    ) -> list[tuple[str, float]]:
        return await self._search(base, DENSE, vector, query_filter, limit)

    async def sparse_search(
        self, base: str, values: SparseValues, query_filter: models.Filter | None, limit: int
    ) -> list[tuple[str, float]]:
        # A query made only of stop words has no terms to match.
        if not values.indices:
            return []
        vector = models.SparseVector(indices=values.indices, values=values.values)
        return await self._search(base, SPARSE, vector, query_filter, limit)

    async def _search(
        self,
        base: str,
        using: str,
        vector: list[float] | models.SparseVector,
        query_filter: models.Filter | None,
        limit: int,
    ) -> list[tuple[str, float]]:
        with _errors():
            response = await self.client.query_points(
                self.collection(base),
                query=vector,
                using=using,
                query_filter=query_filter,
                limit=limit,
                with_payload=False,
            )
        return [(str(point.id), float(point.score)) for point in response.points]


def create_client(settings: Settings) -> AsyncQdrantClient:
    return AsyncQdrantClient(
        url=settings.qdrant_url, api_key=settings.qdrant_api_key or None, timeout=30
    )


_index: VectorIndex | None = None


def get_vector_index() -> VectorIndex:
    global _index
    if _index is None:
        settings = get_settings()
        _index = VectorIndex(create_client(settings), settings)
    return _index
