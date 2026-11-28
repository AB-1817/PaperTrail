from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ingestion import live_fetch
from app.ingestion.normalizer import normalize_title
from app.ingestion.persist import persist_batch, persist_paper
from app.ingestion.references import resolve_cited_papers
from app.providers.arxiv import ArXivAdapter
from app.providers.openalex import OpenAlexAdapter
from tests.integration.factories import author, count, paper

Sessions = async_sessionmaker[AsyncSession]


async def test_ingesting_the_same_paper_twice_adds_nothing(db: AsyncSession) -> None:
    record = paper(reference_ids=["https://openalex.org/W9"], reference_dois=["10.1/cited"])

    first = await persist_batch(db, [record])
    second = await persist_batch(db, [record])

    assert first.inserted == 1 and second.inserted == 0 and second.updated == 1
    assert second.stored[0][1].paper_id == first.stored[0][1].paper_id
    for table, expected in [
        ("papers", 1),
        ("paper_sources", 1),
        ("authors", 1),
        ("paper_authors", 1),
        ("paper_topics", 1),
        ("paper_references", 2),
        ("qdrant_indexing_queue", 1),
    ]:
        assert await count(db, table) == expected, table


async def test_arxiv_paper_without_doi_found_twice_is_one_row(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    preprint = paper("2401.00001", "arxiv")

    async def arxiv_results(self: object, query: str, limit: int = 20) -> list[object]:
        return [preprint]

    async def nothing(self: object, query: str, limit: int = 20) -> list[object]:
        return []

    monkeypatch.setattr(ArXivAdapter, "search", arxiv_results)
    monkeypatch.setattr(OpenAlexAdapter, "search", nothing)

    first = await live_fetch.live_search_and_store(db, "attention")
    second = await live_fetch.live_search_and_store(db, "attention")

    assert first.rows[0]["id"] == second.rows[0]["id"]
    assert await count(db, "papers") == 1


async def test_results_that_cannot_be_stored_are_not_returned(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def untitled(self: object, query: str, limit: int = 20) -> list[object]:
        return [paper("2401.00002", "arxiv", title="   ")]

    async def failing(self: object, query: str, limit: int = 20) -> list[object]:
        raise RuntimeError("provider down")

    monkeypatch.setattr(ArXivAdapter, "search", untitled)
    monkeypatch.setattr(OpenAlexAdapter, "search", failing)

    outcome = await live_fetch.live_search_and_store(db, "attention")

    assert outcome.rows == []
    assert outcome.persist_failures == 1
    assert "openalex" in outcome.provider_errors


async def test_match_by_doi_ignores_case_and_prefix(db: AsyncSession) -> None:
    await persist_batch(db, [paper("W1", doi="10.1/ABC")])

    result = await persist_paper(
        db, paper("S1", "semantic_scholar", doi="https://doi.org/10.1/abc", title="Other title")
    )

    assert (result.created, result.matched_by) == (False, "doi")


async def test_preprint_merges_with_published_version_by_title_author_year(
    db: AsyncSession,
) -> None:
    await persist_batch(db, [paper("2401.00001", "arxiv", abstract=None, venue="arXiv")])

    result = await persist_paper(
        db,
        paper(
            "W2",
            doi="10.1/published",
            title="Attention mechanisms — a study",
            venue="Journal",
            abstract="Now with an abstract.",
        ),
    )
    await db.commit()

    assert (result.created, result.matched_by) == (False, "title_author_year")
    row = (await db.execute(text("SELECT doi, venue, abstract FROM papers"))).one()
    # Empty fields are filled; existing values are never overwritten.
    assert tuple(row) == ("10.1/published", "arXiv", "Now with an abstract.")
    assert await count(db, "paper_sources") == 2
    # Queued once for the new paper and once because it gained an abstract.
    assert await count(db, "qdrant_indexing_queue") == 2


async def test_match_by_provider_id_survives_a_changed_title(db: AsyncSession) -> None:
    await persist_batch(db, [paper("W1")])

    result = await persist_paper(db, paper("W1", title="Renamed", authors=[]))

    assert (result.created, result.matched_by) == (False, "provider_id")


async def test_different_first_author_is_a_different_paper(db: AsyncSession) -> None:
    await persist_batch(db, [paper("W1")])
    await persist_batch(db, [paper("W2", authors=[author("Grace Hopper")])])

    assert await count(db, "papers") == 2


async def test_shared_orcid_author_is_stored_once_and_linked_to_both(db: AsyncSession) -> None:
    ada = author("Ada Lovelace", orcid="0000-0002-1825-0097")

    outcome = await persist_batch(
        db, [paper("W1", authors=[ada]), paper("W2", title="Second paper", authors=[ada])]
    )

    assert outcome.errors == []
    assert await count(db, "authors") == 1
    assert await count(db, "paper_authors") == 2


async def test_concurrent_writers_create_one_paper(sessions: Sessions) -> None:
    async def write() -> None:
        async with sessions() as session:
            await persist_paper(session, paper("2401.00009", "arxiv"))
            await session.commit()

    await asyncio.gather(*(write() for _ in range(5)))

    async with sessions() as session:
        assert await count(session, "papers") == 1


async def test_one_bad_record_does_not_lose_the_others(db: AsyncSession) -> None:
    outcome = await persist_batch(db, [paper("W1"), paper("", title="No id"), paper("W3", year=1)])

    # The third record only has an impossible year, which is stored as unknown.
    assert len(outcome.errors) == 1
    assert await count(db, "papers") >= 1


async def test_unknown_reference_keeps_its_doi_until_the_work_is_ingested(
    db: AsyncSession,
) -> None:
    await persist_batch(db, [paper("W1", reference_dois=["10.1/later"])])
    row = (
        await db.execute(text("SELECT cited_paper_id, doi_fallback FROM paper_references"))
    ).one()
    assert tuple(row) == (None, "10.1/later")

    later = await persist_batch(db, [paper("W2", title="Cited work", doi="10.1/later")])
    linked = await resolve_cited_papers(db)

    assert linked == 1
    target = await db.execute(text("SELECT cited_paper_id FROM paper_references"))
    assert str(target.scalar_one()) == later.stored[0][1].paper_id


async def test_reference_by_provider_id_is_linked(db: AsyncSession) -> None:
    await persist_batch(
        db,
        [
            paper("https://openalex.org/W1", reference_ids=["https://openalex.org/W2"]),
            paper("https://openalex.org/W2", title="Cited work"),
        ],
    )

    assert await resolve_cited_papers(db) == 1


@pytest.mark.parametrize(
    "title",
    [
        "Attention Is All You Need",
        "  BERT:   Pre-training of Deep Bidirectional Transformers  ",
        "Éléments — d'analyse (2nd ed.)",
        "Line\nbreak\tand tab",
        "GPT-4 Technical Report!!!",
        "深度学习",
    ],
)
async def test_sql_and_python_title_normalization_agree(db: AsyncSession, title: str) -> None:
    result = await db.execute(text("SELECT public.normalize_title(:title)"), {"title": title})

    assert result.scalar_one() == normalize_title(title)
