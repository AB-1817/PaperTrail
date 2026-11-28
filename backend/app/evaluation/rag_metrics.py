"""Answer quality: what the validators found, and separately what people judged."""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


def _rate(part: int, whole: int) -> float | None:
    """None, not zero, when there is nothing to measure."""
    return round(part / whole, 4) if whole else None


async def automated_summary(db: AsyncSession) -> dict[str, Any]:
    """Rates over the stored answers, as measured by the two validators."""
    row = (
        await db.execute(
            text(
                """
                WITH rows AS (
                    SELECT * FROM evidence_citations WHERE trace_id IS NOT NULL
                ), claims AS (
                    SELECT trace_id, claim_index, bool_or(claim_grounded) AS grounded
                    FROM rows GROUP BY trace_id, claim_index
                )
                SELECT
                    (SELECT count(*) FROM rag_traces) AS answers,
                    (SELECT count(*) FROM claims) AS claims,
                    (SELECT count(*) FROM claims WHERE grounded IS NOT TRUE) AS unsupported,
                    count(*) FILTER (WHERE evidence_source IS NOT NULL OR passage IS NOT NULL)
                        AS citations,
                    count(*) FILTER (WHERE structural_valid) AS structural_valid,
                    count(*) FILTER (WHERE semantic_valid IS NOT NULL) AS semantic_checked,
                    count(*) FILTER (WHERE semantic_valid) AS semantic_valid
                FROM rows
                """
            )
        )
    ).one()
    return {
        "source": "automated validators (not ground truth)",
        "answers": row.answers,
        "claims": row.claims,
        "citations": row.citations,
        "structural_validity_rate": _rate(row.structural_valid, row.citations),
        "semantic_validity_rate": _rate(row.semantic_valid, row.semantic_checked),
        "unsupported_claim_rate": _rate(row.unsupported, row.claims),
    }


async def human_summary(db: AsyncSession) -> dict[str, Any]:
    """Rates from human judgments, and how often the validators agreed with them."""
    row = (
        await db.execute(
            text(
                """
                WITH claims AS (
                    SELECT trace_id, claim_index, bool_or(claim_grounded) AS grounded
                    FROM evidence_citations WHERE trace_id IS NOT NULL
                    GROUP BY trace_id, claim_index
                )
                SELECT count(*) AS judgments,
                       count(DISTINCT j.annotator) AS annotators,
                       count(*) FILTER (WHERE j.supported) AS supported,
                       count(c.trace_id) AS compared,
                       count(*) FILTER (WHERE c.grounded = j.supported) AS agreeing
                FROM rag_human_judgments j
                LEFT JOIN claims c
                    ON c.trace_id = j.trace_id AND c.claim_index = j.claim_index
                """
            )
        )
    ).one()
    return {
        "source": "human judgments",
        "judgments": row.judgments,
        "annotators": row.annotators,
        "supported_rate": _rate(row.supported, row.judgments),
        "validator_agreement_rate": _rate(row.agreeing, row.compared),
    }


async def add_human_judgment(
    db: AsyncSession, trace_id: str, claim_index: int, supported: bool, annotator: str
) -> bool:
    """False when the answer has no such claim."""
    found = await db.execute(
        text(
            "SELECT 1 FROM evidence_citations "
            "WHERE trace_id = :trace AND claim_index = :claim LIMIT 1"
        ),
        {"trace": trace_id, "claim": claim_index},
    )
    if found.first() is None:
        return False
    await db.execute(
        text(
            """
            INSERT INTO rag_human_judgments (trace_id, claim_index, supported, annotator)
            VALUES (:trace, :claim, :supported, :annotator)
            ON CONFLICT (trace_id, claim_index, annotator)
            DO UPDATE SET supported = EXCLUDED.supported, judged_at = now()
            """
        ),
        {
            "trace": trace_id,
            "claim": claim_index,
            "supported": supported,
            "annotator": annotator,
        },
    )
    await db.commit()
    return True
