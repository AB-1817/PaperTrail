"""The durable outbox between PostgreSQL and Qdrant (PAPERTRAIL.md 6.6).

A row is claimed in one transaction, so two workers never take the same one. Failures
are retried with exponential backoff; after `MAX_ATTEMPTS` the row stays `failed`
(dead-lettered) until someone intervenes.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import affected_rows

logger = structlog.get_logger(__name__)

MAX_ATTEMPTS = 5
BACKOFF_BASE_SECONDS = 30
BACKOFF_MAX_SECONDS = 3600
STALE_AFTER_SECONDS = 300

_SOURCES = {"paper": "papers", "chunk": "document_chunks"}


@dataclass(frozen=True)
class QueueItem:
    id: str
    entity_type: str
    entity_id: str
    operation: str
    attempts: int
    created_at: datetime


async def enqueue(
    db: AsyncSession,
    entity_type: str,
    entity_id: uuid.UUID | str,
    operation: str = "upsert",
) -> str:
    """Enqueue an indexing operation inside the caller's transaction."""
    queue_id = str(uuid.uuid4())
    await db.execute(
        text(
            """
            INSERT INTO qdrant_indexing_queue (id, entity_type, entity_id, operation, status)
            VALUES (:id, :type, :eid, :op, 'pending')
            """
        ),
        {"id": queue_id, "type": entity_type, "eid": str(entity_id), "op": operation},
    )
    return queue_id


async def claim(db: AsyncSession, limit: int) -> list[QueueItem]:
    """Take up to `limit` due rows and mark them processing, atomically."""
    rows = await db.execute(
        text(
            """
            WITH picked AS MATERIALIZED (
                SELECT id FROM qdrant_indexing_queue
                WHERE status IN ('pending', 'failed')
                  AND attempts < :max_attempts
                  AND next_attempt_at <= now()
                ORDER BY created_at
                LIMIT :limit
                FOR UPDATE SKIP LOCKED
            )
            UPDATE qdrant_indexing_queue q
            SET status = 'processing', attempts = q.attempts + 1, claimed_at = now()
            FROM picked
            WHERE q.id = picked.id
            RETURNING q.id, q.entity_type, q.entity_id, q.operation, q.attempts, q.created_at
            """
        ),
        {"limit": limit, "max_attempts": MAX_ATTEMPTS},
    )
    items = [
        QueueItem(
            str(row.id),
            row.entity_type,
            str(row.entity_id),
            row.operation,
            row.attempts,
            row.created_at,
        )
        for row in rows
    ]
    await db.commit()
    return sorted(items, key=lambda item: item.created_at)


async def mark_done(db: AsyncSession, ids: list[str], index_version: str) -> None:
    if not ids:
        return
    await db.execute(
        text(
            """
            UPDATE qdrant_indexing_queue
            SET status = 'done', processed_at = now(), index_version = :version,
                last_error = NULL, claimed_at = NULL
            WHERE id = ANY(CAST(:ids AS uuid[])) AND status = 'processing'
            """
        ),
        {"ids": ids, "version": index_version},
    )
    await db.commit()


async def mark_failed(db: AsyncSession, items: list[QueueItem], error: str) -> None:
    if not items:
        return
    await db.execute(
        text(
            """
            UPDATE qdrant_indexing_queue
            SET status = 'failed', last_error = :error, claimed_at = NULL,
                next_attempt_at = now() + make_interval(
                    secs => LEAST(
                        CAST(:cap AS double precision),
                        CAST(:base AS double precision) * power(2, GREATEST(attempts - 1, 0))
                    )
                )
            WHERE id = ANY(CAST(:ids AS uuid[])) AND status = 'processing'
            """
        ),
        {
            "ids": [item.id for item in items],
            "error": error[:1000],
            "base": float(BACKOFF_BASE_SECONDS),
            "cap": float(BACKOFF_MAX_SECONDS),
        },
    )
    await db.commit()
    for item in items:
        if item.attempts >= MAX_ATTEMPTS:
            logger.error(
                "outbox_dead_letter",
                queue_id=item.id,
                entity_type=item.entity_type,
                entity_id=item.entity_id,
                attempts=item.attempts,
                error=error[:300],
            )


async def release_stale(db: AsyncSession) -> int:
    """Return rows abandoned in `processing` (a worker died) to the queue."""
    result = await db.execute(
        text(
            """
            UPDATE qdrant_indexing_queue
            SET status = CASE WHEN attempts >= :max_attempts THEN 'failed' ELSE 'pending' END,
                last_error = COALESCE(last_error, 'processing timed out'),
                claimed_at = NULL, next_attempt_at = now()
            WHERE status = 'processing'
              AND (
                  claimed_at IS NULL
                  OR claimed_at < now() - make_interval(secs => CAST(:age AS double precision))
              )
            """
        ),
        {"max_attempts": MAX_ATTEMPTS, "age": float(STALE_AFTER_SECONDS)},
    )
    await db.commit()
    return affected_rows(result)


async def reconcile(db: AsyncSession, entity_type: str, index_version: str) -> int:
    """Queue every row that is not in the current index and not already waiting."""
    table = _SOURCES[entity_type]
    result = await db.execute(
        # `table` is one of the two constants above.
        text(
            f"""
            INSERT INTO qdrant_indexing_queue (id, entity_type, entity_id, operation, status)
            SELECT gen_random_uuid(), CAST(:type AS text), source.id, 'upsert', 'pending'
            FROM {table} source
            WHERE NOT EXISTS (
                SELECT 1 FROM qdrant_indexing_queue q
                WHERE q.entity_type = CAST(:type AS text) AND q.entity_id = source.id
                  AND (
                      q.status IN ('pending', 'processing', 'failed')
                      OR (q.status = 'done' AND q.operation = 'upsert'
                          AND q.index_version = :version)
                  )
            )
            """  # noqa: S608
        ),
        {"type": entity_type, "version": index_version},
    )
    await db.commit()
    return affected_rows(result)


async def forget_index_version(db: AsyncSession, index_version: str) -> None:
    """The collection was just created, so nothing recorded as written to it is there."""
    await db.execute(
        text(
            "UPDATE qdrant_indexing_queue SET index_version = NULL "
            "WHERE index_version = :version"
        ),
        {"version": index_version},
    )
    await db.commit()


async def dead_letter_count(db: AsyncSession) -> int:
    result = await db.execute(
        text(
            "SELECT count(*) FROM qdrant_indexing_queue "
            "WHERE status = 'failed' AND attempts >= :max_attempts"
        ),
        {"max_attempts": MAX_ATTEMPTS},
    )
    return int(result.scalar_one())
