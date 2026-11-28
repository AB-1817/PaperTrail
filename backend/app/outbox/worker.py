"""Moves queued rows into Qdrant, and keeps the index consistent with PostgreSQL."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Any

import structlog
from qdrant_client import models
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.embeddings.models import ModelProvider, get_model_provider
from app.outbox import indexing_queue as queue
from app.outbox.indexing_queue import QueueItem
from app.search.index import (
    ABSTRACTS,
    CHUNKS,
    DENSE,
    SPARSE,
    IndexUnavailableError,
    VectorIndex,
    get_vector_index,
)
from app.search.service import paper_text

logger = structlog.get_logger(__name__)

COLLECTIONS = {"paper": ABSTRACTS, "chunk": CHUNKS}
BATCH_SIZE = 32
RECONCILE_SECONDS = 24 * 3600
RELEASE_SECONDS = 60
IDLE_PAUSE_SECONDS = 5
ERROR_PAUSE_SECONDS = 15
SCHEMA_PAUSE_SECONDS = 300

_PAPERS = """
    SELECT p.id AS point_id, p.id AS entity_id, p.title, p.abstract, p.doi, p.year,
           p.open_access, p.has_abstract,
           ARRAY(SELECT DISTINCT lower(topic) FROM paper_topics t WHERE t.paper_id = p.id)
               AS topics,
           ARRAY(SELECT a.name FROM paper_authors pa JOIN authors a ON a.id = pa.author_id
                 WHERE pa.paper_id = p.id ORDER BY pa.position) AS author_names,
           ARRAY(SELECT DISTINCT provider FROM paper_sources s WHERE s.paper_id = p.id)
               AS source_providers
    FROM papers p
    WHERE p.id = ANY(CAST(:ids AS uuid[]))
"""

_CHUNKS = """
    SELECT COALESCE(c.qdrant_id, c.id) AS point_id, c.id AS entity_id, c.document_id,
           c.paper_id, c.text, c.page_number, c.section, c.chunk_index,
           p.title AS paper_title, d.access_type, d.user_id AS owner_id
    FROM document_chunks c
    JOIN papers p ON p.id = c.paper_id
    JOIN documents d ON d.id = c.document_id
    WHERE c.id = ANY(CAST(:ids AS uuid[]))
"""

Action = Callable[[AsyncSession, str, list[str]], Awaitable[None]]


def _paper_payload(row: Any) -> dict[str, Any]:
    return {
        "paper_id": str(row.entity_id),
        "doi": row.doi,
        "title": row.title,
        "year": row.year,
        "open_access": row.open_access,
        "topics": list(row.topics),
        "author_names": list(row.author_names),
        "source_providers": list(row.source_providers),
        "has_abstract": row.has_abstract,
    }


def _chunk_payload(row: Any) -> dict[str, Any]:
    return {
        "chunk_id": str(row.entity_id),
        "document_id": str(row.document_id),
        "paper_id": str(row.paper_id),
        "paper_title": row.paper_title,
        "page_number": row.page_number,
        "section": row.section,
        "chunk_index": row.chunk_index,
        "access_type": row.access_type,
        "owner_id": str(row.owner_id) if row.owner_id else None,
    }


class Indexer:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        index: VectorIndex,
        provider: ModelProvider,
    ) -> None:
        self.sessions = sessions
        self.index = index
        self.provider = provider

    def version(self, entity_type: str) -> str:
        return self.index.version(COLLECTIONS[entity_type], self.provider.dense().model_id)

    async def prepare(self) -> bool:
        """Ensure the collections exist. True when one had to be created."""
        created = await self.index.ensure_collections()
        if created:
            async with self.sessions() as db:
                for entity_type, base in COLLECTIONS.items():
                    if base in created:
                        await queue.forget_index_version(db, self.version(entity_type))
        return bool(created)

    async def reconcile(self) -> int:
        queued = 0
        async with self.sessions() as db:
            for entity_type in COLLECTIONS:
                queued += await queue.reconcile(db, entity_type, self.version(entity_type))
        if queued:
            logger.info("outbox_reconciled", queued=queued)
        return queued

    async def release_stale(self) -> int:
        async with self.sessions() as db:
            released = await queue.release_stale(db)
        if released:
            logger.warning("outbox_released_stale_claims", rows=released)
        return released

    async def process_batch(self, limit: int = BATCH_SIZE) -> int:
        """Claim and apply one batch. Returns the number of rows claimed."""
        async with self.sessions() as db:
            claimed = await queue.claim(db, limit)
            # Several rows for one entity are one piece of work; the newest wins.
            grouped: dict[tuple[str, str], list[QueueItem]] = {}
            for item in claimed:
                grouped.setdefault((item.entity_type, item.entity_id), []).append(item)

            completed = 0
            for entity_type in COLLECTIONS:
                work = {key[1]: rows for key, rows in grouped.items() if key[0] == entity_type}
                deletes = {i: r for i, r in work.items() if r[-1].operation == "delete"}
                upserts = {i: r for i, r in work.items() if r[-1].operation == "upsert"}
                completed += await self._apply(db, entity_type, deletes, self._delete)
                completed += await self._apply(db, entity_type, upserts, self._upsert)
            if claimed:
                logger.info("outbox_batch", claimed=len(claimed), completed=completed)
            return len(claimed)

    async def _apply(
        self,
        db: AsyncSession,
        entity_type: str,
        work: dict[str, list[QueueItem]],
        action: Action,
    ) -> int:
        if not work:
            return 0
        try:
            await action(db, entity_type, list(work))
        except Exception as exc:
            await db.rollback()
            if len(work) > 1:
                # Retry one at a time so a single bad row does not fail the others.
                done = 0
                for entity_id, rows in work.items():
                    done += await self._apply(db, entity_type, {entity_id: rows}, action)
                return done
            rows = next(iter(work.values()))
            logger.warning(
                "outbox_item_failed",
                entity_type=entity_type,
                entity_id=rows[0].entity_id,
                attempts=rows[-1].attempts,
                error=str(exc),
            )
            await queue.mark_failed(db, rows, f"{type(exc).__name__}: {exc}")
            return 0
        ids = [item.id for rows in work.values() for item in rows]
        await queue.mark_done(db, ids, self.version(entity_type))
        return len(ids)

    async def _delete(self, db: AsyncSession, entity_type: str, ids: list[str]) -> None:
        await self.index.delete(COLLECTIONS[entity_type], ids)

    async def _upsert(self, db: AsyncSession, entity_type: str, ids: list[str]) -> None:
        is_paper = entity_type == "paper"
        result = await db.execute(text(_PAPERS if is_paper else _CHUNKS), {"ids": ids})
        rows = result.fetchall()
        await db.commit()
        # A row deleted since it was queued must not stay in the index.
        found = {str(row.entity_id) for row in rows}
        await self.index.delete(COLLECTIONS[entity_type], [i for i in ids if i not in found])
        if not rows:
            return

        texts = [paper_text(r.title, r.abstract) if is_paper else r.text for r in rows]
        dense = await asyncio.to_thread(lambda: self.provider.dense().documents(texts))
        sparse = await asyncio.to_thread(lambda: self.provider.sparse().documents(texts))
        payload = _paper_payload if is_paper else _chunk_payload
        points = [
            models.PointStruct(
                id=str(row.point_id),
                vector={
                    DENSE: vector,
                    SPARSE: models.SparseVector(indices=terms.indices, values=terms.values),
                },
                payload=payload(row),
            )
            for row, vector, terms in zip(rows, dense, sparse, strict=True)
        ]
        await self.index.upsert(COLLECTIONS[entity_type], points)
        if not is_paper:
            await db.execute(
                text(
                    "UPDATE document_chunks SET qdrant_id = id "
                    "WHERE id = ANY(CAST(:ids AS uuid[])) AND qdrant_id IS NULL"
                ),
                {"ids": list(found)},
            )
            await db.commit()


async def queue_ready(sessions: async_sessionmaker[AsyncSession]) -> bool:
    """Whether the migration that adds claims and index versions has been applied."""
    async with sessions() as db:
        row = await db.execute(
            text(
                "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = 'qdrant_indexing_queue' "
                "AND column_name = 'index_version')"
            )
        )
        return bool(row.scalar())


async def outbox_worker_loop() -> None:
    """Background polling loop for durable outbox processing."""
    from app.core.db import AsyncSessionLocal

    indexer = Indexer(AsyncSessionLocal, get_vector_index(), get_model_provider())
    logger.info("outbox_worker_loop_started")
    next_reconcile = next_release = 0.0
    schema_checked = index_down = False
    while True:
        try:
            if not schema_checked:
                if not await queue_ready(AsyncSessionLocal):
                    logger.error(
                        "outbox_waiting_for_migrations",
                        missing="20261128000004_outbox_retries_and_index.sql",
                    )
                    await asyncio.sleep(SCHEMA_PAUSE_SECONDS)
                    continue
                schema_checked = True
            # Before claiming, so an unreachable index does not use up attempts.
            created = await indexer.prepare()
            if index_down:
                logger.info("outbox_index_recovered")
                index_down = False
            now = time.monotonic()
            if now >= next_release:
                await indexer.release_stale()
                next_release = now + RELEASE_SECONDS
            if created or now >= next_reconcile:
                await indexer.reconcile()
                next_reconcile = now + RECONCILE_SECONDS
            if not await indexer.process_batch():
                await asyncio.sleep(IDLE_PAUSE_SECONDS)
        except asyncio.CancelledError:
            raise
        except IndexUnavailableError as exc:
            if not index_down:
                logger.warning("outbox_index_unavailable", error=str(exc))
                index_down = True
            await asyncio.sleep(ERROR_PAUSE_SECONDS)
        except Exception as exc:
            logger.error("outbox_worker_error", error=str(exc))
            await asyncio.sleep(ERROR_PAUSE_SECONDS)
