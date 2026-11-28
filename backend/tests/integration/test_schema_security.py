"""Row level security on the migrated schema.

Shared and system tables are reachable only through the backend. This is stricter than
PAPERTRAIL.md 5.1, following migrations 20261121000004 and 20261121000005.
"""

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


@pytest.mark.parametrize("role", ["anon", "authenticated"])
async def test_data_api_roles_cannot_read_or_change_shared_tables(
    db: AsyncSession, role: str
) -> None:
    await persist_batch(db, [paper()])
    # `role` is one of the two literals above.
    await db.execute(text(f"SET LOCAL ROLE {role}"))

    for table in ("papers", "paper_sources", "qdrant_indexing_queue"):
        assert await count(db, table) == 0, table
    deleted = await db.execute(text("DELETE FROM papers RETURNING id"))
    assert deleted.all() == []
    with pytest.raises(DBAPIError, match="row-level security"):
        await db.execute(text("INSERT INTO papers (title) VALUES ('injected')"))


async def test_no_policy_exposes_shared_or_system_tables_directly(db: AsyncSession) -> None:
    rows = await db.execute(
        text(
            """
            SELECT tablename FROM pg_policies
            WHERE schemaname = 'public' AND tablename IN (
                'papers', 'authors', 'institutions', 'paper_authors', 'paper_references',
                'paper_sources', 'paper_topics', 'documents', 'document_chunks',
                'ingestion_jobs', 'qdrant_indexing_queue', 'harvest_state',
                'evaluation_datasets', 'relevance_judgments', 'retrieval_experiments',
                'evaluation_results'
            )
            """
        )
    )

    assert list(rows.scalars()) == []
