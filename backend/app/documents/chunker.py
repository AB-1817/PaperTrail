"""Section-aware chunking (PAPERTRAIL.md 8.1).

Token counts are estimated as words / 0.75. A chunk never crosses a section, ends at a
sentence end when one is available, and starts with the tail of the previous chunk.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.documents.parser_interface import ParsedDocument

WORDS_PER_TOKEN = 0.75
_WORD = re.compile(r"\S+")


@dataclass(frozen=True)
class Chunk:
    chunk_index: int
    text: str
    page_number: int
    char_offset: int  # position of the chunk's first character in the document text
    section: str | None
    token_count: int


def estimate_tokens(words: int) -> int:
    return round(words / WORDS_PER_TOKEN)


def chunk_document(
    doc: ParsedDocument,
    target_tokens: int = 512,
    overlap_tokens: int = 64,
    min_tokens: int = 50,
) -> list[Chunk]:
    max_words = int(target_tokens * WORDS_PER_TOKEN)
    overlap = int(overlap_tokens * WORDS_PER_TOKEN)
    chunks: list[Chunk] = []

    for section in doc.sections:
        words = list(_WORD.finditer(section.text))
        start = 0
        while start < len(words):
            end = min(start + max_words, len(words))
            if end < len(words):
                # The last sentence end that still leaves a chunk longer than the overlap.
                for position in range(end, start + overlap + 1, -1):
                    if words[position - 1].group().endswith((".", "!", "?")):
                        end = position
                        break
            tokens = estimate_tokens(end - start)
            if tokens >= min_tokens:
                first = words[start].start()
                chunks.append(
                    Chunk(
                        chunk_index=len(chunks),
                        text=section.text[first : words[end - 1].end()],
                        page_number=section.page_at(first),
                        char_offset=section.char_offset_start + first,
                        section=section.heading,
                        token_count=tokens,
                    )
                )
            if end >= len(words):
                break
            start = max(end - overlap, start + 1)

    return chunks
