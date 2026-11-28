"""The four retrieval strategies (PAPERTRAIL.md 6.1 and 6.2), all read from Qdrant."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from qdrant_client import models

from app.embeddings.models import ModelProvider
from app.search.hybrid_fusion import rrf_fuse
from app.search.index import ABSTRACTS, VectorIndex

STRATEGIES = ("bm25_only", "dense_only", "hybrid_rrf", "hybrid_rerank")
TOP_N = 150  # candidates taken from each retriever
RRF_K = 60
RERANK_HEAD = 50  # candidates scored by the cross-encoder

# Returns the text to rerank for each id that still exists.
TextLoader = Callable[[list[str]], Awaitable[dict[str, str]]]


@dataclass
class Hit:
    id: str
    score: float = 0.0
    bm25_score: float | None = None
    dense_score: float | None = None
    rrf_score: float | None = None
    rerank_score: float | None = None


async def retrieve(
    index: VectorIndex,
    provider: ModelProvider,
    strategy: str,
    query: str,
    query_filter: models.Filter | None,
    load_texts: TextLoader,
) -> list[Hit]:
    """Ranked candidates, best first. Raises if the index or a needed model is missing."""
    if strategy not in STRATEGIES:
        raise ValueError(f"Unknown strategy {strategy}")

    async def lexical() -> list[tuple[str, float]]:
        if strategy == "dense_only":
            return []
        values = await asyncio.to_thread(lambda: provider.sparse().query(query))
        return await index.sparse_search(ABSTRACTS, values, query_filter, TOP_N)

    async def semantic() -> list[tuple[str, float]]:
        if strategy == "bm25_only":
            return []
        vector = await asyncio.to_thread(lambda: provider.dense().query(query))
        return await index.dense_search(ABSTRACTS, vector, query_filter, TOP_N)

    bm25, dense = await asyncio.gather(lexical(), semantic())
    bm25_scores, dense_scores = dict(bm25), dict(dense)

    if strategy == "bm25_only":
        return [Hit(i, score, bm25_score=score) for i, score in bm25]
    if strategy == "dense_only":
        return [Hit(i, score, dense_score=score) for i, score in dense]

    hits = [
        Hit(
            paper_id,
            score,
            bm25_score=bm25_scores.get(paper_id),
            dense_score=dense_scores.get(paper_id),
            rrf_score=score,
        )
        for paper_id, score in rrf_fuse([[i for i, _ in bm25], [i for i, _ in dense]], k=RRF_K)
    ]
    if strategy == "hybrid_rrf":
        return hits
    return await _rerank(provider, query, hits[:RERANK_HEAD], load_texts)


async def _rerank(
    provider: ModelProvider, query: str, head: list[Hit], load_texts: TextLoader
) -> list[Hit]:
    if not head:
        return []
    texts = await load_texts([hit.id for hit in head])
    scored = [hit for hit in head if hit.id in texts]
    if not scored:
        return []
    scores = await asyncio.to_thread(
        lambda: provider.reranker().score(query, [texts[hit.id] for hit in scored])
    )
    for hit, score in zip(scored, scores, strict=True):
        hit.rerank_score = score
        hit.score = score
    return sorted(scored, key=lambda hit: (-hit.score, hit.id))
