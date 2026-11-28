from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol


@dataclass
class ParsedSection:
    heading: str | None
    text: str
    page_start: int
    page_end: int
    char_offset_start: int
    # (offset within `text`, page that starts there), ascending.
    page_breaks: list[tuple[int, int]] = field(default_factory=list)

    def page_at(self, offset: int) -> int:
        page = self.page_start
        for start, number in self.page_breaks:
            if start > offset:
                break
            page = number
        return page


@dataclass
class ParsedDocument:
    title: str | None
    sections: list[ParsedSection]
    page_count: int
    parser_name: str


class DocumentParser(Protocol):
    parser_name: str

    def parse(self, pdf_path: Path) -> ParsedDocument: ...
