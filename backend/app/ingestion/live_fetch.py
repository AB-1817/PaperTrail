"""Fetch one identified paper from a provider and store it.

Only a paper that was actually stored is returned, with its database id.
"""

from __future__ import annotations

import re

from sqlalchemy.ext.asyncio import AsyncSession

from app.ingestion.persist import persist_paper
from app.providers.arxiv import ArXivAdapter
from app.providers.base import NormalizedPaper
from app.providers.openalex import OpenAlexAdapter

_ARXIV_ID_RE = re.compile(r"^\d{4}\.\d{4,5}(v\d+)?$|^[a-z\-]+/\d{7}$", re.IGNORECASE)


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
