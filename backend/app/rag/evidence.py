"""Retrieve the passages an answer may cite (PAPERTRAIL.md 8.3).

Papers with readable full text are searched by chunk; other papers by abstract. Both
are labelled, ranked together by the reranker, and never include another user's upload.
"""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from typing import Literal

from qdrant_client import models
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.documents.access import PUBLIC_ACCESS_TYPES, VISIBLE_DOCUMENT_SQL
from app.embeddings.models import ModelProvider, SparseValues
from app.search.hybrid_fusion import rrf_fuse
from app.search.index import ABSTRACTS, CHUNKS, VectorIndex
from app.search.retrieval import RRF_K

Source = Literal["full_text", "abstract"]


@dataclass(frozen=True)
class Evidence:
    id: str  # the citation id: a chunk id, or a paper id for an abstract
    source: Source
    paper_id: str
    paper_title: str
    text: str
    page_number: int | None = None
    section: str | None = None
    year: int | None = None

    @property
    def chunk_id(self) -> str | None:
        return self.id if self.source == "full_text" else None


@dataclass
class Retrieval:
    retrieved: list[Evidence] = field(default_factory=list)  # every candidate
    selected: list[Evidence] = field(default_factory=list)  # best first, for the context


def _chunk_filter(paper_ids: list[str] | None, user_id: str) -> models.Filter:
    visible = models.Filter(
        should=[
            models.FieldCondition(
                key="access_type", match=models.MatchAny(any=list(PUBLIC_ACCESS_TYPES))
            ),
            models.FieldCondition(key="owner_id", match=models.MatchValue(value=user_id)),
        ]
    )
    must: list[models.Condition] = [visible]
    if paper_ids:
        must.append(models.FieldCondition(key="paper_id", match=models.MatchAny(any=paper_ids)))
    return models.Filter(must=must)


def _paper_filter(paper_ids: list[str] | None) -> models.Filter | None:
    if not paper_ids:
        return None
    return models.Filter(
        must=[models.FieldCondition(key="paper_id", match=models.MatchAny(any=paper_ids))]
    )


@dataclass(frozen=True)
class _Query:
    dense: list[float]
    sparse: SparseValues


async def _encode(provider: ModelProvider, question: str) -> _Query:
    dense = await asyncio.to_thread(lambda: provider.dense().query(question))
    sparse = await asyncio.to_thread(lambda: provider.sparse().query(question))
    return _Query(dense, sparse)


async def _hybrid_ids(
    index: VectorIndex,
    base: str,
    query: _Query,
    query_filter: models.Filter | None,
    limit: int,
) -> list[str]:
    if not await index.count(base):
        return []
    by_meaning, by_terms = await asyncio.gather(
        index.dense_search(base, query.dense, query_filter, limit),
        index.sparse_search(base, query.sparse, query_filter, limit),
    )
    fused = rrf_fuse([[i for i, _ in by_terms], [i for i, _ in by_meaning]], k=RRF_K)
    return [item for item, _ in fused[:limit]]


async def load_chunks(db: AsyncSession, ids: list[str], user_id: str) -> dict[str, Evidence]:
    """Chunks that exist and that this user may read, whatever the index says."""
    if not ids:
        return {}
    rows = await db.execute(
        text(
            f"""
            SELECT c.id, c.paper_id, c.text, c.page_number, c.section, p.title, p.year
            FROM document_chunks c
            JOIN documents d ON d.id = c.document_id
            JOIN papers p ON p.id = c.paper_id
            WHERE c.id = ANY(CAST(:ids AS uuid[])) AND {VISIBLE_DOCUMENT_SQL}
            """  # noqa: S608
        ),
        {"ids": ids, "user_id": user_id},
    )
    return {
        str(r.id): Evidence(
            str(r.id),
            "full_text",
            str(r.paper_id),
            r.title,
            r.text,
            r.page_number,
            r.section,
            r.year,
        )
        for r in rows
    }


async def load_abstracts(db: AsyncSession, ids: list[str]) -> dict[str, Evidence]:
    if not ids:
        return {}
    rows = await db.execute(
        text(
            "SELECT id, title, abstract, year FROM papers "
            "WHERE id = ANY(CAST(:ids AS uuid[])) AND coalesce(abstract, '') <> ''"
        ),
        {"ids": ids},
    )
    return {
        str(r.id): Evidence(
            str(r.id), "abstract", str(r.id), r.title, r.abstract, section="Abstract", year=r.year
        )
        for r in rows
    }


async def _papers_with_full_text(db: AsyncSession, ids: list[str], user_id: str) -> set[str]:
    if not ids:
        return set()
    rows = await db.execute(
        text(
            f"""
            SELECT DISTINCT c.paper_id FROM document_chunks c
            JOIN documents d ON d.id = c.document_id
            WHERE c.paper_id = ANY(CAST(:ids AS uuid[])) AND {VISIBLE_DOCUMENT_SQL}
            """  # noqa: S608
        ),
        {"ids": ids, "user_id": user_id},
    )
    return {str(value) for value in rows.scalars()}


async def retrieve_evidence(
    db: AsyncSession,
    index: VectorIndex,
    provider: ModelProvider,
    question: str,
    paper_ids: list[uuid.UUID] | None,
    user_id: uuid.UUID,
    *,
    candidates: int,
    top: int,
) -> Retrieval:
    scope = [str(p) for p in paper_ids] if paper_ids else None
    user = str(user_id)
    query = await _encode(provider, question)
    chunk_ids = await _hybrid_ids(index, CHUNKS, query, _chunk_filter(scope, user), candidates)
    chunks = await load_chunks(db, chunk_ids, user)
    paper_hits = await _hybrid_ids(index, ABSTRACTS, query, _paper_filter(scope), candidates)
    covered = await _papers_with_full_text(db, paper_hits, user)
    abstracts = await load_abstracts(db, [p for p in paper_hits if p not in covered])

    # Alternate between the two ranked lists so neither source crowds out the other.
    ranked_chunks = [chunks[i] for i in chunk_ids if i in chunks]
    ranked_abstracts = [abstracts[i] for i in paper_hits if i in abstracts]
    merged: list[Evidence] = []
    for position in range(max(len(ranked_chunks), len(ranked_abstracts))):
        merged += ranked_chunks[position : position + 1]
        merged += ranked_abstracts[position : position + 1]
    merged = merged[:candidates]
    if not merged:
        return Retrieval()

    scores = await asyncio.to_thread(
        lambda: provider.reranker().score(question, [f"{e.paper_title}\n{e.text}" for e in merged])
    )
    order = sorted(range(len(merged)), key=lambda i: (-scores[i], i))
    return Retrieval(retrieved=merged, selected=[merged[i] for i in order[:top]])


async def retrieve_balanced(
    db: AsyncSession,
    index: VectorIndex,
    provider: ModelProvider,
    question: str,
    paper_ids: list[uuid.UUID],
    user_id: uuid.UUID,
    *,
    candidates_per_paper: int,
    selected_per_paper: int,
) -> Retrieval:
    """Evidence from every paper: its best chunks, or its abstract without full text.

    `selected` lists the best passage of each paper first, then the second best.
    """
    user = str(user_id)
    query = await _encode(provider, question)
    per_paper: list[list[Evidence]] = []
    for paper_id in (str(p) for p in paper_ids):
        ids = await _hybrid_ids(
            index, CHUNKS, query, _chunk_filter([paper_id], user), candidates_per_paper
        )
        chunks = await load_chunks(db, ids, user)
        found = [chunks[i] for i in ids if i in chunks]
        if not found:
            found = list((await load_abstracts(db, [paper_id])).values())
        if found:
            per_paper.append(found)
    retrieved = [item for items in per_paper for item in items]
    if not retrieved:
        return Retrieval()

    scores = await asyncio.to_thread(
        lambda: provider.reranker().score(
            question, [f"{e.paper_title}\n{e.text}" for e in retrieved]
        )
    )
    score_of = {item.id: score for item, score in zip(retrieved, scores, strict=True)}
    ranked = [sorted(items, key=lambda e: -score_of[e.id]) for items in per_paper]
    selected: list[Evidence] = []
    for position in range(selected_per_paper):
        tier = [items[position] for items in ranked if position < len(items)]
        selected += sorted(tier, key=lambda e: -score_of[e.id])
    return Retrieval(retrieved=retrieved, selected=selected)
