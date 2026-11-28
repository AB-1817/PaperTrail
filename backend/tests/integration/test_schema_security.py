"""Row level security on the migrated schema (PAPERTRAIL.md 5.1)."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.ingestion.persist import persist_batch
from tests.integration.factories import count, paper


async def test_every_public_table_has_row_level_security(db: AsyncSession) -> None:
    rows = await db.execute(
        text(
            """
            SELECT c.relname FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public' AND c.relkind = 'r' AND NOT c.relrowsecurity
            """
        )
    )

    assert list(rows.scalars()) == []


async def test_anonymous_key_cannot_read_or_change_papers(db: AsyncSession) -> None:
    await persist_batch(db, [paper()])
    await db.execute(text("SET LOCAL ROLE anon"))

    assert await count(db, "papers") == 0
    deleted = await db.execute(text("DELETE FROM papers RETURNING id"))
    assert deleted.all() == []
    with pytest.raises(DBAPIError, match="row-level security"):
        await db.execute(text("INSERT INTO papers (title) VALUES ('injected')"))


async def test_signed_in_users_read_papers_but_cannot_write(db: AsyncSession) -> None:
    await persist_batch(db, [paper()])
    await db.execute(text("SET LOCAL ROLE authenticated"))

    assert await count(db, "papers") == 1
    deleted = await db.execute(text("DELETE FROM papers RETURNING id"))
    assert deleted.all() == []
    with pytest.raises(DBAPIError, match="row-level security"):
        await db.execute(text("INSERT INTO papers (title) VALUES ('injected')"))
