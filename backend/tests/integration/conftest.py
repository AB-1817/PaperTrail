"""A disposable PostgreSQL with every migration applied from an empty database."""

from __future__ import annotations

import asyncio
import os
import time
import uuid
from collections.abc import AsyncGenerator, Iterator
from pathlib import Path

import asyncpg
import httpx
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
from testcontainers.core.container import DockerContainer
from testcontainers.postgres import PostgresContainer

from app.core.config import get_settings
from app.outbox.worker import Indexer
from app.search.index import VectorIndex, create_client
from tests.integration.search_support import StubModelProvider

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
                "qdrant_indexing_queue, ingestion_jobs, harvest_state, documents, "
                "evaluation_datasets, retrieval_experiments, rag_traces, literature_reviews, "
                "recommendation_runs, recommendation_events, saved_papers, "
                "rag_human_judgments, collections, tags CASCADE"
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


@pytest.fixture(scope="session")
def qdrant_url() -> Iterator[str]:
    try:
        container = DockerContainer("qdrant/qdrant:v1.12.6").with_exposed_ports(6333)
        container.start()
    except Exception as exc:
        # CI must never pass by skipping; a laptop without Docker may.
        if os.environ.get("CI"):
            raise
        pytest.skip(f"Docker is not available for integration tests: {exc}")
    try:
        url = f"http://{container.get_container_host_ip()}:{container.get_exposed_port(6333)}"
        deadline = time.monotonic() + 60
        while True:
            try:
                if httpx.get(f"{url}/healthz", timeout=2).status_code == 200:
                    break
            except httpx.HTTPError:
                if time.monotonic() > deadline:
                    raise
            time.sleep(0.5)
        yield url
    finally:
        container.stop()


@pytest.fixture(scope="session")
def provider() -> StubModelProvider:
    return StubModelProvider(get_settings())


@pytest_asyncio.fixture
async def index(qdrant_url: str) -> AsyncGenerator[VectorIndex, None]:
    """An index with its own collections, removed afterwards."""
    settings = get_settings().model_copy(
        update={
            "qdrant_url": qdrant_url,
            "qdrant_collection_prefix": f"test_{uuid.uuid4().hex[:8]}_",
        }
    )
    client = create_client(settings)
    yield VectorIndex(client, settings)
    for collection in (await client.get_collections()).collections:
        if collection.name.startswith(settings.qdrant_collection_prefix):
            await client.delete_collection(collection.name)
    await client.close()


@pytest.fixture
def indexer(
    sessions: async_sessionmaker[AsyncSession], index: VectorIndex, provider: StubModelProvider
) -> Indexer:
    return Indexer(sessions, index, provider)
