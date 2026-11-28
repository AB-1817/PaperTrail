"""The outbox: claiming, retrying, releasing, reconciling and deleting."""

from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from structlog.testing import capture_logs

from app.embeddings.models import DenseEncoder, HashDense
from app.ingestion.persist import persist_batch
from app.outbox import indexing_queue as queue
from app.outbox.worker import Indexer
from app.search.index import (
    ABSTRACTS,
    CHUNKS,
    IndexUnavailableError,
    VectorIndex,
    create_client,
)
from tests.integration.factories import count, paper
from tests.integration.search_support import Sessions, StubModelProvider, build_index


class PoisonedDense(HashDense):
    """Fails on any text containing "poison"."""

    def documents(self, texts: list[str]) -> list[list[float]]:
        if any("poison" in t for t in texts):
            raise RuntimeError("cannot encode this text")
        return super().documents(texts)


class PoisonedProvider(StubModelProvider):
    def dense(self) -> DenseEncoder:
        return PoisonedDense(768)


async def store(db: AsyncSession, number: int) -> list[str]:
    outcome = await persist_batch(
        db, [paper(f"W{n}", title=f"Paper number {n}") for n in range(number)]
    )
    return [result.paper_id for _, result in outcome.stored]


async def statuses(db: AsyncSession) -> dict[str, int]:
    rows = await db.execute(
        text("SELECT status, count(*) FROM qdrant_indexing_queue GROUP BY status")
    )
    result = {str(row[0]): int(row[1]) for row in rows}
    await db.commit()
    return result


async def test_processing_indexes_each_paper_once(
    db: AsyncSession, index: VectorIndex, indexer: Indexer
) -> None:
    ids = await store(db, 3)
    await build_index(indexer)

    # Queuing a paper again rewrites its point instead of adding one.
    await queue.enqueue(db, "paper", ids[0])
    await queue.enqueue(db, "paper", ids[0])
    await db.commit()
    await build_index(indexer)

    assert await index.count(ABSTRACTS) == 3
    assert await statuses(db) == {"done": 5}
    versions = await db.execute(text("SELECT DISTINCT index_version FROM qdrant_indexing_queue"))
    assert versions.scalars().all() == [indexer.version("paper")]
    point = await index.client.retrieve(index.collection(ABSTRACTS), [ids[0]], with_vectors=True)
    assert point[0].payload is not None and point[0].payload["source_providers"] == ["openalex"]
    assert isinstance(point[0].vector, dict) and set(point[0].vector) == {"dense", "bm25"}


async def test_two_workers_never_claim_the_same_row(sessions: Sessions, db: AsyncSession) -> None:
    await store(db, 20)

    async def claim() -> list[str]:
        async with sessions() as session:
            return [item.id for item in await queue.claim(session, 10)]

    first, second = await asyncio.gather(claim(), claim())

    assert len(first) == len(second) == 10
    assert not set(first) & set(second)


async def test_claim_skips_rows_another_transaction_holds(
    sessions: Sessions, db: AsyncSession
) -> None:
    await store(db, 3)

    async with sessions() as holder:
        held = await holder.execute(
            text("SELECT id FROM qdrant_indexing_queue ORDER BY created_at LIMIT 1 " "FOR UPDATE")
        )
        locked = str(held.scalar_one())
        claimed = await queue.claim(db, 10)
        await holder.rollback()

    assert len(claimed) == 2
    assert locked not in {item.id for item in claimed}


async def test_one_bad_row_fails_alone_backs_off_and_is_dead_lettered(
    db: AsyncSession, sessions: Sessions, index: VectorIndex
) -> None:
    await persist_batch(db, [paper("W1", title="Good paper"), paper("W2", title="poison paper")])
    worker = Indexer(sessions, index, PoisonedProvider())
    await worker.prepare()

    await worker.process_batch()

    assert await statuses(db) == {"done": 1, "failed": 1}
    assert await index.count(ABSTRACTS) == 1
    row_query = text(
        "SELECT attempts, last_error, EXTRACT(EPOCH FROM next_attempt_at - now()) AS wait "
        "FROM qdrant_indexing_queue WHERE status = 'failed'"
    )
    delays = []
    with capture_logs() as logs:
        for attempt in range(1, queue.MAX_ATTEMPTS + 1):
            row = (await db.execute(row_query)).one()
            assert row.attempts == attempt and "cannot encode" in row.last_error
            delays.append(float(row.wait))
            # Not due yet, so nothing is claimed.
            assert await worker.process_batch() == 0
            await db.execute(text("UPDATE qdrant_indexing_queue SET next_attempt_at = now()"))
            await db.commit()
            claimed = await worker.process_batch()
            assert claimed == (1 if attempt < queue.MAX_ATTEMPTS else 0)

    assert delays == sorted(delays) and delays[0] <= 30 < delays[1] <= 60
    assert await queue.dead_letter_count(db) == 1
    assert [e["event"] for e in logs].count("outbox_dead_letter") == 1
    # A dead-lettered paper is not queued again by reconciliation.
    assert await worker.reconcile() == 0


async def test_an_unreachable_index_uses_up_no_attempts(
    db: AsyncSession, sessions: Sessions, index: VectorIndex
) -> None:
    await store(db, 2)
    settings = index.settings.model_copy(update={"qdrant_url": "http://127.0.0.1:1"})
    client = create_client(settings)
    worker = Indexer(sessions, VectorIndex(client, settings), StubModelProvider(settings))

    with pytest.raises(IndexUnavailableError):
        await worker.prepare()
    await client.close()

    total = await db.execute(text("SELECT sum(attempts) FROM qdrant_indexing_queue"))
    assert total.scalar_one() == 0


async def test_abandoned_claims_are_released_after_five_minutes(
    db: AsyncSession, indexer: Indexer
) -> None:
    await store(db, 3)
    old, recent, spent = [item.id for item in await queue.claim(db, 3)]
    age = text(
        "UPDATE qdrant_indexing_queue SET claimed_at = now() - make_interval(mins => :mins), "
        "attempts = :attempts WHERE id = :id"
    )
    await db.execute(age, {"id": old, "mins": 6, "attempts": 1})
    await db.execute(age, {"id": recent, "mins": 1, "attempts": 1})
    await db.execute(age, {"id": spent, "mins": 6, "attempts": queue.MAX_ATTEMPTS})
    await db.commit()

    assert await indexer.release_stale() == 2

    rows = await db.execute(text("SELECT id, status FROM qdrant_indexing_queue"))
    assert {str(r.id): r.status for r in rows} == {
        old: "pending",
        recent: "processing",
        spent: "failed",
    }


async def test_reconciliation_queues_what_the_index_is_missing(
    db: AsyncSession, index: VectorIndex, indexer: Indexer
) -> None:
    await store(db, 2)
    # A paper whose queue row was lost.
    await db.execute(text("DELETE FROM qdrant_indexing_queue"))
    await db.commit()
    await indexer.prepare()

    assert await indexer.reconcile() == 2
    assert await indexer.reconcile() == 0, "already queued"
    await build_index(indexer)
    assert await indexer.reconcile() == 0, "already indexed"


async def test_a_lost_collection_is_rebuilt_from_the_database(
    db: AsyncSession, index: VectorIndex, indexer: Indexer
) -> None:
    await store(db, 2)
    await build_index(indexer)
    await index.client.delete_collection(index.collection(ABSTRACTS))

    assert await indexer.prepare() is True
    assert await indexer.reconcile() == 2
    await build_index(indexer)

    assert await index.count(ABSTRACTS) == 2


async def test_a_new_provider_record_queues_the_paper_again(db: AsyncSession) -> None:
    await persist_batch(db, [paper("W1", doi="10.1/x")])
    await persist_batch(db, [paper("W1", doi="10.1/x")])
    assert await count(db, "qdrant_indexing_queue") == 1

    await persist_batch(db, [paper("S1", "semantic_scholar", doi="10.1/x")])

    assert await count(db, "qdrant_indexing_queue") == 2


async def test_chunks_go_to_their_collection_and_leave_with_the_document(
    db: AsyncSession, index: VectorIndex, indexer: Indexer
) -> None:
    paper_id = (await store(db, 1))[0]
    document_id, chunk_id = str(uuid.uuid4()), str(uuid.uuid4())
    await db.execute(
        text(
            "INSERT INTO documents (id, paper_id, source_url, access_type) "
            "VALUES (:id, :paper, 'https://arxiv.org/pdf/1', 'arxiv_oa')"
        ),
        {"id": document_id, "paper": paper_id},
    )
    await db.execute(
        text(
            "INSERT INTO document_chunks (id, document_id, paper_id, chunk_index, text, "
            "page_number, section) VALUES (:id, :doc, :paper, 0, 'Chunk text', 2, 'Methods')"
        ),
        {"id": chunk_id, "doc": document_id, "paper": paper_id},
    )
    await queue.enqueue(db, "chunk", chunk_id)
    await db.commit()

    await build_index(indexer)

    assert (await index.count(ABSTRACTS), await index.count(CHUNKS)) == (1, 1)
    point = (await index.client.retrieve(index.collection(CHUNKS), [chunk_id]))[0]
    assert point.payload == {
        "chunk_id": chunk_id,
        "document_id": document_id,
        "paper_id": paper_id,
        "paper_title": "Paper number 0",
        "page_number": 2,
        "section": "Methods",
        "chunk_index": 0,
        "access_type": "arxiv_oa",
        "owner_id": None,
    }
    stored = await db.execute(text("SELECT qdrant_id FROM document_chunks"))
    assert str(stored.scalar_one()) == chunk_id

    await db.execute(text("DELETE FROM documents WHERE id = :id"), {"id": document_id})
    await db.commit()
    await build_index(indexer)

    assert (await index.count(ABSTRACTS), await index.count(CHUNKS)) == (1, 0)
