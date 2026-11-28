"""Search: retrieve ids from the index, then read the papers from PostgreSQL."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.embeddings.models import ModelProvider
from app.search.filters import FilterSpec, build_qdrant_filter
from app.search.index import ABSTRACTS, VectorIndex
from app.search.result_explainer import explain_result
from app.search.retrieval import Hit, retrieve

logger = structlog.get_logger(__name__)


@dataclass
class SearchPage:
    results: list[dict[str, Any]] = field(default_factory=list)
    total: int = 0  # ranked results that can be paged through
    matching_filters: int = 0  # indexed papers that pass the filters
    indexed_papers: int = 0
    models: dict[str, str] = field(default_factory=dict)
    missing_from_database: int = 0

    @property
    def state(self) -> str:
        return "ready" if self.indexed_papers else "empty"


def paper_text(title: str, abstract: str | None) -> str:
    """The text that is embedded and reranked for a paper."""
    return f"{title}\n{abstract or ''}".strip()


async def load_texts(db: AsyncSession, ids: list[str]) -> dict[str, str]:
    rows = await db.execute(
        text("SELECT id, title, abstract FROM papers WHERE id = ANY(CAST(:ids AS uuid[]))"),
        {"ids": ids},
    )
    return {str(row.id): paper_text(row.title, row.abstract) for row in rows}


async def load_papers(db: AsyncSession, ids: list[str]) -> dict[str, dict[str, Any]]:
    if not ids:
        return {}
    rows = await db.execute(
        text(
            """
            SELECT p.id, p.doi, p.title, p.abstract, p.year, p.venue, p.open_access, p.oa_url,
                COALESCE((
                    SELECT jsonb_agg(
                        jsonb_build_object('name', a.name, 'position', pa.position)
                        ORDER BY pa.position
                    )
                    FROM paper_authors pa
                    JOIN authors a ON a.id = pa.author_id
                    WHERE pa.paper_id = p.id
                ), '[]'::jsonb) AS authors,
                ARRAY(
                    SELECT DISTINCT t.topic FROM paper_topics t
                    WHERE t.paper_id = p.id ORDER BY t.topic
                ) AS topics,
                ARRAY(
                    SELECT DISTINCT s.provider FROM paper_sources s
                    WHERE s.paper_id = p.id ORDER BY s.provider
                ) AS source_providers,
                (SELECT count(*) FROM paper_references r WHERE r.cited_paper_id = p.id)
                    AS citations_in_library
            FROM papers p
            WHERE p.id = ANY(CAST(:ids AS uuid[]))
            """
        ),
        {"ids": ids},
    )
    papers: dict[str, dict[str, Any]] = {}
    for row in rows.mappings():
        paper = dict(row)
        paper["id"] = str(paper["id"])
        if isinstance(paper["authors"], str):
            paper["authors"] = json.loads(paper["authors"])
        paper["topics"] = list(paper["topics"])
        paper["source_providers"] = list(paper["source_providers"])
        papers[paper["id"]] = paper
    return papers


def _result(query: str, hit: Hit, paper: dict[str, Any]) -> dict[str, Any]:
    return {
        **paper,
        "score": round(hit.score, 6),
        "explanation": explain_result(query, paper, hit),
    }


async def search(
    db: AsyncSession,
    index: VectorIndex,
    provider: ModelProvider,
    *,
    query: str,
    strategy: str,
    filters: FilterSpec,
    page: int,
    per_page: int,
) -> SearchPage:
    outcome = SearchPage(indexed_papers=await index.count(ABSTRACTS))
    if not outcome.indexed_papers:
        return outcome
    query_filter = build_qdrant_filter(filters)
    outcome.matching_filters = (
        outcome.indexed_papers
        if query_filter is None
        else await index.count(ABSTRACTS, query_filter)
    )

    hits = await retrieve(
        index, provider, strategy, query, query_filter, lambda ids: load_texts(db, ids)
    )
    outcome.total = len(hits)
    if strategy != "dense_only":
        outcome.models["sparse"] = provider.sparse().model_id
    if strategy != "bm25_only":
        outcome.models["embedding"] = provider.dense().model_id
    if strategy == "hybrid_rerank" and hits:
        outcome.models["reranker"] = provider.reranker().model_id

    page_hits = hits[(page - 1) * per_page : page * per_page]
    papers = await load_papers(db, [hit.id for hit in page_hits])
    for hit in page_hits:
        if hit.id in papers:
            outcome.results.append(_result(query, hit, papers[hit.id]))
        else:
            # Deleted from the database; the outbox has not removed the point yet.
            outcome.missing_from_database += 1
    if outcome.missing_from_database:
        logger.warning("search_index_stale", missing=outcome.missing_from_database)
    return outcome
