"""Checks made before a document is accepted for processing."""

from __future__ import annotations

import re
from urllib.parse import urlparse

from fastapi import status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.security import Resolver, SSRFError, resolve_public_address, validate_pdf_url
from app.ingestion.normalizer import normalize_doi
from app.providers.base import ProviderError
from app.providers.unpaywall import UnpaywallAdapter

_ARXIV_PATH = re.compile(r"^/(?:pdf|abs)/(?P<id>.+?)(?:v\d+)?(?:\.pdf)?/?$", re.IGNORECASE)
_ARXIV_DOI = "10.48550/arxiv."


def _rejected(code: str, message: str) -> AppError:
    return AppError(status.HTTP_400_BAD_REQUEST, code, message)


async def check_url(url: str, access_type: str, resolver: Resolver) -> None:
    try:
        validate_pdf_url(url, require_allowlist=access_type != "unpaywall_oa")
        await resolve_public_address(urlparse(url).hostname or "", resolver)
    except SSRFError as exc:
        raise _rejected("PDF_URL_REJECTED", str(exc)) from exc


async def _arxiv_ids(db: AsyncSession, paper_id: str, doi: str | None) -> set[str]:
    rows = await db.execute(
        text(
            "SELECT provider_id FROM paper_sources " "WHERE paper_id = :id AND provider = 'arxiv'"
        ),
        {"id": paper_id},
    )
    ids = {re.sub(r"v\d+$", "", str(value).lower()) for value in rows.scalars()}
    if doi and doi.startswith(_ARXIV_DOI):
        ids.add(doi[len(_ARXIV_DOI) :])
    return ids


async def justify_access(
    db: AsyncSession, paper_id: str, url: str, access_type: str, unpaywall: UnpaywallAdapter
) -> str:
    """Why this file may be processed. Open-access files are shared with every user, so
    the URL must be verifiably the paper's own."""
    row = await db.execute(text("SELECT doi FROM papers WHERE id = :id"), {"id": paper_id})
    paper = row.first()
    if paper is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "PAPER_NOT_FOUND", "Paper not found")
    doi = normalize_doi(paper.doi)

    if access_type == "arxiv_oa":
        parsed = urlparse(url)
        host = parsed.hostname or ""
        if not (host == "arxiv.org" or host.endswith(".arxiv.org")):
            raise _rejected("ACCESS_TYPE_MISMATCH", "arxiv_oa requires an arXiv URL")
        match = _ARXIV_PATH.match(parsed.path)
        if not match or match.group("id").lower() not in await _arxiv_ids(db, paper_id, doi):
            raise _rejected("ACCESS_TYPE_MISMATCH", "this arXiv file is not this paper")
        return f"arXiv open-access preprint {match.group('id')}"

    if access_type == "unpaywall_oa":
        known = await db.execute(
            text(
                "SELECT 1 FROM paper_sources WHERE paper_id = :id AND provider = 'unpaywall' "
                "AND raw_metadata ->> 'is_oa' = 'true' AND raw_metadata ->> 'pdf_url' = :url"
            ),
            {"id": paper_id, "url": url},
        )
        if known.first() is not None:
            return f"Unpaywall open-access location recorded for DOI {doi}"
        if doi and unpaywall.configured():
            try:
                location = await unpaywall.fetch_oa(doi)
            except ProviderError as exc:
                raise AppError(
                    status.HTTP_503_SERVICE_UNAVAILABLE,
                    "ACCESS_CHECK_UNAVAILABLE",
                    "Unpaywall could not be reached to verify access",
                ) from exc
            if location and location.is_oa and location.pdf_url == url:
                return f"Unpaywall open-access location confirmed for DOI {doi}"
        raise _rejected(
            "ACCESS_TYPE_MISMATCH", "Unpaywall does not list this URL as open access for the paper"
        )

    return "uploaded by a user who asserts the right to use it; private to that user"
