"""Fetch from providers on demand and store the results.

Only papers that were actually stored are returned, with their database ids.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from typing import Any

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from app.ingestion.normalizer import normalize_doi
from app.ingestion.persist import persist_batch, persist_paper
from app.providers.arxiv import ArXivAdapter
from app.providers.base import NormalizedPaper
from app.providers.openalex import OpenAlexAdapter

logger = structlog.get_logger(__name__)

_ARXIV_ID_RE = re.compile(r"^\d{4}\.\d{4,5}(v\d+)?$|^[a-z\-]+/\d{7}$", re.IGNORECASE)


@dataclass
class LiveSearchOutcome:
    rows: list[dict[str, Any]] = field(default_factory=list)
    provider_errors: dict[str, str] = field(default_factory=dict)
    persist_failures: int = 0


def looks_like_arxiv_id(value: str) -> bool:
    return bool(_ARXIV_ID_RE.match(value.strip().lower().removeprefix("arxiv:")))


def looks_like_doi(value: str) -> bool:
    return value.strip().lower().removeprefix("doi:").startswith("10.") or "doi.org/10." in value


async def _resolve_by_id(identifier: str) -> NormalizedPaper | None:
    """The provider record for a DOI, an arXiv id or an OpenAlex work URL."""
    value = identifier.strip()
    if value.lower().startswith("doi:"):
        value = value[4:].strip()
    if looks_like_arxiv_id(value):
        return await ArXivAdapter().get_by_id(value)
    if looks_like_doi(value):
        return await OpenAlexAdapter().get_by_doi(value)
    if value.startswith("https://openalex.org/W"):
        works = await OpenAlexAdapter().works_by_ids([value])
        return works[0] if works else None
    return None


async def fetch_and_store_by_id(db: AsyncSession, identifier: str) -> str | None:
    """Store the identified paper and return its id, or None if no provider has it.

    Provider and database failures propagate to the caller.
    """
    paper = await _resolve_by_id(identifier)
    if paper is None:
        return None
    try:
        result = await persist_paper(db, paper)
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    return result.paper_id


async def live_search_and_store(db: AsyncSession, query: str, limit: int = 20) -> LiveSearchOutcome:
    """Search OpenAlex and arXiv concurrently and store what they return."""
    names = ("openalex", "arxiv")
    results = await asyncio.gather(
        OpenAlexAdapter().search(query, limit=limit),
        ArXivAdapter().search(query, limit=limit),
        return_exceptions=True,
    )

    outcome = LiveSearchOutcome()
    papers: list[NormalizedPaper] = []
    for name, found in zip(names, results, strict=True):
        if isinstance(found, BaseException):
            logger.warning("live_search_provider_failed", provider=name, error=str(found))
            outcome.provider_errors[name] = str(found)
        else:
            papers.extend(found)

    seen_keys: set[str] = set()
    unique: list[NormalizedPaper] = []
    for paper in papers:
        key = normalize_doi(paper.doi) or paper.provider_id
        if key not in seen_keys:
            seen_keys.add(key)
            unique.append(paper)

    stored = await persist_batch(db, unique[:limit])
    outcome.persist_failures = len(stored.errors)
    returned: set[str] = set()
    for paper, result in stored.stored:
        if result.paper_id in returned:
            continue
        returned.add(result.paper_id)
        outcome.rows.append(
            {
                "id": result.paper_id,
                "doi": normalize_doi(paper.doi),
                "title": paper.title,
                "abstract": paper.abstract or "",
                "year": paper.year,
                "venue": paper.venue,
                "open_access": paper.open_access,
                "oa_url": paper.oa_url,
                "authors": [{"name": a.name, "position": a.position} for a in paper.authors],
                "topics": paper.topics[:5],
                "source_providers": [paper.source_provider],
            }
        )
    return outcome
