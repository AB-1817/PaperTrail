from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import UserContext, get_current_user
from app.core.db import get_db
from app.workspace import repository
from app.workspace.schemas import (
    CollectionAddPaper,
    CollectionCreate,
    CollectionResponse,
    CollectionUpdate,
    NoteCreate,
    NoteResponse,
    NoteUpdate,
    ReadingProgressUpdate,
    SavedPaperResponse,
    TagCreate,
    TagResponse,
)
from app.workspace.service import require_owned, require_paper, unique_name

router = APIRouter(prefix="/workspace", tags=["workspace"])
collections_router = APIRouter(prefix="/collections", tags=["collections"])

NO_CONTENT: dict[str, Any] = {
    "status_code": status.HTTP_204_NO_CONTENT,
    "response_class": Response,
}


def _envelope(data: Any, **meta: Any) -> dict[str, Any]:
    return {"data": data, "meta": meta or None, "error": None}


def _done() -> Response:
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ── Collections ─────────────────────────────────────────────────────────────


@collections_router.get("")
async def list_collections(
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=20, ge=1, le=100),
    user: UserContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    items, total = await repository.list_collections(db, user.user_id, page, per_page)
    return _envelope(
        [CollectionResponse(**i) for i in items], page=page, per_page=per_page, total=total
    )


@collections_router.post("", response_model=CollectionResponse, status_code=status.HTTP_201_CREATED)
async def create_collection(
    body: CollectionCreate,
    user: UserContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> CollectionResponse:
    created = await unique_name(
        db,
        repository.create_collection(db, user.user_id, body.name, body.description),
        "collection",
    )
    return CollectionResponse(**await repository.get_collection(db, created))


@collections_router.get("/{collection_id}", response_model=CollectionResponse)
async def get_collection(
    collection_id: uuid.UUID,
    user: UserContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> CollectionResponse:
    await require_owned(db, "collections", collection_id, user)
    return CollectionResponse(**await repository.get_collection(db, collection_id))


@collections_router.put("/{collection_id}", response_model=CollectionResponse)
async def update_collection(
    collection_id: uuid.UUID,
    body: CollectionUpdate,
    user: UserContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> CollectionResponse:
    await require_owned(db, "collections", collection_id, user)
    await unique_name(
        db,
        repository.update_collection(db, collection_id, body.name, body.description),
        "collection",
    )
    return CollectionResponse(**await repository.get_collection(db, collection_id))


@collections_router.delete("/{collection_id}", **NO_CONTENT)
async def delete_collection(
    collection_id: uuid.UUID,
    user: UserContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    await require_owned(db, "collections", collection_id, user)
    await repository.delete_collection(db, collection_id)
    return _done()


@collections_router.get("/{collection_id}/papers")
async def list_collection_papers(
    collection_id: uuid.UUID,
    user: UserContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await require_owned(db, "collections", collection_id, user)
    papers = await repository.collection_papers(db, collection_id)
    return _envelope(papers, total=len(papers))


@collections_router.post("/{collection_id}/papers")
async def add_paper_to_collection(
    collection_id: uuid.UUID,
    body: CollectionAddPaper,
    user: UserContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    await require_owned(db, "collections", collection_id, user)
    await require_paper(db, body.paper_id)
    await repository.add_paper_to_collection(db, collection_id, body.paper_id)
    return {"status": "added"}


@collections_router.delete("/{collection_id}/papers/{paper_id}")
async def remove_paper_from_collection(
    collection_id: uuid.UUID,
    paper_id: uuid.UUID,
    user: UserContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    await require_owned(db, "collections", collection_id, user)
    if not await repository.remove_paper_from_collection(db, collection_id, paper_id):
        raise HTTPException(status_code=404, detail="Paper not found in collection")
    return {"status": "removed"}


# ── Overviews ───────────────────────────────────────────────────────────────


@router.get("/summary")
async def get_summary(
    user: UserContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    return _envelope(await repository.summary(db, user.user_id))


@router.get("/papers/{paper_id}")
async def get_paper_state(
    paper_id: uuid.UUID,
    user: UserContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await require_paper(db, paper_id)
    return _envelope(await repository.paper_state(db, user.user_id, paper_id))


# ── Saved papers and reading status ─────────────────────────────────────────


@router.get("/saved-papers")
async def list_saved_papers(
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=20, ge=1, le=100),
    user: UserContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    items, total = await repository.list_saved_papers(db, user.user_id, page, per_page)
    return _envelope(
        [SavedPaperResponse(**i) for i in items], page=page, per_page=per_page, total=total
    )


@router.post("/saved-papers", status_code=status.HTTP_201_CREATED)
async def save_paper(
    body: CollectionAddPaper,
    user: UserContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await require_paper(db, body.paper_id)
    return await repository.save_paper(db, user.user_id, body.paper_id)


@router.delete("/saved-papers/{paper_id}", **NO_CONTENT)
async def unsave_paper(
    paper_id: uuid.UUID,
    user: UserContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    if not await repository.unsave_paper(db, user.user_id, paper_id):
        raise HTTPException(status_code=404, detail="Saved paper not found")
    return _done()


@router.get("/reading-progress")
async def list_reading_progress(
    user: UserContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    items = await repository.list_reading_progress(db, user.user_id)
    return _envelope(items, total=len(items))


@router.put("/reading-progress/{paper_id}")
async def set_reading_progress(
    paper_id: uuid.UUID,
    body: ReadingProgressUpdate,
    user: UserContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await require_paper(db, paper_id)
    await repository.set_reading_status(db, user.user_id, paper_id, body.status)
    return {"paper_id": paper_id, "status": body.status}


# ── Notes ───────────────────────────────────────────────────────────────────


@router.get("/notes")
async def list_notes(
    paper_id: uuid.UUID | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=20, ge=1, le=100),
    user: UserContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    items, total = await repository.list_notes(db, user.user_id, paper_id, page, per_page)
    return _envelope([NoteResponse(**i) for i in items], page=page, per_page=per_page, total=total)


@router.post("/notes", response_model=NoteResponse, status_code=status.HTTP_201_CREATED)
async def create_note(
    body: NoteCreate,
    user: UserContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> NoteResponse:
    await require_paper(db, body.paper_id)
    note_id = await repository.create_note(db, user.user_id, body.paper_id, body.content)
    return NoteResponse(**await repository.get_note(db, note_id))


@router.put("/notes/{note_id}", response_model=NoteResponse)
async def update_note(
    note_id: uuid.UUID,
    body: NoteUpdate,
    user: UserContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> NoteResponse:
    await require_owned(db, "notes", note_id, user)
    await repository.update_note(db, note_id, body.content)
    return NoteResponse(**await repository.get_note(db, note_id))


@router.delete("/notes/{note_id}", **NO_CONTENT)
async def delete_note(
    note_id: uuid.UUID,
    user: UserContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    await require_owned(db, "notes", note_id, user)
    await repository.delete_note(db, note_id)
    return _done()


# ── Tags ────────────────────────────────────────────────────────────────────


@router.get("/tags")
async def list_tags(
    user: UserContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    items = await repository.list_tags(db, user.user_id)
    return _envelope([TagResponse(**i) for i in items], total=len(items))


@router.post("/tags", response_model=TagResponse, status_code=status.HTTP_201_CREATED)
async def create_tag(
    body: TagCreate,
    user: UserContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> TagResponse:
    tag_id = await unique_name(db, repository.create_tag(db, user.user_id, body.name), "tag")
    return TagResponse(id=tag_id, name=body.name)


@router.delete("/tags/{tag_id}", **NO_CONTENT)
async def delete_tag(
    tag_id: uuid.UUID,
    user: UserContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    await require_owned(db, "tags", tag_id, user)
    await repository.delete_tag(db, tag_id)
    return _done()


@router.put("/papers/{paper_id}/tags/{tag_id}", **NO_CONTENT)
async def tag_paper(
    paper_id: uuid.UUID,
    tag_id: uuid.UUID,
    user: UserContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    await require_owned(db, "tags", tag_id, user)
    await require_paper(db, paper_id)
    await repository.tag_paper(db, user.user_id, paper_id, tag_id)
    return _done()


@router.delete("/papers/{paper_id}/tags/{tag_id}", **NO_CONTENT)
async def untag_paper(
    paper_id: uuid.UUID,
    tag_id: uuid.UUID,
    user: UserContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    await require_owned(db, "tags", tag_id, user)
    if not await repository.untag_paper(db, user.user_id, paper_id, tag_id):
        raise HTTPException(status_code=404, detail="This paper does not have that tag")
    return _done()
