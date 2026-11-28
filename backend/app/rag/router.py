from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import UserContext, get_current_user
from app.core.db import get_db
from app.core.errors import AppError
from app.embeddings.models import ModelProvider, ModelUnavailableError, get_model_provider
from app.rag.orchestrator import RagServices, answer_question
from app.search.index import IndexUnavailableError, VectorIndex, get_vector_index

router = APIRouter(prefix="/rag", tags=["rag"])


class RAGQueryRequest(BaseModel):
    question: str = Field(..., min_length=3, max_length=1000)
    paper_ids: list[uuid.UUID] | None = Field(default=None, max_length=50)


def get_rag_services(
    index: VectorIndex = Depends(get_vector_index),
    provider: ModelProvider = Depends(get_model_provider),
) -> RagServices:
    return RagServices(index=index, provider=provider)


@router.post("/query", status_code=status.HTTP_200_OK)
async def query_rag(
    body: RAGQueryRequest,
    current_user: UserContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    services: RagServices = Depends(get_rag_services),
) -> dict[str, Any]:
    try:
        result = await answer_question(
            db, services, body.question, body.paper_ids, current_user.user_id
        )
    except IndexUnavailableError as exc:
        raise AppError(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "SEARCH_INDEX_UNAVAILABLE",
            "The search index cannot be reached.",
        ) from exc
    except ModelUnavailableError as exc:
        raise AppError(
            status.HTTP_503_SERVICE_UNAVAILABLE, "SEARCH_MODEL_UNAVAILABLE", str(exc)
        ) from exc
    return {
        "data": result,
        "meta": {"degraded": result["semantic_validation"] == "unavailable"},
        "error": None,
    }


@router.get("/traces/{trace_id}")
async def get_trace(
    trace_id: uuid.UUID,
    current_user: UserContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    row = await db.execute(text("SELECT * FROM rag_traces WHERE id = :id"), {"id": str(trace_id)})
    trace = row.mappings().first()
    if trace is None:
        raise HTTPException(status_code=404, detail="Answer not found")
    if str(trace["user_id"]) != str(current_user.user_id):
        raise HTTPException(status_code=403, detail="This answer belongs to another user")
    evidence = await db.execute(
        text(
            "SELECT * FROM evidence_citations WHERE trace_id = :id "
            "ORDER BY claim_index, chunk_id"
        ),
        {"id": str(trace_id)},
    )
    return {
        "data": {**trace, "evidence": [dict(r) for r in evidence.mappings()]},
        "meta": None,
        "error": None,
    }
