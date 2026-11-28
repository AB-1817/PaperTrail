from __future__ import annotations

import uuid
from dataclasses import replace
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import UserContext, get_current_user
from app.core.db import get_db
from app.core.errors import AppError
from app.recommendations import recommender
from app.recommendations.config import RecommendationConfig
from app.recommendations.schemas import EventCreate
from app.search.index import IndexUnavailableError, VectorIndex, get_vector_index
from app.workspace.repository import paper_exists

router = APIRouter(prefix="/recommendations", tags=["recommendations"])


def _response(result: recommender.Recommendations, **meta: Any) -> dict[str, Any]:
    return {
        "data": result.items,
        "meta": {
            "total": len(result.items),
            "strategy": result.strategy,
            "cold_start": result.cold_start,
            "message": result.message,
            **meta,
        },
        "error": None,
    }


def _unavailable() -> AppError:
    return AppError(
        status.HTTP_503_SERVICE_UNAVAILABLE,
        "SEARCH_INDEX_UNAVAILABLE",
        "The search index cannot be reached.",
    )


async def _require_paper(db: AsyncSession, paper_id: uuid.UUID) -> None:
    if not await paper_exists(db, paper_id):
        raise HTTPException(status_code=404, detail="Paper not found")


@router.get("/personalized")
async def get_personalized_recommendations(
    limit: int = Query(default=20, ge=1, le=50),
    current_user: UserContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    index: VectorIndex = Depends(get_vector_index),
) -> dict[str, Any]:
    config = replace(RecommendationConfig(), max_results=limit)
    try:
        result = await recommender.personalized(db, index, current_user.user_id, config)
    except IndexUnavailableError as exc:
        raise _unavailable() from exc
    run_id = await recommender.record_run(db, current_user.user_id, config, result)
    await db.commit()
    return _response(result, run_id=run_id)


@router.get("/content/{paper_id}")
async def get_content_recommendations(
    paper_id: uuid.UUID,
    limit: int = Query(default=20, ge=1, le=50),
    db: AsyncSession = Depends(get_db),
    index: VectorIndex = Depends(get_vector_index),
) -> dict[str, Any]:
    await _require_paper(db, paper_id)
    try:
        result = await recommender.similar_to_paper(db, index, paper_id, limit)
    except IndexUnavailableError as exc:
        raise _unavailable() from exc
    if result is None:
        raise AppError(
            status.HTTP_409_CONFLICT,
            "PAPER_NOT_INDEXED",
            "This paper is not in the search index yet.",
        )
    return _response(result)


@router.get("/citation/{paper_id}")
async def get_citation_recommendations(
    paper_id: uuid.UUID,
    limit: int = Query(default=20, ge=1, le=50),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await _require_paper(db, paper_id)
    return _response(await recommender.related_by_citation(db, paper_id, limit))


@router.post("/events")
async def record_recommendation_event(
    body: EventCreate,
    current_user: UserContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await _require_paper(db, body.paper_id)
    await db.execute(
        text(
            """
            INSERT INTO recommendation_events (id, user_id, paper_id, event_type, source)
            VALUES (:id, :uid, :pid, :type, :src)
            """
        ),
        {
            "id": str(uuid.uuid4()),
            "uid": str(current_user.user_id),
            "pid": str(body.paper_id),
            "type": body.event_type,
            "src": body.source,
        },
    )
    await db.commit()
    return {"data": {"status": "recorded"}, "meta": None, "error": None}
