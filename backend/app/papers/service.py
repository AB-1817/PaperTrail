from __future__ import annotations

import uuid
from typing import Any

import structlog
from fastapi import HTTPException, status
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.ingestion.live_fetch import fetch_and_store_by_id, looks_like_arxiv_id
from app.ingestion.normalizer import normalize_doi
from app.papers import repository
from app.papers.schemas import AuthorResponse, PaperListResponse, PaperResponse
from app.providers.arxiv import strip_version
from app.providers.base import ProviderError

logger = structlog.get_logger(__name__)


def _build_response(data: dict[str, Any]) -> PaperResponse:
    authors = [AuthorResponse(**a) for a in data.get("authors", [])]
    return PaperResponse(
        id=str(data["id"]),
        doi=data.get("doi"),
        title=data["title"],
        abstract=data.get("abstract"),
        year=data.get("year"),
        venue=data.get("venue"),
        volume=data.get("volume"),
        issue=data.get("issue"),
        open_access=data.get("open_access", False),
        oa_url=data.get("oa_url"),
        has_abstract=data.get("has_abstract", False),
        has_references=data.get("has_references", False),
        authors=authors,
        topics=data.get("topics", []),
        source_providers=data.get("source_providers", []),
    )


async def _lookup(db: AsyncSession, identifier: str) -> dict[str, Any] | None:
    """A stored paper by UUID, DOI or arXiv id."""
    try:
        return await repository.get_paper_by_id(db, uuid.UUID(identifier))
    except ValueError:
        pass
    value = identifier.strip()
    if looks_like_arxiv_id(value):
        arxiv_id = strip_version(value.lower().removeprefix("arxiv:"))
        return await repository.get_paper_by_source(db, "arxiv", arxiv_id)
    doi = normalize_doi(value)
    return await repository.get_paper_by_doi(db, doi) if doi else None


def _is_uuid(value: str) -> bool:
    try:
        uuid.UUID(value)
    except ValueError:
        return False
    return True


async def get_paper(
    db: AsyncSession, paper_id: str, *, fetch_unknown: bool = True
) -> PaperResponse:
    """
    Return a stored paper by UUID, DOI or arXiv id.

    An unknown DOI or arXiv id is fetched from its provider and stored first, so the
    response always carries a real database id.
    """
    try:
        data = await _lookup(db, paper_id)
        if data is None and fetch_unknown and not _is_uuid(paper_id):
            stored_id = await fetch_and_store_by_id(db, paper_id)
            if stored_id is not None:
                data = await repository.get_paper_by_id(db, uuid.UUID(stored_id))
    except ProviderError as exc:
        logger.warning("paper_provider_lookup_failed", paper_id=paper_id, error=str(exc))
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="The paper provider could not be reached",
        ) from exc
    except (SQLAlchemyError, OSError) as exc:
        logger.error("paper_database_unavailable", paper_id=paper_id, error=str(exc))
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="The paper library is unavailable",
        ) from exc

    if data is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Paper '{paper_id}' not found in local library or external providers",
        )
    return _build_response(data)


async def list_papers(db: AsyncSession, page: int, per_page: int) -> PaperListResponse:
    items, total = await repository.list_papers(db, page, per_page)

    results: list[PaperResponse] = []
    for item in items:
        authors = [AuthorResponse(**a) for a in item.get("authors", [])]
        results.append(
            PaperResponse(
                id=str(item["id"]),
                doi=item.get("doi"),
                title=item["title"],
                abstract=item.get("abstract"),
                year=item.get("year"),
                venue=item.get("venue"),
                volume=item.get("volume"),
                issue=item.get("issue"),
                open_access=item.get("open_access", False),
                oa_url=item.get("oa_url"),
                has_abstract=item.get("has_abstract", False),
                has_references=item.get("has_references", False),
                authors=authors,
                topics=item.get("topics", []),
                source_providers=item.get("source_providers", []),
            )
        )
    return PaperListResponse(
        data=results,
        meta={"page": page, "per_page": per_page, "total": total},
    )


async def get_references(db: AsyncSession, paper_id: str) -> list[dict[str, Any]]:
    """References of a paper identified by database id or DOI. 404 if it is unknown."""
    try:
        found: uuid.UUID | None = uuid.UUID(paper_id)
    except ValueError:
        found = None
    if found is None:
        paper = await repository.get_paper_by_doi(db, paper_id)
        if paper is None:
            raise HTTPException(status_code=404, detail="Paper not found")
        found = uuid.UUID(str(paper["id"]))
    elif await repository.get_paper_by_id(db, found) is None:
        raise HTTPException(status_code=404, detail="Paper not found")
    return await repository.get_paper_references(db, found)
