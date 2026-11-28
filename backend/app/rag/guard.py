"""Prompt-injection defences (PAPERTRAIL.md 8.5) and the context block."""

from __future__ import annotations

import re

from app.rag.evidence import Evidence

_PATTERNS = re.compile(
    r"ignore\s+(?:all\s+|any\s+)?(?:the\s+)?(?:previous|prior|above|earlier)\s+"
    r"(?:instructions|prompts|rules)"
    r"|ignore\s+all\s+instructions"
    r"|disregard\s+(?:all\s+|the\s+)?(?:previous|prior|above)\b"
    r"|forget\s+(?:everything|all\s+previous)"
    r"|you\s+are\s+now\b"
    r"|new\s+instructions\s*:"
    r"|(?:^|\n)\s*(?:system|assistant)\s*:"
    r"|system\s+prompt"
    r"|<\|im_(?:start|end)\|>"
    r"|\[/?INST\]",
    re.IGNORECASE,
)
# Output that tries to act on a reader or a downstream system rather than answer.
_UNSAFE_OUTPUT = re.compile(
    r"<script\b|<iframe\b|javascript:|<\|im_(?:start|end)\|>|\[/?INST\]", re.IGNORECASE
)
_CHARS_PER_TOKEN = 4


def is_suspicious(text: str) -> bool:
    return bool(_PATTERNS.search(text))


def is_unsafe_output(text: str) -> bool:
    return bool(_UNSAFE_OUTPUT.search(text) or _PATTERNS.search(text))


def _neutralize(text: str) -> str:
    """Retrieved text must not be able to open or close a citation block."""
    return re.sub(r"\[(\s*/?\s*CITATION)", r"(\1", text, flags=re.IGNORECASE)


def build_context(
    evidence: list[Evidence], token_budget: int, tokens_per_passage: int | None = None
) -> tuple[str, list[Evidence], list[Evidence]]:
    """The context block, the passages in it, and the passages excluded as suspicious.

    `tokens_per_passage` shortens long passages so that more of them fit.
    """
    blocks: list[str] = []
    used: list[Evidence] = []
    excluded: list[Evidence] = []
    tokens = 0
    for item in evidence:
        if is_suspicious(item.text) or is_suspicious(item.paper_title):
            excluded.append(item)
            continue
        where = (
            f"page {item.page_number}"
            if item.page_number
            else ("abstract only" if item.source == "abstract" else "page unknown")
        )
        title = _neutralize(item.paper_title).replace('"', "'")
        body = item.text
        if tokens_per_passage and len(body) > tokens_per_passage * _CHARS_PER_TOKEN:
            body = body[: tokens_per_passage * _CHARS_PER_TOKEN].rsplit(" ", 1)[0]
        block = (
            f'[CITATION:{item.id}] paper "{title}", {where}\n' f"{_neutralize(body)}\n[/CITATION]"
        )
        cost = len(block) // _CHARS_PER_TOKEN
        if used and tokens + cost > token_budget:
            break
        blocks.append(block)
        used.append(item)
        tokens += cost
    return "\n\n".join(blocks), used, excluded
