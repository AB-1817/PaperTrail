"""Answer a question from retrieved passages and check every claim (PAPERTRAIL.md 8.3)."""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import structlog
from fastapi import status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import AppError
from app.embeddings.models import ModelProvider
from app.rag.claims import INSUFFICIENT_PHRASE
from app.rag.evidence import Retrieval, retrieve_evidence
from app.rag.generation import generate
from app.rag.guard import build_context, is_unsafe_output
from app.rag.llm_provider import LLMProvider, get_llm_provider
from app.rag.verification import Verification, store_evidence, verify_text
from app.search.index import VectorIndex

logger = structlog.get_logger(__name__)

INSUFFICIENT_MESSAGE = (
    "The retrieved passages do not provide sufficient evidence to fully answer this "
    "question. The answer above is based on partial evidence only."
)
NO_EVIDENCE_MESSAGE = "No usable passages were found in the selected scope."


@dataclass
class RagServices:
    index: VectorIndex
    provider: ModelProvider
    llm: Callable[[], LLMProvider] = get_llm_provider


class _Timer:
    def __init__(self) -> None:
        self.stages: dict[str, int] = {}
        self._last = time.perf_counter()

    def mark(self, stage: str) -> None:
        now = time.perf_counter()
        self.stages[stage] = round((now - self._last) * 1000)
        self._last = now


async def _save_trace(db: AsyncSession, values: dict[str, Any]) -> str:
    trace_id = str(uuid.uuid4())
    await db.execute(
        text(
            """
            INSERT INTO rag_traces (
                id, user_id, question, paper_scope, retrieved_ids, context_ids,
                excluded_ids, models, latency_ms, input_tokens, output_tokens, answer,
                grounding_status, grounded_claim_fraction
            )
            VALUES (
                :id, :user_id, :question, CAST(:scope AS uuid[]), :retrieved, :context,
                :excluded, CAST(:models AS jsonb), CAST(:latency AS jsonb), :input_tokens,
                :output_tokens, :answer, :status, :fraction
            )
            """
        ),
        {
            "id": trace_id,
            **values,
            "models": json.dumps(values["models"]),
            "latency": json.dumps(values["latency"]),
        },
    )
    return trace_id


async def answer_question(
    db: AsyncSession,
    services: RagServices,
    question: str,
    paper_ids: list[uuid.UUID] | None,
    user_id: uuid.UUID,
) -> dict[str, Any]:
    settings = get_settings()
    timer = _Timer()
    retrieval: Retrieval = await retrieve_evidence(
        db,
        services.index,
        services.provider,
        question,
        paper_ids,
        user_id,
        candidates=settings.rag_candidates,
        top=settings.rag_context_passages,
    )
    timer.mark("retrieval_and_rerank")
    context, used, excluded = build_context(retrieval.selected, settings.rag_context_tokens)

    record: dict[str, Any] = {
        "user_id": str(user_id),
        "question": question,
        "scope": [str(p) for p in paper_ids] if paper_ids else None,
        "retrieved": [e.id for e in retrieval.retrieved],
        "context": [e.id for e in used],
        "excluded": [e.id for e in excluded],
        "models": {},
        "latency": timer.stages,
        "input_tokens": None,
        "output_tokens": None,
        "answer": INSUFFICIENT_PHRASE,
        "status": "insufficient_evidence",
        "fraction": 0.0,
    }
    verification = Verification([], None)
    message: str | None = NO_EVIDENCE_MESSAGE

    if retrieval.retrieved:
        record["models"] = {
            "embedding": services.provider.dense().model_id,
            "reranker": services.provider.reranker().model_id,
        }
    if used:
        llm = services.llm()
        response = await generate(llm, question, context)
        timer.mark("generation")
        record.update(
            answer=response.content,
            input_tokens=response.input_tokens,
            output_tokens=response.output_tokens,
        )
        record["models"]["llm"] = f"{llm.provider_name}:{response.model_id}"
        if is_unsafe_output(response.content):
            record.update(status="rejected_output")
            await _save_trace(db, record)
            await db.commit()
            raise AppError(
                status.HTTP_502_BAD_GATEWAY,
                "LLM_OUTPUT_REJECTED",
                "The generated answer contained instruction-like content and was discarded.",
            )
        verification = await verify_text(
            db, services.provider, response.content, retrieval.retrieved, str(user_id)
        )
        timer.mark("validation")
        if verification.nli_model:
            record["models"]["nli"] = verification.nli_model
        fraction = verification.grounded_fraction
        record["fraction"] = round(fraction, 4)
        if not verification.claims:
            message = INSUFFICIENT_MESSAGE
        elif fraction >= settings.rag_grounding_threshold:
            record["status"], message = "grounded", None
        else:
            record["status"], message = "insufficient", INSUFFICIENT_MESSAGE

    trace_id = await _save_trace(db, record)
    await store_evidence(db, verification, trace_id=trace_id)
    await db.commit()
    logger.info(
        "rag_answered",
        trace_id=trace_id,
        status=record["status"],
        claims=len(verification.claims),
        latency_ms=timer.stages,
    )
    return {
        "trace_id": trace_id,
        "answer": record["answer"],
        "claims": [claim.as_dict() for claim in verification.claims],
        "grounding_status": record["status"],
        "grounded_claim_fraction": record["fraction"],
        "message": message,
        "evidence": {
            "retrieved": len(retrieval.retrieved),
            "full_text_passages": sum(e.source == "full_text" for e in used),
            "abstracts": sum(e.source == "abstract" for e in used),
            "excluded_as_suspicious": len(excluded),
        },
        "semantic_validation": (
            "not_run"
            if not used
            else ("available" if verification.semantic_available else "unavailable")
        ),
        "models": record["models"],
    }
