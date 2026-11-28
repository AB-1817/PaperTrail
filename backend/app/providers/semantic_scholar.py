from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import structlog

from app.core.config import get_settings
from app.ingestion.normalizer import normalize_doi, strip_markup
from app.providers.base import (
    NormalizedAuthor,
    NormalizedPaper,
    ProviderError,
    RawReference,
    family_name_from,
)
from app.providers.http import ProviderHTTP

logger = structlog.get_logger(__name__)


BASE_URL = "https://api.semanticscholar.org/graph/v1/paper"
PAPER_FIELDS = "paperId,externalIds,title,abstract,authors,year,venue,openAccessPdf,fieldsOfStudy"


class SemanticScholarAdapter:
    name = "semantic_scholar"

    def __init__(self, http: ProviderHTTP | None = None) -> None:
        keyed = bool(get_settings().semantic_scholar_api_key)
        self.http = http or ProviderHTTP(
            name=self.name,
            quota_name="semantic_scholar_keyed" if keyed else "semantic_scholar",
        )

    async def _get(self, url: str, params: dict[str, str], ttl_seconds: int) -> dict[str, Any]:
        key = get_settings().semantic_scholar_api_key
        headers = {"x-api-key": key} if key else {}
        body = await self.http.get_text(url, params, headers=headers, ttl_seconds=ttl_seconds)
        try:
            data = json.loads(body)
        except json.JSONDecodeError as exc:
            raise ProviderError(self.name, "response was not JSON") from exc
        if not isinstance(data, dict):
            raise ProviderError(self.name, "unexpected response shape")
        return data

    async def search(self, query: str, limit: int = 20) -> list[NormalizedPaper]:
        params = {"query": query, "limit": str(min(limit, 100)), "fields": PAPER_FIELDS}
        data = await self._get(f"{BASE_URL}/search", params, 3600)

        papers: list[NormalizedPaper] = []
        for item in data.get("data") or []:
            try:
                paper = self._parse_item(item)
                if paper:
                    papers.append(paper)
            except Exception as exc:
                logger.warning("semantic_scholar_parse_error", error=str(exc))
        return papers

    async def get_by_id(self, paper_id: str) -> NormalizedPaper | None:
        try:
            item = await self._get(f"{BASE_URL}/{paper_id}", {"fields": PAPER_FIELDS}, 86400)
        except ProviderError as exc:
            if exc.status_code == 404:
                return None
            raise
        return self._parse_item(item)

    async def _linked(
        self, provider_id: str, relation: str, field: str, limit: int
    ) -> list[RawReference]:
        params = {"fields": "paperId,externalIds", "limit": str(min(limit, 1000))}
        data = await self._get(f"{BASE_URL}/{provider_id}/{relation}", params, 86400)
        links: list[RawReference] = []
        for row in data.get("data") or []:
            paper = row.get(field) or {}
            doi = normalize_doi((paper.get("externalIds") or {}).get("DOI"))
            paper_id = paper.get("paperId")
            if paper_id or doi:
                links.append(RawReference(provider_id=paper_id, doi=doi))
        return links

    async def fetch_references(self, provider_id: str) -> list[RawReference]:
        return await self._linked(provider_id, "references", "citedPaper", 1000)

    async def fetch_citations(self, provider_id: str, limit: int = 100) -> list[RawReference]:
        return await self._linked(provider_id, "citations", "citingPaper", limit)

    def _parse_item(self, item: dict[str, Any]) -> NormalizedPaper | None:
        title = strip_markup(item.get("title") or "")
        if not title:
            return None

        ext_ids = item.get("externalIds") or {}
        doi = normalize_doi(ext_ids.get("DOI"))

        authors: list[NormalizedAuthor] = []
        for pos, auth in enumerate(item.get("authors") or [], start=1):
            name = auth.get("name") or "Unknown"
            authors.append(
                NormalizedAuthor(
                    name=name,
                    family_name=family_name_from(name),
                    orcid=None,
                    institution=None,
                    position=pos,
                )
            )

        topics = item.get("fieldsOfStudy") or []
        abstract = strip_markup(item.get("abstract"))

        oa_pdf = item.get("openAccessPdf") or {}
        oa_url = oa_pdf.get("url")
        is_oa = oa_url is not None

        return NormalizedPaper(
            doi=doi,
            title=title,
            abstract=abstract,
            year=item.get("year"),
            venue=item.get("venue"),
            volume=None,
            issue=None,
            pages=None,
            open_access=is_oa,
            oa_url=oa_url,
            access_license=None,
            authors=authors,
            topics=topics,
            reference_dois=[],
            source_provider=self.name,
            provider_id=str(item.get("paperId", "")),
            raw_metadata=item,
            fetched_at=datetime.now(UTC),
            has_abstract=abstract is not None,
            has_references=False,
            has_full_text_url=oa_url is not None,
        )
