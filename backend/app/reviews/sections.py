"""Stored sections with their claims and evidence."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.documents.access import VISIBLE_DOCUMENT_SQL
from app.reviews.synthesis_generator import SECTION_TYPES


async def load_sections(
    db: AsyncSession, review_id: uuid.UUID, user_id: uuid.UUID
) -> list[dict[str, Any]]:
    section_rows = await db.execute(
        text("SELECT * FROM synthesis_sections WHERE review_id = :review"),
        {"review": str(review_id)},
    )
    sections = {str(r["id"]): {**r, "claims": []} for r in section_rows.mappings()}
    if not sections:
        return []
    rows = await db.execute(
        text(
            f"""
            SELECT e.section_id, e.claim_index, e.claim_text, e.claim_grounded,
                   e.chunk_id, e.paper_id, e.passage AS quote, e.page_number,
                   e.section_ref, e.evidence_source, e.structural_valid,
                   e.semantic_valid, e.semantic_score, e.validation_note,
                   p.title AS paper_title, p.year AS paper_year,
                   CASE
                       WHEN e.evidence_source = 'abstract' THEN p.abstract
                       ELSE visible.text
                   END AS evidence_text
            FROM evidence_citations e
            LEFT JOIN papers p ON p.id = e.paper_id
            LEFT JOIN LATERAL (
                SELECT c.text FROM document_chunks c
                JOIN documents d ON d.id = c.document_id
                WHERE c.id = e.chunk_id AND {VISIBLE_DOCUMENT_SQL}
            ) AS visible ON true
            WHERE e.section_id = ANY(CAST(:ids AS uuid[]))
            ORDER BY e.section_id, e.claim_index, e.paper_id, e.chunk_id
            """  # noqa: S608
        ),
        {"ids": list(sections), "user_id": str(user_id)},
    )
    for row in rows.mappings():
        claims = sections[str(row["section_id"])]["claims"]
        if not claims or claims[-1]["index"] != row["claim_index"]:
            claims.append(
                {
                    "index": row["claim_index"],
                    "text": row["claim_text"],
                    "grounded": bool(row["claim_grounded"]),
                    "citations": [],
                }
            )
        # An uncited claim has a row without a source.
        if row["paper_id"] is not None or row["quote"] is not None:
            claims[-1]["citations"].append(
                {
                    key: row[key]
                    for key in (
                        "chunk_id",
                        "paper_id",
                        "paper_title",
                        "paper_year",
                        "quote",
                        "page_number",
                        "section_ref",
                        "evidence_source",
                        "evidence_text",
                        "structural_valid",
                        "semantic_valid",
                        "semantic_score",
                        "validation_note",
                    )
                }
            )
    return sorted(sections.values(), key=lambda s: SECTION_TYPES.index(s["section_type"]))
