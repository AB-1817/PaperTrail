"""The comparison matrix (PAPERTRAIL.md 9.3).

A cell holds words copied from the paper, with where they came from, or says that the
source does not contain it. Nothing is inferred or summarized.
"""

from __future__ import annotations

import re
import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.documents.access import VISIBLE_DOCUMENT_SQL
from app.reviews.projects import get_review_papers

NOT_AVAILABLE = "Not available in source"
EXCERPT_CHARS = 320

# Section headings that hold each field.
FIELDS: dict[str, re.Pattern[str]] = {
    name: re.compile(pattern, re.IGNORECASE)
    for name, pattern in {
        "research_problem": r"\bintroduction\b|problem (statement|definition|formulation)",
        "methodology": r"\bmethod|\bapproach\b|architecture|framework|proposed model",
        "dataset": r"\bdata ?sets?\b|\btraining data\b|\bcorpus\b|\bbenchmarks?\b",
        "key_findings": r"\bresults?\b|\bfindings?\b|\bconclusions?\b",
        "limitations": r"\blimitations?\b|threats to validity",
    }.items()
}


def excerpt(value: str) -> str:
    """Whole sentences from the start of the text, up to the excerpt length."""
    flat = " ".join(value.split())
    if len(flat) <= EXCERPT_CHARS:
        return flat
    head = flat[:EXCERPT_CHARS]
    end = max(head.rfind(". "), head.rfind("? "), head.rfind("! "))
    if end >= EXCERPT_CHARS // 3:
        return head[: end + 1]
    return head.rsplit(" ", 1)[0] + " …"


def _missing() -> dict[str, Any]:
    return {"value": NOT_AVAILABLE, "source": None}


def paper_cells(chunks: list[dict[str, Any]], abstract: str | None) -> dict[str, dict[str, Any]]:
    cells = {name: _missing() for name in FIELDS}
    for name, pattern in FIELDS.items():
        for chunk in chunks:
            if chunk["section"] and pattern.search(chunk["section"]):
                cells[name] = {
                    "value": excerpt(chunk["text"]),
                    "source": {
                        "kind": "full_text",
                        "chunk_id": str(chunk["id"]),
                        "section": chunk["section"],
                        "page_number": chunk["page_number"],
                    },
                }
                break
    # An abstract opens with what the paper addresses; it says nothing reliable about
    # the other fields.
    if cells["research_problem"]["source"] is None and abstract:
        cells["research_problem"] = {
            "value": excerpt(abstract),
            "source": {
                "kind": "abstract",
                "chunk_id": None,
                "section": "Abstract",
                "page_number": None,
            },
        }
    return cells


async def build_comparison_matrix(
    db: AsyncSession, review_id: uuid.UUID, user_id: uuid.UUID
) -> list[dict[str, Any]]:
    papers = await get_review_papers(db, review_id)
    if not papers:
        return []
    rows = await db.execute(
        text(
            f"""
            SELECT c.id, c.paper_id, c.section, c.page_number, c.text
            FROM document_chunks c
            JOIN documents d ON d.id = c.document_id
            WHERE c.paper_id = ANY(CAST(:ids AS uuid[])) AND {VISIBLE_DOCUMENT_SQL}
            ORDER BY c.paper_id, d.created_at, c.document_id, c.chunk_index
            """  # noqa: S608
        ),
        {"ids": [str(p["id"]) for p in papers], "user_id": str(user_id)},
    )
    chunks: dict[str, list[dict[str, Any]]] = {}
    for row in rows.mappings():
        chunks.setdefault(str(row["paper_id"]), []).append(dict(row))
    return [
        {
            "paper_id": str(p["id"]),
            "title": p["title"],
            "year": p["year"],
            "has_full_text": str(p["id"]) in chunks,
            **paper_cells(chunks.get(str(p["id"]), []), p.get("abstract")),
        }
        for p in papers
    ]
