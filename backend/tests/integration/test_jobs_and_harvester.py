from __future__ import annotations

import uuid
from datetime import date
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.ingestion import orchestrator
from app.ingestion.harvester import Harvester
from app.providers.base import BudgetExhaustedError, NormalizedPaper, ProviderError
from tests.integration.factories import count, paper

Sessions = async_sessionmaker[AsyncSession]


class FakeProvider:
    """Serves numbered pages of distinct test papers; every work cites two shared works."""

    def __init__(self, name: str, pages: int = 10, failure: Exception | None = None) -> None:
        self.name, self.pages, self.failure = name, pages, failure
        self.calls: list[dict[str, Any]] = []

    def _page(self, topic: str, page: int, size: int) -> list[NormalizedPaper]:
        if self.failure:
            raise self.failure
        if page > self.pages:
            return []
        return [
            paper(
                key,
                self.name,
                title=f"Test paper {key}",
                reference_ids=(
                    ["https://openalex.org/W900", "https://openalex.org/W901"]
                    if self.name == "openalex"
                    else []
                ),
            )
            for key in (f"{self.name}-{topic}-{page}-{n}" for n in range(size))
        ]


class FakeOpenAlex(FakeProvider):
    async def search(
        self,
        query: str,
        limit: int = 20,
        *,
        page: int = 1,
        published_since: date | None = None,
        ttl_seconds: int = 0,
    ) -> list[NormalizedPaper]:
        self.calls.append({"page": page, "since": published_since})
        return self._page(query, page, limit)

    async def dois_for_ids(self, ids: list[str]) -> dict[str, str | None]:
        return {i: f"10.9/{i.rsplit('/', 1)[-1].lower()}" for i in ids}

    async def works_by_ids(self, ids: list[str]) -> list[NormalizedPaper]:
        return [paper(i, title=f"Referenced {i}", doi=None) for i in ids]


class FakeArXiv(FakeProvider):
    async def search(
        self,
        query: str,
        limit: int = 20,
        *,
        start: int = 0,
        newest_first: bool = False,
        phrase: bool = False,
        ttl_seconds: int = 0,
    ) -> list[NormalizedPaper]:
        self.calls.append({"start": start, "newest_first": newest_first})
        return self._page(query, start // limit + 1, limit)


class NoUnpaywall:
    def configured(self) -> bool:
        return False


def harvester(
    engine: AsyncEngine,
    openalex: FakeOpenAlex,
    arxiv: FakeArXiv,
    **overrides: Any,
) -> Harvester:
    settings = get_settings().model_copy(
        update={
            "harvest_topics": "graphs,retrieval",
            "harvest_min_papers": 10,
            "harvest_max_papers": 1000,
            "harvest_page_size": 3,
            "harvest_reference_expansion": 10,
            **overrides,
        }
    )
    return Harvester(
        engine,
        settings=settings,
        openalex=openalex,  # type: ignore[arg-type]
        arxiv=arxiv,  # type: ignore[arg-type]
        unpaywall=NoUnpaywall(),  # type: ignore[arg-type]
    )


async def test_bootstrap_fills_the_library_links_citations_and_records_jobs(
    engine: AsyncEngine, db: AsyncSession
) -> None:
    openalex, arxiv = FakeOpenAlex("openalex"), FakeArXiv("arxiv")

    report = await harvester(engine, openalex, arxiv).run_cycle()

    assert report is not None and report.mode == "bootstrap" and report.errors == []
    assert report.papers_total >= 10
    assert await count(db, "ingestion_jobs") == report.pages
    # Both shared works were fetched through reference expansion and linked.
    unresolved = await db.execute(
        text("SELECT count(*) FROM paper_references WHERE cited_paper_id IS NULL")
    )
    assert unresolved.scalar_one() == 0
    assert report.references_linked > 0


async def test_restart_resumes_from_checkpoints_without_duplicates(
    engine: AsyncEngine, db: AsyncSession
) -> None:
    first = await harvester(
        engine, FakeOpenAlex("openalex"), FakeArXiv("arxiv"), harvest_min_papers=6
    ).run_cycle()
    openalex, arxiv = FakeOpenAlex("openalex"), FakeArXiv("arxiv")

    second = await harvester(engine, openalex, arxiv, harvest_min_papers=18).run_cycle()

    assert first is not None and second is not None
    assert second.papers_total > first.papers_total
    assert second.updated == 0, "already harvested pages must not be fetched again"
    duplicates = await db.execute(
        text("SELECT count(*) FROM (SELECT title FROM papers GROUP BY title HAVING count(*) > 1) d")
    )
    assert duplicates.scalar_one() == 0


async def test_after_bootstrap_only_due_topics_are_refreshed_newest_first(
    engine: AsyncEngine,
) -> None:
    openalex, arxiv = FakeOpenAlex("openalex"), FakeArXiv("arxiv")
    worker = harvester(engine, openalex, arxiv, harvest_min_papers=1)
    await worker.run_cycle()
    openalex.calls.clear()
    arxiv.calls.clear()

    refresh = await worker.run_cycle()
    idle = await worker.run_cycle()

    assert refresh is not None and refresh.mode == "refresh"
    assert all(call["since"] is not None for call in openalex.calls)
    assert all(call["newest_first"] for call in arxiv.calls)
    assert idle is not None and idle.mode == "idle" and idle.pages == 0


async def test_spent_budget_pauses_that_provider_only(engine: AsyncEngine) -> None:
    openalex = FakeOpenAlex("openalex", failure=BudgetExhaustedError("openalex", 3600))
    arxiv = FakeArXiv("arxiv")
    worker = harvester(engine, openalex, arxiv)

    first = await worker.run_cycle()
    calls_after_first = len(openalex.calls)
    await worker.run_cycle()

    assert first is not None and first.inserted > 0
    assert calls_after_first == 1 and len(openalex.calls) == 1


async def test_failed_page_is_recorded_and_retried(engine: AsyncEngine, db: AsyncSession) -> None:
    openalex = FakeOpenAlex("openalex", failure=ProviderError("openalex", "HTTP 500", 500))
    worker = harvester(engine, openalex, FakeArXiv("arxiv", pages=0))

    report = await worker.run_cycle()

    assert report is not None and report.errors
    failed = await db.execute(
        text("SELECT count(*) FROM ingestion_jobs WHERE status = 'failed' AND provider='openalex'")
    )
    assert failed.scalar_one() > 0
    page = await db.execute(
        text("SELECT max(next_page) FROM harvest_state WHERE provider = 'openalex'")
    )
    assert page.scalar_one() == 1


async def test_only_one_harvester_runs_at_a_time(engine: AsyncEngine) -> None:
    worker = harvester(engine, FakeOpenAlex("openalex"), FakeArXiv("arxiv"))
    async with engine.connect() as other:
        await other.execute(
            text("SELECT pg_advisory_lock(hashtextextended('papertrail:harvester', 0))")
        )

        assert await worker.run_cycle() is None


async def run_job(db: AsyncSession, provider: FakeOpenAlex) -> Any:
    job_id = str(uuid.uuid4())
    await db.execute(
        text(
            "INSERT INTO ingestion_jobs (id, provider, status) VALUES (:id, 'openalex', 'pending')"
        ),
        {"id": job_id},
    )
    await db.commit()
    await orchestrator.run_ingestion(job_id, "openalex", "graphs", 3)
    row = await db.execute(
        text(
            "SELECT status, papers_found, papers_inserted, papers_updated, started_at, "
            "completed_at FROM ingestion_jobs WHERE id = :id"
        ),
        {"id": job_id},
    )
    return row.one()


async def test_ingestion_job_completes_and_a_rerun_inserts_nothing(
    sessions: Sessions, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = FakeOpenAlex("openalex")
    monkeypatch.setattr(orchestrator, "AsyncSessionLocal", sessions)
    monkeypatch.setattr(orchestrator, "get_adapter", lambda name: provider)

    first = await run_job(db, provider)
    second = await run_job(db, provider)

    assert (first.status, first.papers_found, first.papers_inserted) == ("completed", 3, 3)
    assert (second.status, second.papers_inserted, second.papers_updated) == ("completed", 0, 3)
    assert first.started_at and first.completed_at
    assert await count(db, "papers") == 3


async def test_ingestion_job_with_failing_provider_ends_failed(
    sessions: Sessions, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = FakeOpenAlex("openalex", failure=ProviderError("openalex", "HTTP 500", 500))
    monkeypatch.setattr(orchestrator, "AsyncSessionLocal", sessions)
    monkeypatch.setattr(orchestrator, "get_adapter", lambda name: provider)

    job = await run_job(db, provider)

    assert job.status == "failed" and job.completed_at
