"""A provider record without a title is skipped, never stored under a made-up one."""

from __future__ import annotations

import pytest
from defusedxml.ElementTree import fromstring

from app.providers.arxiv import ArXivAdapter
from app.providers.crossref import CrossrefAdapter
from app.providers.openalex import OpenAlexAdapter


@pytest.mark.parametrize("title", [None, "", "<i></i>"])
def test_openalex_rejects_untitled_work(title: str | None) -> None:
    with pytest.raises(ValueError, match="no title"):
        OpenAlexAdapter()._parse_work({"id": "https://openalex.org/W1", "title": title})


def test_arxiv_skips_untitled_entry() -> None:
    entry = fromstring(
        '<entry xmlns="http://www.w3.org/2005/Atom">'
        "<id>http://arxiv.org/abs/2301.00001v1</id><title> </title></entry>"
    )
    assert ArXivAdapter()._parse_entry(entry) is None


def test_crossref_skips_untitled_item() -> None:
    assert CrossrefAdapter()._parse_item({"title": ["<b></b>"], "DOI": "10.1/x"}) is None
