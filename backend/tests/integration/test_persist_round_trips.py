"""The database may be far away, so the number of statements per paper must stay small."""

from __future__ import annotations

from typing import Any

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.ingestion.persist import persist_batch
from tests.integration.factories import author, count, paper


async def _statements(engine: AsyncEngine, db: AsyncSession, authors: int) -> int:
    sent: list[str] = []

    def record(connection: Any, cursor: Any, statement: str, *rest: Any) -> None:
        sent.append(statement)

    people = [author(f"Person {authors}-{n}", position=n) for n in range(1, authors + 1)]
    record_ = paper(
        f"W{authors}", title=f"Paper with {authors} authors", authors=people, reference_ids=["W0"]
    )
    event.listen(engine.sync_engine, "before_cursor_execute", record)
    try:
        outcome = await persist_batch(db, [record_])
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record)
    assert outcome.errors == []
    return len(sent)


async def test_statement_count_does_not_grow_with_the_author_list(
    engine: AsyncEngine, db: AsyncSession
) -> None:
    few = await _statements(engine, db, 1)
    many = await _statements(engine, db, 200)

    assert few == many
    assert many <= 8
    assert await count(db, "paper_authors") == 201


async def test_batched_authors_keep_their_order_and_share_known_orcids(db: AsyncSession) -> None:
    ada = "0000-0002-1825-0097"
    await persist_batch(db, [paper("W1", authors=[author("Ada Lovelace", orcid=ada)])])

    outcome = await persist_batch(
        db,
        [
            paper(
                "W2",
                title="Second paper",
                authors=[
                    author("Grace Hopper", 1),
                    author("A. Lovelace", 2, orcid=ada),
                    author("Alan Turing", 3, orcid="0000-0001-5109-3700"),
                    # The same ORCID listed twice is one authorship.
                    author("Ada L.", 4, orcid=ada),
                    author("Zoran Lončarić", 5),
                ],
            )
        ],
    )

    assert outcome.errors == []
    rows = await db.execute(
        text(
            """
            SELECT pa.position, a.name FROM paper_authors pa
            JOIN authors a ON a.id = pa.author_id
            WHERE pa.paper_id = :id ORDER BY pa.position
            """
        ),
        {"id": outcome.stored[0][1].paper_id},
    )
    assert [tuple(row) for row in rows] == [
        (1, "Grace Hopper"),
        (2, "Ada Lovelace"),
        (3, "Alan Turing"),
        (5, "Zoran Lončarić"),
    ]
    assert await count(db, "authors") == 4
