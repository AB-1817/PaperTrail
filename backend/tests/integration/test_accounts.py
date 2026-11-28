"""Accounts: the sign-up trigger and the signed-in user's own profile."""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from tests.conftest import auth_headers
from tests.integration.search_support import Sessions
from tests.integration.users import api_client


async def sign_up(db: AsyncSession) -> uuid.UUID:
    """What Supabase Auth does on registration: one row in `auth.users`."""
    user_id = uuid.uuid4()
    await db.execute(
        text("INSERT INTO auth.users (id, email) VALUES (:id, :email)"),
        {"id": str(user_id), "email": f"{user_id}@test.example"},
    )
    await db.commit()
    return user_id


async def test_signing_up_creates_a_profile(db: AsyncSession) -> None:
    user_id = await sign_up(db)

    profiles = await db.execute(
        text("SELECT count(*) FROM profiles WHERE id = :id"), {"id": str(user_id)}
    )

    assert profiles.scalar_one() == 1


async def test_me_returns_the_profile_of_the_token_owner(
    db: AsyncSession, sessions: Sessions
) -> None:
    user_id, other_id = await sign_up(db), await sign_up(db)
    for owner, name in ((user_id, "Reader"), (other_id, "Someone else")):
        await db.execute(
            text("UPDATE profiles SET display_name = :name WHERE id = :id"),
            {"name": name, "id": str(owner)},
        )
    await db.commit()

    # No sign-in override: the token is verified as in production.
    async with api_client(sessions) as (client, _):
        response = await client.get("/api/v1/auth/me", headers=auth_headers(user_id))

    assert response.status_code == 200
    body = response.json()
    assert (body["id"], body["display_name"]) == (str(user_id), "Reader")
    assert body["email"] == f"{user_id}@test.example"
