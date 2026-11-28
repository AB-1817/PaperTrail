"""Test models and helpers for search.

Dense vectors are the test-only hash encoder and the reranker is a stub, so these tests
check retrieval mechanics, not ranking quality. BM25 is the real FastEmbed model.
"""

from __future__ import annotations

import re

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.embeddings.models import ModelProvider, NLIModel, Reranker
from app.outbox.worker import Indexer

Sessions = async_sessionmaker[AsyncSession]


class PreferenceReranker:
    """Scores a text higher the more often it contains "preferred"."""

    model_id = "stub-reranker"

    def score(self, query: str, texts: list[str]) -> list[float]:
        return [float(text.lower().count("preferred")) for text in texts]


class WordNLI:
    """Stub inference: contradiction if the claim says "never", entailment if every
    word of the claim is in the passage, otherwise neutral."""

    model_id = "stub-nli"

    def scores(self, premise: str, hypothesis: str) -> dict[str, float]:
        passage = set(re.findall(r"\w+", premise.lower()))
        claim = set(re.findall(r"\w+", hypothesis.lower()))
        label = "neutral"
        if "never" in claim:
            label = "contradiction"
        elif claim <= passage:
            label = "entailment"
        return {
            name: (0.9 if name == label else 0.05)
            for name in ("entailment", "neutral", "contradiction")
        }


class StubModelProvider(ModelProvider):
    def reranker(self) -> Reranker:
        return PreferenceReranker()

    def nli(self) -> NLIModel:
        return WordNLI()


async def build_index(indexer: Indexer) -> None:
    await indexer.prepare()
    while await indexer.process_batch():
        pass
