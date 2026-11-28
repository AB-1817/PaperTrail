"""Check every claim of a generated text and record the evidence.

Used for answers and for literature review sections.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.embeddings.models import ModelProvider, ModelUnavailableError, NLIModel
from app.rag.claims import split_claims
from app.rag.evidence import Evidence
from app.rag.validators import check_meaning, check_structure, load_source_records

logger = structlog.get_logger(__name__)


@dataclass
class VerifiedCitation:
    evidence_id: str
    quote: str | None
    evidence: Evidence | None
    structural: dict[str, bool]
    semantic: dict[str, object] | None  # None when layer 2 did not run
    note: str

    @property
    def passed(self) -> bool:
        return bool(
            self.structural["structural_valid"]
            and self.semantic
            and self.semantic["semantic_valid"]
        )

    @property
    def contradicts(self) -> bool:
        return bool(self.semantic and self.semantic["contradicts"])

    def as_dict(self) -> dict[str, Any]:
        e = self.evidence
        return {
            "evidence_id": self.evidence_id,
            "quote": self.quote,
            "paper_id": e.paper_id if e else None,
            "paper_title": e.paper_title if e else None,
            "chunk_id": e.chunk_id if e else None,
            "source": e.source if e else None,
            "page_number": e.page_number if e else None,
            "section": e.section if e else None,
            "passage": e.text if e else None,
            "structural": self.structural,
            "semantic": self.semantic,
            "passed": self.passed,
            "note": self.note,
        }


@dataclass
class VerifiedClaim:
    text: str
    citations: list[VerifiedCitation] = field(default_factory=list)

    @property
    def grounded(self) -> bool:
        """At least one citation passes both layers and none contradicts the claim."""
        return any(c.passed for c in self.citations) and not any(
            c.contradicts for c in self.citations
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "grounded": self.grounded,
            "citations": [c.as_dict() for c in self.citations],
        }


@dataclass
class Verification:
    claims: list[VerifiedClaim]
    nli_model: str | None
    semantic_available: bool = True

    @property
    def grounded_fraction(self) -> float:
        if not self.claims:
            return 0.0
        return sum(c.grounded for c in self.claims) / len(self.claims)


async def verify_text(
    db: AsyncSession,
    provider: ModelProvider,
    generated: str,
    retrieved: list[Evidence],
    user_id: str,
) -> Verification:
    claims = split_claims(generated)
    by_id = {item.id: item for item in retrieved}
    records = await load_source_records(
        db, sorted({c.evidence_id for claim in claims for c in claim.citations}), user_id
    )

    nli: NLIModel | None = None
    available = True
    try:
        nli = await asyncio.to_thread(provider.nli)
    except ModelUnavailableError as exc:
        available = False
        logger.error("semantic_validation_unavailable", error=str(exc))

    result: list[VerifiedClaim] = []
    for claim in claims:
        checked = VerifiedClaim(claim.text)
        for citation in claim.citations:
            structure = check_structure(citation, by_id, records)
            semantic = None
            if not structure.structural_valid:
                note = "structural check failed"
            elif nli is None:
                note = "semantic check unavailable"
            else:
                passage = records[citation.evidence_id].text
                try:
                    outcome = await asyncio.to_thread(
                        check_meaning, nli, claim.text, passage, citation.quote
                    )
                    semantic, note = outcome.as_dict(), outcome.validation_method
                except Exception as exc:
                    available = False
                    note = "semantic check failed"
                    logger.error("semantic_validation_failed", error=str(exc))
            checked.citations.append(
                VerifiedCitation(
                    citation.evidence_id,
                    citation.quote,
                    by_id.get(citation.evidence_id),
                    structure.as_dict(),
                    semantic,
                    note,
                )
            )
        result.append(checked)
    return Verification(result, nli.model_id if nli else None, available)


async def store_evidence(
    db: AsyncSession,
    verification: Verification,
    *,
    section_id: str | None = None,
    trace_id: str | None = None,
) -> None:
    """One row per claim and citation; an uncited claim gets a row without a source."""
    rows: list[dict[str, Any]] = []
    for index, claim in enumerate(verification.claims):
        sources: list[VerifiedCitation | None] = [*claim.citations] or [None]
        for citation in sources:
            e = citation.evidence if citation else None
            semantic = citation.semantic if citation else None
            rows.append(
                {
                    "section_id": section_id,
                    "trace_id": trace_id,
                    "claim_index": index,
                    "claim_text": claim.text,
                    "chunk_id": e.chunk_id if e else None,
                    "paper_id": e.paper_id if e else None,
                    "passage": (citation.quote or "") if citation else None,
                    "page_number": e.page_number if e else None,
                    "section_ref": e.section if e else None,
                    "source": e.source if e else None,
                    "structural": citation.structural["structural_valid"] if citation else False,
                    "semantic": semantic["semantic_valid"] if semantic else None,
                    "score": semantic["entailment_score"] if semantic else None,
                    "note": citation.note if citation else "uncited claim",
                    "grounded": claim.grounded,
                }
            )
    if not rows:
        return
    await db.execute(
        text(
            """
            INSERT INTO evidence_citations (
                id, section_id, trace_id, claim_index, claim_text, chunk_id, paper_id,
                passage, page_number, section_ref, evidence_source, structural_valid,
                semantic_valid, semantic_score, validation_note, validated_at,
                claim_grounded
            )
            VALUES (
                gen_random_uuid(), :section_id, :trace_id, :claim_index, :claim_text,
                :chunk_id, :paper_id, :passage, :page_number, :section_ref, :source,
                :structural, :semantic, :score, :note, now(), :grounded
            )
            """
        ),
        rows,
    )
