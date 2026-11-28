from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_db
from app.core.errors import AppError
from app.embeddings.models import ModelProvider, ModelUnavailableError, get_model_provider
from app.search.filters import FilterSpec
from app.search.index import IndexUnavailableError, VectorIndex, get_vector_index
from app.search.query_preprocessor import preprocess
from app.search.service import search

router = APIRouter(prefix="/search", tags=["search"])

_STRATEGY_PATTERN = "^(bm25_only|dense_only|hybrid_rrf|hybrid_rerank)$"


class SearchRequest(BaseModel):
    q: str = Field(..., min_length=2, max_length=500)
    strategy: str = Field(default="hybrid_rrf", pattern=_STRATEGY_PATTERN)
    year_from: int | None = None
    year_to: int | None = None
    open_access: bool | None = None
    topics: list[str] | None = None
    source_providers: list[str] | None = None
    author: str | None = None
    page: int = Field(default=1, ge=1)
    per_page: int = Field(default=20, ge=1, le=100)


@router.post("")
async def search_papers_post(
    body: SearchRequest,
    db: AsyncSession = Depends(get_db),
    index: VectorIndex = Depends(get_vector_index),
    provider: ModelProvider = Depends(get_model_provider),
) -> dict[str, Any]:
    try:
        parsed = preprocess(body.q)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    year = parsed.fields.get("year", "")
    exact_year = int(year) if year.isdigit() else None
    filters = FilterSpec(
        year_from=body.year_from if body.year_from is not None else exact_year,
        year_to=body.year_to if body.year_to is not None else exact_year,
        open_access=body.open_access,
        topics=body.topics,
        source_providers=body.source_providers,
        author=body.author or parsed.fields.get("author"),
        doi=parsed.fields.get("doi"),
    )

    try:
        found = await search(
            db,
            index,
            provider,
            query=parsed.text,
            strategy=body.strategy,
            filters=filters,
            page=body.page,
            per_page=body.per_page,
        )
    except IndexUnavailableError as exc:
        raise AppError(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "SEARCH_INDEX_UNAVAILABLE",
            "The search index cannot be reached.",
            meta={"index_status": {"state": "unavailable"}},
        ) from exc
    except ModelUnavailableError as exc:
        raise AppError(
            status.HTTP_503_SERVICE_UNAVAILABLE, "SEARCH_MODEL_UNAVAILABLE", str(exc)
        ) from exc

    return {
        "data": found.results,
        "meta": {
            "page": body.page,
            "per_page": body.per_page,
            "total": found.total,
            "matching_filters": found.matching_filters,
            "strategy": body.strategy,
            "query": body.q,
            "models": found.models,
            "index_status": {"state": found.state, "indexed_papers": found.indexed_papers},
            "degraded": bool(found.missing_from_database),
        },
        "error": None,
    }


@router.get("")
async def search_papers_get(
    q: str = Query(..., min_length=2, max_length=500),
    strategy: str = Query(default="hybrid_rrf", pattern=_STRATEGY_PATTERN),
    year_from: int | None = Query(default=None),
    year_to: int | None = Query(default=None),
    open_access: bool | None = Query(default=None),
    topics: list[str] | None = Query(default=None),
    source_providers: list[str] | None = Query(default=None),
    author: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    index: VectorIndex = Depends(get_vector_index),
    provider: ModelProvider = Depends(get_model_provider),
) -> dict[str, Any]:
    request = SearchRequest(
        q=q,
        strategy=strategy,
        year_from=year_from,
        year_to=year_to,
        open_access=open_access,
        topics=topics,
        source_providers=source_providers,
        author=author,
        page=page,
        per_page=per_page,
    )
    return await search_papers_post(request, db, index, provider)
