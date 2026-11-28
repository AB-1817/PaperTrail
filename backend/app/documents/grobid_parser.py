"""GROBID client. Page numbers come from the sentence coordinates GROBID reports."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from xml.etree.ElementTree import Element

import httpx
from defusedxml.ElementTree import fromstring as safe_fromstring

from app.core.config import get_settings
from app.documents.parser_interface import ParsedDocument, ParsedSection

_NS = {"tei": "http://www.tei-c.org/ns/1.0"}
_TEI = "{http://www.tei-c.org/ns/1.0}"


class GrobidError(RuntimeError):
    """GROBID is unavailable or returned nothing usable."""


def _text(element: Element) -> str:
    """All text inside the element, including text around inline references."""
    return " ".join("".join(element.itertext()).split())


def _page(element: Element) -> int | None:
    """The page of the first box in `coords="page,x,y,width,height;..."`."""
    first = element.get("coords", "").split(",", 1)[0]
    return int(first) if first.isdigit() and int(first) >= 1 else None


def _section(
    heading: str | None, paragraphs: list[Element], offset: int, fallback_page: int
) -> ParsedSection | None:
    text = ""
    breaks: list[tuple[int, int]] = []
    page = fallback_page
    for paragraph in paragraphs:
        pieces = paragraph.findall(f"{_TEI}s") or [paragraph]
        start_of_paragraph = True
        for piece in pieces:
            content = _text(piece)
            if not content:
                continue
            if text:
                text += "\n\n" if start_of_paragraph else " "
            start_of_paragraph = False
            found = _page(piece) or _page(paragraph) or page
            if not breaks or found != breaks[-1][1]:
                breaks.append((len(text), found))
            page = found
            text += content
    if not text:
        return None
    pages = [number for _, number in breaks]
    return ParsedSection(
        heading=heading,
        text=text,
        page_start=pages[0],
        page_end=max(pages),
        char_offset_start=offset,
        page_breaks=breaks,
    )


def parse_tei(xml: str, page_count: int) -> ParsedDocument:
    root = safe_fromstring(xml)
    title_element = root.find(".//tei:titleStmt/tei:title", _NS)
    title = _text(title_element) if title_element is not None else ""

    blocks: list[tuple[str | None, list[Element]]] = []
    abstract = root.findall(".//tei:profileDesc/tei:abstract//tei:p", _NS)
    if abstract:
        blocks.append(("Abstract", abstract))
    for division in root.findall(".//tei:body/tei:div", _NS):
        head = division.find("tei:head", _NS)
        heading = (_text(head) or None) if head is not None else None
        blocks.append((heading, division.findall("tei:p", _NS)))

    sections: list[ParsedSection] = []
    offset, page = 0, 1
    for heading, paragraphs in blocks:
        section = _section(heading, paragraphs, offset, page)
        if section is None:
            continue
        sections.append(section)
        offset += len(section.text) + 2
        page = section.page_end
    return ParsedDocument(
        title=title or None,
        sections=sections,
        page_count=max([page_count, *(s.page_end for s in sections)]),
        parser_name="grobid",
    )


class GROBIDParser:
    parser_name = "grobid"

    def __init__(
        self, base_url: str | None = None, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self.base_url = (base_url or get_settings().grobid_url).rstrip("/")
        self.transport = transport

    async def parse(self, pdf_path: Path, page_count: int) -> ParsedDocument:
        data: dict[str, Any] = {"segmentSentences": "1", "teiCoordinates": ["s", "p", "head"]}
        try:
            async with httpx.AsyncClient(timeout=120.0, transport=self.transport) as client:
                response = await client.post(
                    f"{self.base_url}/api/processFulltextDocument",
                    data=data,
                    files={"input": (pdf_path.name, pdf_path.read_bytes(), "application/pdf")},
                )
            response.raise_for_status()
            document = parse_tei(response.text, page_count)
        except Exception as exc:
            raise GrobidError(f"{type(exc).__name__}: {exc}") from exc
        if not document.sections:
            raise GrobidError("no text sections in the response")
        return document
