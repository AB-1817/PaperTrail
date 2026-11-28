from __future__ import annotations

import json
from datetime import UTC, date, datetime
from typing import Any

import structlog

from app.core.config import get_settings
from app.ingestion.normalizer import (
    normalize_doi,
    normalize_orcid,
    reconstruct_inverted_abstract,
    strip_markup,
)
from app.providers.base import (
    NormalizedAuthor,
    NormalizedPaper,
    ProviderError,
    RawReference,
    family_name_from,
)
from app.providers.http import ProviderHTTP

logger = structlog.get_logger(__name__)

BASE_URL = "https://api.openalex.org/works"
ID_PREFIX = "https://openalex.org/"
MAX_PER_PAGE = 100
MAX_IDS_PER_REQUEST = 100
WORK_FIELDS = (
    "id,doi,title,abstract_inverted_index,publication_year,publication_date,authorships,"
    "topics,open_access,best_oa_location,primary_location,biblio,referenced_works"
)
# Already stored in normalized form; they dominate the size of a work record.
_BULKY_FIELDS = ("abstract_inverted_index", "referenced_works", "related_works")


def short_id(work_id: str) -> str:
    return work_id.rsplit("/", 1)[-1]


class OpenAlexAdapter:
    name = "openalex"

    def __init__(self, http: ProviderHTTP | None = None) -> None:
        self.http = http or ProviderHTTP(name=self.name)

    async def _get(self, url: str, params: dict[str, str], ttl_seconds: int) -> dict[str, Any]:
        key = get_settings().openalex_api_key
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        body = await self.http.get_text(url, params, headers=headers, ttl_seconds=ttl_seconds)
        try:
            data = json.loads(body)
        except json.JSONDecodeError as exc:
            raise ProviderError(self.name, "response was not JSON") from exc
        if not isinstance(data, dict):
            raise ProviderError(self.name, "unexpected response shape")
        return data

    def _parse_results(self, data: dict[str, Any]) -> list[NormalizedPaper]:
        papers: list[NormalizedPaper] = []
        for item in data.get("results", []):
            try:
                papers.append(self._parse_work(item))
            except Exception as exc:
                logger.warning("openalex_work_parse_error", work_id=item.get("id"), error=str(exc))
        return papers

    async def search(
        self,
        query: str,
        limit: int = 20,
        *,
        page: int = 1,
        published_since: date | None = None,
        ttl_seconds: int = 3600,
    ) -> list[NormalizedPaper]:
        """One page of search results. With `published_since`, newest publications first."""
        filters = ["has_abstract:true"]
        params = {
            "search": query,
            "per_page": str(max(1, min(limit, MAX_PER_PAGE))),
            "page": str(page),
            "select": WORK_FIELDS,
        }
        if published_since is not None:
            # from_publication_date is free; update-date filters need a paid plan.
            # The upper bound matters: some records carry publication dates in the future.
            filters.append(f"from_publication_date:{published_since.isoformat()}")
            filters.append(f"to_publication_date:{datetime.now(UTC).date().isoformat()}")
            params["sort"] = "publication_date:desc"
        params["filter"] = ",".join(filters)
        return self._parse_results(await self._get(BASE_URL, params, ttl_seconds))

    async def get_by_doi(self, doi: str) -> NormalizedPaper | None:
        """Fetch one exact work by DOI instead of using text-search results."""
        normalized = normalize_doi(doi)
        if not normalized:
            return None
        try:
            item = await self._get(f"{BASE_URL}/https://doi.org/{normalized}", {}, 86400)
        except ProviderError as exc:
            if exc.status_code == 404:
                return None
            raise
        paper = self._parse_work(item)
        if paper.doi and normalize_doi(paper.doi) == normalized:
            return paper
        return None

    async def _list_by_ids(self, ids: list[str], select: str) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for start in range(0, len(ids), MAX_IDS_PER_REQUEST):
            batch = ids[start : start + MAX_IDS_PER_REQUEST]
            params = {
                "filter": "openalex:" + "|".join(short_id(i) for i in batch),
                "per_page": str(len(batch)),
                "select": select,
            }
            data = await self._get(BASE_URL, params, 86400)
            items.extend(data.get("results", []))
        return items

    async def works_by_ids(self, ids: list[str]) -> list[NormalizedPaper]:
        return self._parse_results({"results": await self._list_by_ids(ids, WORK_FIELDS)})

    async def dois_for_ids(self, ids: list[str]) -> dict[str, str | None]:
        """Map each full work id that OpenAlex still knows to its DOI (or None)."""
        items = await self._list_by_ids(ids, "id,doi")
        return {str(item["id"]): normalize_doi(item.get("doi")) for item in items}

    async def fetch_references(self, provider_id: str) -> list[RawReference]:
        item = await self._get(
            f"{BASE_URL}/{short_id(provider_id)}", {"select": "id,referenced_works"}, 86400
        )
        return [RawReference(provider_id=r, doi=None) for r in item.get("referenced_works", [])]

    async def fetch_citations(self, provider_id: str, limit: int = 100) -> list[RawReference]:
        params = {
            "filter": f"cites:{short_id(provider_id)}",
            "per_page": str(max(1, min(limit, MAX_PER_PAGE))),
            "select": "id,doi",
        }
        data = await self._get(BASE_URL, params, 86400)
        return [
            RawReference(provider_id=str(item["id"]), doi=normalize_doi(item.get("doi")))
            for item in data.get("results", [])
        ]

    def _parse_work(self, item: dict[str, Any]) -> NormalizedPaper:
        title = strip_markup(item.get("title"))
        if not title:
            raise ValueError("OpenAlex work has no title")
        doi = normalize_doi(item.get("doi"))
        abstract = reconstruct_inverted_abstract(item.get("abstract_inverted_index"))

        authors: list[NormalizedAuthor] = []
        for authorship in item.get("authorships") or []:
            author = authorship.get("author") or {}
            name = author.get("display_name")
            if not name:
                continue
            institutions = authorship.get("institutions") or []
            authors.append(
                NormalizedAuthor(
                    name=name,
                    family_name=family_name_from(name),
                    orcid=normalize_orcid(author.get("orcid")),
                    institution=institutions[0].get("display_name") if institutions else None,
                    position=len(authors) + 1,
                )
            )

        # Any of these objects can be present but null.
        open_access = item.get("open_access") or {}
        best_location = item.get("best_oa_location") or {}
        source = (item.get("primary_location") or {}).get("source") or {}
        biblio = item.get("biblio") or {}
        first, last = biblio.get("first_page"), biblio.get("last_page")
        pages = f"{first}-{last}" if first and last and first != last else first

        oa_url = open_access.get("oa_url")
        reference_ids = [str(r) for r in item.get("referenced_works") or [] if r]
        raw = item
        if not get_settings().store_full_raw_metadata:
            raw = {k: v for k, v in item.items() if k not in _BULKY_FIELDS}

        return NormalizedPaper(
            doi=doi,
            title=title,
            abstract=abstract,
            year=item.get("publication_year"),
            venue=source.get("display_name"),
            volume=biblio.get("volume"),
            issue=biblio.get("issue"),
            pages=pages,
            open_access=bool(open_access.get("is_oa", False)),
            oa_url=oa_url,
            access_license=best_location.get("license"),
            authors=authors,
            topics=[t["display_name"] for t in item.get("topics") or [] if t.get("display_name")],
            reference_dois=[],
            source_provider=self.name,
            provider_id=str(item.get("id", "")),
            raw_metadata=raw,
            fetched_at=datetime.now(UTC),
            has_abstract=abstract is not None,
            has_references=bool(reference_ids),
            has_full_text_url=oa_url is not None,
            reference_ids=reference_ids,
        )
