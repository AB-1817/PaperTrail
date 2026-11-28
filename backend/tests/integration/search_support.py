"""Test models and helpers for search.

Dense vectors are the test-only hash encoder and the reranker is a stub, so these tests
check retrieval mechanics, not ranking quality. BM25 is the real FastEmbed model.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.embeddings.models import ModelProvider, Reranker
from app.outbox.worker import Indexer

Sessions = async_sessionmaker[AsyncSession]


class PreferenceReranker:
    """Scores a text higher the more often it contains "preferred"."""

    model_id = "stub-reranker"

    def score(self, query: str, texts: list[str]) -> list[float]:
        return [float(text.lower().count("preferred")) for text in texts]


class StubModelProvider(ModelProvider):
    def reranker(self) -> Reranker:
        return PreferenceReranker()


async def build_index(indexer: Indexer) -> None:
    await indexer.prepare()
    while await indexer.process_batch():
        pass
