"""Fallback parser: plain text per page, with no headings."""

from __future__ import annotations

from pathlib import Path

import pypdf

from app.documents.parser_interface import ParsedDocument, ParsedSection


def count_pages(pdf_path: Path) -> int:
    return len(pypdf.PdfReader(str(pdf_path)).pages)


class PyPDFParser:
    parser_name = "pypdf"

    def parse(self, pdf_path: Path) -> ParsedDocument:
        reader = pypdf.PdfReader(str(pdf_path))
        sections: list[ParsedSection] = []
        offset = 0

        for number, page in enumerate(reader.pages, start=1):
            text = (page.extract_text() or "").replace("\x00", "").strip()
            if not text:
                continue
            sections.append(
                ParsedSection(
                    heading=None,
                    text=text,
                    page_start=number,
                    page_end=number,
                    char_offset_start=offset,
                )
            )
            offset += len(text) + 2

        return ParsedDocument(
            title=None,
            sections=sections,
            page_count=len(reader.pages),
            parser_name=self.parser_name,
        )
