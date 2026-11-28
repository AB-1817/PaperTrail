"""Generate one review section from the review's papers and check every claim."""

from __future__ import annotations

import json
import uuid
from typing import Any

import structlog
from fastapi import status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import AppError
from app.rag.claims import INSUFFICIENT_PHRASE
from app.rag.evidence import retrieve_balanced
from app.rag.generation import generate
from app.rag.guard import build_context, is_unsafe_output
from app.rag.orchestrator import RagServices
from app.rag.verification import Verification, store_evidence, verify_text
from app.reviews.projects import MAX_PAPERS, MIN_PAPERS, get_review_papers

logger = structlog.get_logger(__name__)

CANDIDATES_PER_PAPER = 5
SELECTED_PER_PAPER = 2

# (what to write, what to search the papers for)
SECTIONS: dict[str, tuple[str, str]] = {
    "overview": (
        "Give an overview of the questions these papers address and their scope.",
        "research problem, motivation and scope",
    ),
    "themes": ("Describe themes the papers share.", "central ideas and themes"),
    "methodologies": (
        "Compare the methods and experimental designs used.",
        "method, model architecture and experimental design",
    ),
    "findings": (
        "Report the main results and contributions.",
        "experimental results and contributions",
    ),
    "similarities": ("State where the papers agree.", "shared conclusions and agreement"),
    "contradictions": (
        "State where the papers disagree or report conflicting results.",
        "disagreement with prior work and conflicting results",
    ),
    "limitations": (
        "List the limitations the papers state about their own work.",
        "limitations, weaknesses and threats to validity",
    ),
    "gaps": (
        "Describe questions the papers leave open.",
        "open questions and unresolved problems",
    ),
    "future_directions": (
        "Describe the directions for future work the papers suggest.",
        "future work and next steps",
    ),
}
SECTION_TYPES = list(SECTIONS)


async def generate_section(
    db: AsyncSession,
    services: RagServices,
    review_id: uuid.UUID,
    section_type: str,
    user_id: uuid.UUID,
) -> dict[str, Any]:
    if section_type not in SECTIONS:
        raise AppError(400, "INVALID_SECTION_TYPE", f"Unknown section type {section_type}")
    papers = await get_review_papers(db, review_id)
    if not MIN_PAPERS <= len(papers) <= MAX_PAPERS:
        raise AppError(
            422,
            "PAPER_COUNT",
            f"A review needs {MIN_PAPERS} to {MAX_PAPERS} papers; this one has {len(papers)}.",
        )
    settings = get_settings()
    task, search_for = SECTIONS[section_type]
    retrieval = await retrieve_balanced(
        db,
        services.index,
        services.provider,
        search_for,
        [p["id"] for p in papers],
        user_id,
        candidates_per_paper=CANDIDATES_PER_PAPER,
        selected_per_paper=SELECTED_PER_PAPER,
    )
    # Every paper's best passage must fit, so long passages are shortened.
    per_passage = max(settings.rag_context_tokens // max(len(papers), 1), 200)
    context, used, excluded = build_context(
        retrieval.selected, settings.rag_context_tokens, per_passage
    )

    content, model_id = INSUFFICIENT_PHRASE, None
    verification = Verification([], None)
    grounding = "insufficient_evidence"
    if used:
        llm = services.llm()
        response = await generate(llm, task, context)
        if is_unsafe_output(response.content):
            raise AppError(
                status.HTTP_502_BAD_GATEWAY,
                "LLM_OUTPUT_REJECTED",
                "The generated section contained instruction-like content and was discarded.",
            )
        content, model_id = response.content, f"{llm.provider_name}:{response.model_id}"
        verification = await verify_text(
            db, services.provider, content, retrieval.retrieved, str(user_id)
        )
        if verification.claims:
            enough = verification.grounded_fraction >= settings.rag_grounding_threshold
            grounding = "grounded" if enough else "insufficient"

    used_papers = {e.paper_id for e in used}
    info = {
        "models": {"llm": model_id, "nli": verification.nli_model},
        "papers": len(papers),
        "papers_with_full_text": len({e.paper_id for e in used if e.source == "full_text"}),
        "papers_without_evidence": [
            str(p["id"]) for p in papers if str(p["id"]) not in used_papers
        ],
        "excluded_as_suspicious": len(excluded),
        "semantic_validation": ("available" if verification.semantic_available else "unavailable"),
    }
    abstract_only = not any(e.source == "full_text" for e in used)
    row = await db.execute(
        text(
            """
            INSERT INTO synthesis_sections (
                id, review_id, section_type, content, is_abstract_only, generated_at,
                model_id, grounding_status, grounded_claim_fraction, generation_info
            )
            VALUES (
                gen_random_uuid(), :review, :type, :content, :abstract_only, now(), :model,
                :grounding, :fraction, CAST(:info AS jsonb)
            )
            ON CONFLICT (review_id, section_type) DO UPDATE SET
                content = EXCLUDED.content,
                is_abstract_only = EXCLUDED.is_abstract_only,
                generated_at = now(),
                model_id = EXCLUDED.model_id,
                grounding_status = EXCLUDED.grounding_status,
                grounded_claim_fraction = EXCLUDED.grounded_claim_fraction,
                generation_info = EXCLUDED.generation_info
            RETURNING id
            """
        ),
        {
            "review": str(review_id),
            "type": section_type,
            "content": content,
            "abstract_only": abstract_only,
            "model": model_id,
            "grounding": grounding,
            "fraction": round(verification.grounded_fraction, 4),
            "info": json.dumps(info),
        },
    )
    section_id = str(row.scalar_one())
    # Evidence of an earlier generation no longer describes this text.
    await db.execute(
        text("DELETE FROM evidence_citations WHERE section_id = :id"), {"id": section_id}
    )
    await store_evidence(db, verification, section_id=section_id)
    await db.execute(
        text(
            "UPDATE literature_reviews SET status = 'complete', updated_at = now() "
            "WHERE id = :id"
        ),
        {"id": str(review_id)},
    )
    await db.commit()
    logger.info(
        "review_section_generated",
        review_id=str(review_id),
        section=section_type,
        grounding=grounding,
        claims=len(verification.claims),
    )
    return {
        "id": section_id,
        "review_id": str(review_id),
        "section_type": section_type,
        "content": content,
        "is_abstract_only": abstract_only,
        "model_id": model_id,
        "grounding_status": grounding,
        "grounded_claim_fraction": round(verification.grounded_fraction, 4),
        "claims": [claim.as_dict() for claim in verification.claims],
        "generation_info": info,
    }
