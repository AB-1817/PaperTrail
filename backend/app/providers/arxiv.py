from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from datetime import UTC, datetime

import structlog
from defusedxml.ElementTree import fromstring as safe_fromstring

from app.ingestion.normalizer import normalize_doi, strip_markup
from app.providers.base import (
    NormalizedAuthor,
    NormalizedPaper,
    ProviderError,
    family_name_from,
)
from app.providers.http import ProviderHTTP

logger = structlog.get_logger(__name__)

API_URL = "https://export.arxiv.org/api/query"
ATOM_NS = {"atom": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}
MAX_RESULTS = 100
# arXiv asks clients not to repeat the same query more than once a day.
CACHE_TTL_SECONDS = 86400
_VERSION = re.compile(r"v\d+$")


def strip_version(arxiv_id: str) -> str:
    return _VERSION.sub("", arxiv_id)


def build_search_query(query: str, *, phrase: bool) -> str:
    words = re.sub(r"[^\w\s]", " ", query).split()
    if not words:
        raise ValueError("arXiv query has no searchable words")
    if phrase:
        return f'all:"{" ".join(words)}"'
    return " AND ".join(f"all:{word}" for word in words)


class ArXivAdapter:
    name = "arxiv"

    def __init__(self, http: ProviderHTTP | None = None) -> None:
        self.http = http or ProviderHTTP(name=self.name)

    async def _feed(self, params: dict[str, str], ttl_seconds: int) -> ET.Element:
        body = await self.http.get_text(API_URL, params, ttl_seconds=ttl_seconds)
        try:
            root: ET.Element = safe_fromstring(body)
        except ET.ParseError as exc:
            raise ProviderError(self.name, "response was not valid XML") from exc
        return root

    async def search(
        self,
        query: str,
        limit: int = 20,
        *,
        start: int = 0,
        newest_first: bool = False,
        phrase: bool = False,
        ttl_seconds: int = CACHE_TTL_SECONDS,
    ) -> list[NormalizedPaper]:
        params = {
            "search_query": build_search_query(query, phrase=phrase),
            "start": str(start),
            "max_results": str(max(1, min(limit, MAX_RESULTS))),
            "sortBy": "submittedDate" if newest_first else "relevance",
            "sortOrder": "descending",
        }
        root = await self._feed(params, ttl_seconds)
        papers: list[NormalizedPaper] = []
        for entry in root.findall("atom:entry", ATOM_NS):
            try:
                paper = self._parse_entry(entry)
                if paper:
                    papers.append(paper)
            except Exception as exc:
                logger.warning("arxiv_entry_parse_error", error=str(exc))
        return papers

    async def get_by_id(self, arxiv_id: str) -> NormalizedPaper | None:
        clean_id = arxiv_id.strip().lower().removeprefix("arxiv:")
        params = {"id_list": strip_version(clean_id), "max_results": "1"}
        root = await self._feed(params, CACHE_TTL_SECONDS)
        entry = root.find("atom:entry", ATOM_NS)
        return None if entry is None else self._parse_entry(entry)

    def _parse_entry(self, entry: ET.Element) -> NormalizedPaper | None:
        raw_id = entry.findtext("atom:id", default="", namespaces=ATOM_NS).strip()
        # Error entries carry an /api/errors id instead of /abs/.
        if "/abs/" not in raw_id:
            return None

        # "http://arxiv.org/abs/2301.00001v1" -> "2301.00001"
        arxiv_id = strip_version(raw_id.split("/abs/")[-1])

        title = strip_markup(entry.findtext("atom:title", default="", namespaces=ATOM_NS))
        if not title:
            return None

        abstract = strip_markup(entry.findtext("atom:summary", default="", namespaces=ATOM_NS))

        published_str = entry.findtext("atom:published", default="", namespaces=ATOM_NS)
        year: int | None = None
        if published_str and len(published_str) >= 4:
            try:
                year = int(published_str[:4])
            except ValueError:
                pass

        doi = normalize_doi(entry.findtext("arxiv:doi", default="", namespaces=ATOM_NS))

        authors: list[NormalizedAuthor] = []
        for author_elem in entry.findall("atom:author", ATOM_NS):
            name = author_elem.findtext("atom:name", default="", namespaces=ATOM_NS).strip()
            if name:
                authors.append(
                    NormalizedAuthor(
                        name=name,
                        family_name=family_name_from(name),
                        orcid=None,
                        institution=None,
                        position=len(authors) + 1,
                    )
                )

        topics: list[str] = []
        for cat in entry.findall("atom:category", ATOM_NS):
            term = cat.attrib.get("term")
            if term:
                topics.append(term)

        return NormalizedPaper(
            doi=doi,
            title=title,
            abstract=abstract,
            year=year,
            venue="arXiv",
            volume=None,
            issue=None,
            pages=None,
            open_access=True,
            oa_url=f"https://arxiv.org/pdf/{arxiv_id}",
            access_license="arxiv-non-exclusive",
            authors=authors,
            topics=topics,
            reference_dois=[],
            source_provider=self.name,
            provider_id=arxiv_id,
            raw_metadata={"raw_id": raw_id, "arxiv_id": arxiv_id, "published": published_str},
            fetched_at=datetime.now(UTC),
            has_abstract=abstract is not None,
            has_references=False,
            has_full_text_url=True,
        )
