"""Normalization from each provider's response format.

OpenAlex and arXiv fixtures are trimmed real responses recorded on 2026-11-28.
Semantic Scholar and Crossref samples are hand-written from their documented shapes.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from defusedxml.ElementTree import fromstring

from app.ingestion.normalizer import normalize_orcid
from app.providers.arxiv import ATOM_NS, ArXivAdapter, build_search_query, strip_version
from app.providers.crossref import CrossrefAdapter
from app.providers.openalex import OpenAlexAdapter
from app.providers.semantic_scholar import SemanticScholarAdapter

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"


def openalex_works() -> list[dict]:
    return json.loads((FIXTURES / "openalex_search.json").read_text(encoding="utf-8"))["results"]


def test_openalex_recorded_works_all_parse() -> None:
    papers = [OpenAlexAdapter()._parse_work(item) for item in openalex_works()]

    assert len(papers) == 3
    for paper in papers:
        assert paper.provider_id.startswith("https://openalex.org/W")
        assert paper.abstract and paper.authors and paper.topics
        assert paper.doi is None or not paper.doi.startswith("http")
        assert [a.position for a in paper.authors] == list(range(1, len(paper.authors) + 1))


def test_openalex_work_with_null_source_is_kept() -> None:
    without_source = [
        item for item in openalex_works() if not (item.get("primary_location") or {}).get("source")
    ]
    assert without_source, "fixture should include a work whose source is null"

    paper = OpenAlexAdapter()._parse_work(without_source[0])

    assert paper.venue is None


def test_openalex_references_are_work_ids_not_dois() -> None:
    paper = OpenAlexAdapter()._parse_work(openalex_works()[0])

    assert paper.reference_ids
    assert all(ref.startswith("https://openalex.org/W") for ref in paper.reference_ids)
    assert paper.reference_dois == []


def test_openalex_raw_metadata_drops_bulky_fields() -> None:
    paper = OpenAlexAdapter()._parse_work(openalex_works()[0])

    assert "abstract_inverted_index" not in paper.raw_metadata
    assert "referenced_works" not in paper.raw_metadata


def test_openalex_every_nullable_object_may_be_null() -> None:
    paper = OpenAlexAdapter()._parse_work(
        {
            "id": "https://openalex.org/W1",
            "title": "Sparse record",
            "primary_location": None,
            "open_access": None,
            "best_oa_location": None,
            "biblio": None,
            "authorships": None,
            "topics": None,
            "referenced_works": None,
        }
    )

    assert paper.abstract is None and paper.venue is None and paper.authors == []


def test_arxiv_recorded_feed_parses() -> None:
    root = fromstring((FIXTURES / "arxiv_search.xml").read_bytes())
    adapter = ArXivAdapter()

    papers = [adapter._parse_entry(entry) for entry in root.findall("atom:entry", ATOM_NS)]

    assert len(papers) == 3
    for paper in papers:
        assert paper is not None
        assert "v" not in paper.provider_id and paper.year and paper.authors
        assert paper.oa_url == f"https://arxiv.org/pdf/{paper.provider_id}"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2301.00001v12", "2301.00001"),
        ("2301.00001", "2301.00001"),
        ("solv-int/9901001v2", "solv-int/9901001"),
    ],
)
def test_arxiv_version_is_stripped_without_cutting_ids(raw: str, expected: str) -> None:
    assert strip_version(raw) == expected


def test_arxiv_query_requires_all_words_or_a_phrase() -> None:
    assert build_search_query("graph neural-nets", phrase=False) == (
        "all:graph AND all:neural AND all:nets"
    )
    assert build_search_query("graph nets", phrase=True) == 'all:"graph nets"'
    with pytest.raises(ValueError):
        build_search_query("!!!", phrase=False)


def test_semantic_scholar_item() -> None:
    paper = SemanticScholarAdapter()._parse_item(
        {
            "paperId": "abc",
            "title": "A Paper",
            "externalIds": {"DOI": "10.1000/XYZ"},
            "authors": [{"name": "Ada Lovelace"}],
            "year": 2020,
            "openAccessPdf": None,
        }
    )

    assert paper is not None
    assert paper.doi == "10.1000/xyz"
    assert paper.authors[0].family_name == "Lovelace"
    assert paper.open_access is False


def test_crossref_item_keeps_reference_dois_and_bare_orcid() -> None:
    paper = CrossrefAdapter()._parse_item(
        {
            "title": ["A Paper"],
            "DOI": "10.1000/Main",
            "author": [
                {
                    "given": "Ada",
                    "family": "Lovelace",
                    "ORCID": "http://orcid.org/0000-0002-1825-0097",
                }
            ],
            "reference": [{"DOI": "10.1000/Cited"}, {"unstructured": "no DOI"}],
        }
    )

    assert paper is not None
    assert paper.reference_dois == ["10.1000/cited"]
    assert paper.has_references is True
    assert paper.authors[0].orcid == "0000-0002-1825-0097"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("https://orcid.org/0000-0002-1694-233x", "0000-0002-1694-233X"),
        ("0000-0002-1825-0097", "0000-0002-1825-0097"),
        ("not an orcid", None),
        (None, None),
    ],
)
def test_normalize_orcid(raw: str | None, expected: str | None) -> None:
    assert normalize_orcid(raw) == expected
