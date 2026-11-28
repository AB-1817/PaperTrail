"""Test users: a row in the auth schema and the matching request identity."""

from __future__ import annotations

import uuid
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth.dependencies import UserContext, get_current_user
from app.core.db import get_db
from app.main import app


async def make_user(db: AsyncSession, *, is_admin: bool = False) -> UserContext:
    user = UserContext(
        user_id=uuid.uuid4(),
        email="test@example.org",
        role="authenticated",
        is_admin=is_admin,
    )
    await db.execute(
        text("INSERT INTO auth.users (id, email) VALUES (:id, :email)"),
        {"id": str(user.user_id), "email": user.email},
    )
    await db.execute(
        text("INSERT INTO profiles (id) VALUES (:id) ON CONFLICT (id) DO NOTHING"),
        {"id": str(user.user_id)},
    )
    await db.commit()
    return user


@asynccontextmanager
async def api_client(
    sessions: async_sessionmaker[AsyncSession], overrides: dict[Any, Any] | None = None
) -> AsyncGenerator[tuple[AsyncClient, Any], None]:
    """A client on the test database. Yields the client and a function to sign in."""

    async def database() -> AsyncGenerator[AsyncSession, None]:
        async with sessions() as session:
            yield session
            await session.commit()

    def sign_in(user: UserContext) -> None:
        app.dependency_overrides[get_current_user] = lambda: user

    app.dependency_overrides.update({get_db: database, **(overrides or {})})
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            yield client, sign_in
    finally:
        app.dependency_overrides.clear()
