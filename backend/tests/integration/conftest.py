"""A disposable PostgreSQL with every migration applied from an empty database."""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncGenerator, Iterator
from pathlib import Path

import asyncpg
import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool
from testcontainers.postgres import PostgresContainer

HERE = Path(__file__).parent
MIGRATIONS = HERE.parents[2] / "supabase" / "migrations"


async def _apply_schema(dsn: str) -> None:
    connection = await asyncpg.connect(dsn)
    try:
        await connection.execute((HERE / "supabase_stub.sql").read_text(encoding="utf-8"))
        for migration in sorted(MIGRATIONS.glob("*.sql")):
            await connection.execute(migration.read_text(encoding="utf-8"))
    finally:
        await connection.close()


@pytest.fixture(scope="session")
def database_url() -> Iterator[str]:
    try:
        container = PostgresContainer("postgres:17-alpine", driver="asyncpg")
        container.start()
    except Exception as exc:
        # CI must never pass by skipping; a laptop without Docker may.
        if os.environ.get("CI"):
            raise
        pytest.skip(f"Docker is not available for integration tests: {exc}")
    try:
        url = container.get_connection_url()
        asyncio.run(_apply_schema(url.replace("+asyncpg", "")))
        yield url
    finally:
        container.stop()


@pytest_asyncio.fixture
async def engine(database_url: str) -> AsyncGenerator[AsyncEngine, None]:
    """An engine on an emptied database."""
    engine = create_async_engine(database_url, poolclass=NullPool)
    async with engine.begin() as connection:
        await connection.execute(
            text(
                "TRUNCATE papers, authors, paper_sources, paper_references, paper_topics, "
                "qdrant_indexing_queue, ingestion_jobs, harvest_state CASCADE"
            )
        )
    yield engine
    await engine.dispose()


@pytest.fixture
def sessions(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


@pytest_asyncio.fixture
async def db(sessions: async_sessionmaker[AsyncSession]) -> AsyncGenerator[AsyncSession, None]:
    async with sessions() as session:
        yield session
