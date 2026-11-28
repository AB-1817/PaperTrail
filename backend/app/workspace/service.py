"""Workspace rules: who may touch what, and what counts as a conflict."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable

from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import UserContext
from app.core.errors import AppError
from app.workspace import repository
from app.workspace.repository import Owned

_NAMES: dict[Owned, str] = {"collections": "Collection", "notes": "Note", "tags": "Tag"}


async def require_owned(
    db: AsyncSession, table: Owned, row_id: uuid.UUID, user: UserContext
) -> None:
    """404 if the row does not exist, 403 if it belongs to someone else."""
    owner = await repository.owner_of(db, table, row_id)
    if owner is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=f"{_NAMES[table]} not found")
    if owner != user.user_id:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, detail=f"This {_NAMES[table].lower()} is not yours"
        )


async def require_paper(db: AsyncSession, paper_id: uuid.UUID) -> None:
    if not await repository.paper_exists(db, paper_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Paper not found")


async def unique_name[T](db: AsyncSession, action: Awaitable[T], kind: str) -> T:
    """Turn a duplicate name into 409."""
    try:
        return await action
    except IntegrityError as exc:
        await db.rollback()
        if "name_unique" not in str(exc.orig):
            raise
        raise AppError(
            status.HTTP_409_CONFLICT,
            "DUPLICATE_NAME",
            f"You already have a {kind} with this name.",
        ) from exc
