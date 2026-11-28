from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import UserContext, get_current_user
from app.core.db import get_db
from app.core.errors import AppError
from app.embeddings.models import ModelUnavailableError
from app.rag.orchestrator import RagServices
from app.rag.router import get_rag_services
from app.reviews import exporter, matrix_builder, projects, synthesis_generator
from app.reviews.schemas import ReviewAddPaper, ReviewCreate, ReviewResponse
from app.reviews.sections import load_sections
from app.search.index import IndexUnavailableError
from app.workspace.repository import paper_exists

router = APIRouter(prefix="/reviews", tags=["reviews"])


async def owned_review(
    review_id: uuid.UUID,
    current_user: UserContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """The review, only for its owner: 404 if absent, 403 if someone else's."""
    review = await projects.get_review(db, review_id)
    if review is None:
        raise HTTPException(status_code=404, detail="Review not found")
    if str(review["user_id"]) != str(current_user.user_id):
        raise HTTPException(status_code=403, detail="This review belongs to another user")
    return review


@router.post("", response_model=ReviewResponse, status_code=status.HTTP_201_CREATED)
async def create_review(
    body: ReviewCreate,
    current_user: UserContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ReviewResponse:
    item = await projects.create_review(db, current_user.user_id, body.title, body.description)
    return ReviewResponse(**item)


@router.get("", response_model=dict[str, Any])
async def list_reviews(
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=20, ge=1, le=100),
    current_user: UserContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    items, total = await projects.list_reviews(db, current_user.user_id, page, per_page)
    return {
        "data": [ReviewResponse(**i) for i in items],
        "meta": {"page": page, "per_page": per_page, "total": total},
        "error": None,
    }


@router.get("/{review_id}", response_model=ReviewResponse)
async def get_review(review: dict[str, Any] = Depends(owned_review)) -> ReviewResponse:
    return ReviewResponse(**review)


@router.get("/{review_id}/papers")
async def get_review_papers(
    review: dict[str, Any] = Depends(owned_review),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    papers = await projects.get_review_papers(db, review["id"])
    return {"data": papers, "meta": {"total": len(papers)}, "error": None}


@router.post("/{review_id}/papers", status_code=status.HTTP_200_OK)
async def add_paper_to_review(
    body: ReviewAddPaper,
    review: dict[str, Any] = Depends(owned_review),
    db: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    if not await paper_exists(db, body.paper_id):
        raise HTTPException(status_code=404, detail="Paper not found")
    if not await projects.add_paper_to_review(db, review["id"], body.paper_id):
        raise AppError(422, "PAPER_COUNT", f"A review holds at most {projects.MAX_PAPERS} papers.")
    return {"status": "added"}


@router.delete("/{review_id}/papers/{paper_id}", status_code=status.HTTP_200_OK)
async def remove_paper_from_review(
    paper_id: uuid.UUID,
    review: dict[str, Any] = Depends(owned_review),
    db: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    if not await projects.remove_paper_from_review(db, review["id"], paper_id):
        raise HTTPException(status_code=404, detail="Paper not found in review")
    return {"status": "removed"}


@router.post("/{review_id}/sections/{section_type}/generate")
async def generate_review_section(
    section_type: str,
    review: dict[str, Any] = Depends(owned_review),
    current_user: UserContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    services: RagServices = Depends(get_rag_services),
) -> dict[str, Any]:
    try:
        result = await synthesis_generator.generate_section(
            db, services, review["id"], section_type, current_user.user_id
        )
    except IndexUnavailableError as exc:
        raise AppError(
            503, "SEARCH_INDEX_UNAVAILABLE", "The search index cannot be reached."
        ) from exc
    except ModelUnavailableError as exc:
        raise AppError(503, "SEARCH_MODEL_UNAVAILABLE", str(exc)) from exc
    degraded = result["generation_info"]["semantic_validation"] == "unavailable"
    return {"data": result, "meta": {"degraded": degraded}, "error": None}


@router.get("/{review_id}/sections")
async def get_review_sections(
    review: dict[str, Any] = Depends(owned_review),
    current_user: UserContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    items = await load_sections(db, review["id"], current_user.user_id)
    return {"data": items, "meta": {"total": len(items)}, "error": None}


@router.get("/{review_id}/matrix")
async def get_review_matrix(
    review: dict[str, Any] = Depends(owned_review),
    current_user: UserContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    matrix = await matrix_builder.build_comparison_matrix(db, review["id"], current_user.user_id)
    return {"data": matrix, "meta": {"total": len(matrix)}, "error": None}


@router.get("/{review_id}/export")
async def export_review_markdown(
    review: dict[str, Any] = Depends(owned_review),
    current_user: UserContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    sections = await load_sections(db, review["id"], current_user.user_id)
    matrix = await matrix_builder.build_comparison_matrix(db, review["id"], current_user.user_id)
    filename = f"literature_review_{review['id']}.md"
    return Response(
        content=exporter.export_to_markdown(review, sections, matrix),
        media_type="text/markdown",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
