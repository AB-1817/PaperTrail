from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import structlog

from app.core.config import get_settings
from app.ingestion.normalizer import (
    normalize_doi,
    normalize_orcid,
    strip_markup,
    year_from_date_parts,
)
from app.providers.base import (
    NormalizedAuthor,
    NormalizedPaper,
    ProviderError,
    family_name_from,
)
from app.providers.http import ProviderHTTP

logger = structlog.get_logger(__name__)


class CrossrefAdapter:
    name = "crossref"

    def __init__(self, http: ProviderHTTP | None = None) -> None:
        self.http = http or ProviderHTTP(name=self.name)

    async def _message(self, url: str, params: dict[str, str], ttl_seconds: int) -> dict[str, Any]:
        email = get_settings().crossref_email
        if email:
            params = {**params, "mailto": email}
        body = await self.http.get_text(url, params, ttl_seconds=ttl_seconds)
        try:
            message = json.loads(body).get("message")
        except (json.JSONDecodeError, AttributeError) as exc:
            raise ProviderError(self.name, "response was not the expected JSON") from exc
        return message if isinstance(message, dict) else {}

    async def search(self, query: str, limit: int = 20) -> list[NormalizedPaper]:
        message = await self._message(
            "https://api.crossref.org/works", {"query": query, "rows": str(min(limit, 100))}, 3600
        )
        papers: list[NormalizedPaper] = []
        for item in message.get("items", []):
            try:
                paper = self._parse_item(item)
                if paper:
                    papers.append(paper)
            except Exception as exc:
                logger.warning("crossref_item_parse_error", error=str(exc))
        return papers

    async def get_by_doi(self, doi: str) -> NormalizedPaper | None:
        normalized = normalize_doi(doi)
        if not normalized:
            return None
        try:
            item = await self._message(f"https://api.crossref.org/works/{normalized}", {}, 86400)
        except ProviderError as exc:
            if exc.status_code == 404:
                return None
            raise
        paper = self._parse_item(item)
        if paper and paper.doi and normalize_doi(paper.doi) == normalized:
            return paper
        return None

    def _parse_item(self, item: dict[str, Any]) -> NormalizedPaper | None:
        titles = item.get("title") or []
        if not titles:
            return None
        title = strip_markup(titles[0])
        if not title:
            return None

        doi = normalize_doi(item.get("DOI"))
        abstract = strip_markup(item.get("abstract"))

        # Year from published date
        issued = item.get("issued", {}).get("date-parts")
        year = year_from_date_parts(issued)

        # Authors
        authors: list[NormalizedAuthor] = []
        for pos, auth in enumerate(item.get("author") or [], start=1):
            given = auth.get("given", "")
            family = auth.get("family", "")
            name = f"{given} {family}".strip() or "Unknown"
            orcid = normalize_orcid(auth.get("ORCID"))
            authors.append(
                NormalizedAuthor(
                    name=name,
                    family_name=family or family_name_from(name),
                    orcid=orcid,
                    institution=None,
                    position=pos,
                )
            )

        references = (normalize_doi(ref.get("DOI")) for ref in item.get("reference") or [])
        reference_dois = [ref for ref in references if ref]

        venues = item.get("container-title") or []
        venue = venues[0] if venues else None

        return NormalizedPaper(
            doi=doi,
            title=title,
            abstract=abstract,
            year=year,
            venue=venue,
            volume=item.get("volume"),
            issue=item.get("issue"),
            pages=item.get("page"),
            open_access=False,
            oa_url=None,
            access_license=None,
            authors=authors,
            topics=[],
            reference_dois=reference_dois,
            source_provider=self.name,
            provider_id=str(doi or item.get("DOI", "")),
            raw_metadata=item,
            fetched_at=datetime.now(UTC),
            has_abstract=abstract is not None,
            has_references=bool(reference_dois),
            has_full_text_url=False,
        )
