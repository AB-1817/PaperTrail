"""Fills the library automatically.

Bootstrap: page through the configured topics on OpenAlex and arXiv until the library
holds `harvest_min_papers`. Afterwards: fetch the newest publications per topic once
per `harvest_interval_hours`. Progress lives in `harvest_state`, every page is recorded
in `ingestion_jobs`, and a database advisory lock keeps one harvester active.
"""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.config import Settings, get_settings
from app.ingestion.enrichment import enrich_open_access
from app.ingestion.job_tracker import final_status
from app.ingestion.persist import persist_batch
from app.ingestion.references import (
    expand_references,
    fill_reference_dois,
    resolve_cited_papers,
)
from app.providers.arxiv import ArXivAdapter
from app.providers.base import BudgetExhaustedError, NormalizedPaper, ProviderError
from app.providers.openalex import OpenAlexAdapter
from app.providers.unpaywall import UnpaywallAdapter

logger = structlog.get_logger(__name__)

PROVIDERS = ("openalex", "arxiv")
_LOCK_KEY = "papertrail:harvester"
# OpenAlex page-number paging stops at 10,000 results.
_OPENALEX_RESULT_CEILING = 10_000
_REFRESH_OVERLAP = timedelta(days=7)
_FIRST_REFRESH_WINDOW = timedelta(days=30)
_REFERENCE_DOI_BATCH = 1000
_UNPAYWALL_BATCH = 100
_MAX_PROVIDER_FAILURES = 3

BOOTSTRAP_PAUSE_SECONDS = 10
IDLE_PAUSE_SECONDS = 600
ERROR_PAUSE_SECONDS = 60
SCHEMA_PAUSE_SECONDS = 300


@dataclass
class TopicState:
    provider: str
    topic: str
    next_page: int
    exhausted: bool
    refreshed_at: datetime | None


@dataclass
class CycleReport:
    mode: str = "idle"  # "bootstrap", "refresh" or "idle"
    pages: int = 0
    inserted: int = 0
    updated: int = 0
    references_linked: int = 0
    papers_total: int = 0
    errors: list[str] = field(default_factory=list)


class Harvester:
    def __init__(
        self,
        engine: AsyncEngine,
        settings: Settings | None = None,
        openalex: OpenAlexAdapter | None = None,
        arxiv: ArXivAdapter | None = None,
        unpaywall: UnpaywallAdapter | None = None,
    ) -> None:
        self.engine = engine
        self.sessions = async_sessionmaker(engine, expire_on_commit=False)
        self.settings = settings or get_settings()
        self.openalex = openalex or OpenAlexAdapter()
        self.arxiv = arxiv or ArXivAdapter()
        self.unpaywall = unpaywall or UnpaywallAdapter()
        self._paused_until: dict[str, float] = {}

    async def schema_ready(self) -> bool:
        async with self.sessions() as db:
            row = await db.execute(text("SELECT to_regclass('public.harvest_state')"))
            return row.scalar() is not None

    async def run_cycle(self) -> CycleReport | None:
        """One round of work, or None when another process is already harvesting."""
        async with self.engine.connect() as connection:
            lock = await connection.execution_options(isolation_level="AUTOCOMMIT")
            params = {"key": _LOCK_KEY}
            acquired = await lock.execute(
                text("SELECT pg_try_advisory_lock(hashtextextended(:key, 0))"), params
            )
            if not acquired.scalar():
                return None
            try:
                # One connection for the whole cycle: returning it to the pool after
                # every paper would cost extra round trips to a remote database.
                async with self.engine.connect() as work, self.sessions(bind=work) as db:
                    return await self._cycle(db)
            finally:
                await lock.execute(
                    text("SELECT pg_advisory_unlock(hashtextextended(:key, 0))"), params
                )

    async def _count_papers(self, db: AsyncSession) -> int:
        return int((await db.execute(text("SELECT count(*) FROM papers"))).scalar_one())

    async def _states(self, db: AsyncSession) -> list[TopicState]:
        topics = self.settings.harvest_topics_list
        if not topics:
            return []
        await db.execute(
            text(
                """
                INSERT INTO harvest_state (provider, topic) VALUES (:provider, :topic)
                ON CONFLICT DO NOTHING
                """
            ),
            [{"provider": p, "topic": t} for t in topics for p in PROVIDERS],
        )
        await db.commit()
        rows = await db.execute(
            text(
                """
                SELECT provider, topic, next_page, exhausted, refreshed_at
                FROM harvest_state
                ORDER BY next_page, updated_at, topic, provider
                """
            )
        )
        configured = set(topics)
        return [TopicState(**row) for row in rows.mappings() if row["topic"] in configured]

    def _available(self, provider: str, failures: dict[str, int]) -> bool:
        if failures.get(provider, 0) >= _MAX_PROVIDER_FAILURES:
            return False
        return time.monotonic() >= self._paused_until.get(provider, 0.0)

    def _pause(self, exc: BudgetExhaustedError) -> None:
        self._paused_until[exc.provider] = time.monotonic() + exc.reset_seconds
        logger.warning(
            "harvest_provider_paused", provider=exc.provider, resume_in_seconds=exc.reset_seconds
        )

    async def _fetch(self, state: TopicState, since: date | None) -> list[NormalizedPaper]:
        """A relevance-ranked page while bootstrapping; the newest page when `since` is set."""
        size = self.settings.harvest_page_size
        page = 1 if since else state.next_page
        if state.provider == "openalex":
            return await self.openalex.search(
                state.topic, limit=size, page=page, published_since=since, ttl_seconds=0
            )
        return await self.arxiv.search(
            state.topic,
            limit=size,
            start=(page - 1) * size,
            newest_first=since is not None,
            phrase=True,
            ttl_seconds=0,
        )

    async def _record_job(
        self,
        db: AsyncSession,
        state: TopicState,
        mode: str,
        found: int,
        inserted: int,
        updated: int,
        errors: list[str],
    ) -> None:
        page = f":page={state.next_page}" if mode == "bootstrap" else ""
        await db.execute(
            text(
                """
                INSERT INTO ingestion_jobs (
                    provider, query_or_scope, status, papers_found, papers_inserted,
                    papers_updated, errors, started_at, completed_at
                )
                VALUES (
                    :provider, :scope, :status, :found, :inserted,
                    :updated, CAST(:errors AS jsonb), now(), now()
                )
                """
            ),
            {
                "provider": state.provider,
                "scope": f"harvest:{mode}:{state.topic}{page}",
                "status": final_status(
                    papers_inserted=inserted, papers_updated=updated, errors=errors
                ),
                "found": found,
                "inserted": inserted,
                "updated": updated,
                "errors": json.dumps(errors[:20]),
            },
        )

    async def _harvest_page(
        self, db: AsyncSession, state: TopicState, mode: str, report: CycleReport
    ) -> None:
        since: date | None = None
        if mode == "refresh":
            now = datetime.now(UTC)
            last = state.refreshed_at
            since = (last - _REFRESH_OVERLAP if last else now - _FIRST_REFRESH_WINDOW).date()
        try:
            papers = await self._fetch(state, since)
        except BudgetExhaustedError:
            raise
        except ProviderError as exc:
            report.errors.append(str(exc))
            await self._record_job(db, state, mode, 0, 0, 0, [str(exc)])
            await db.commit()
            raise

        outcome = await persist_batch(db, papers)
        report.pages += 1
        report.inserted += outcome.inserted
        report.updated += outcome.updated
        report.errors.extend(outcome.errors)
        await self._record_job(
            db, state, mode, len(papers), outcome.inserted, outcome.updated, outcome.errors
        )

        # A page where nothing could be stored is retried rather than skipped.
        if papers and not outcome.stored:
            await db.commit()
            return
        if mode == "bootstrap":
            ceiling = (
                state.provider == "openalex"
                and (state.next_page + 1) * self.settings.harvest_page_size
                > _OPENALEX_RESULT_CEILING
            )
            await db.execute(
                text(
                    """
                    UPDATE harvest_state
                    SET next_page = next_page + 1, exhausted = :exhausted, updated_at = now()
                    WHERE provider = :provider AND topic = :topic
                    """
                ),
                {
                    "provider": state.provider,
                    "topic": state.topic,
                    "exhausted": not papers or ceiling,
                },
            )
        else:
            await db.execute(
                text(
                    """
                    UPDATE harvest_state SET refreshed_at = now(), updated_at = now()
                    WHERE provider = :provider AND topic = :topic
                    """
                ),
                {"provider": state.provider, "topic": state.topic},
            )
        await db.commit()

    def _select(self, states: list[TopicState], total: int) -> tuple[str, list[TopicState]]:
        if total < self.settings.harvest_min_papers:
            pending = [state for state in states if not state.exhausted]
            if pending:
                return "bootstrap", pending
        if total >= self.settings.harvest_max_papers:
            return "idle", []
        due_before = datetime.now(UTC) - timedelta(hours=self.settings.harvest_interval_hours)
        due = [s for s in states if s.refreshed_at is None or s.refreshed_at < due_before]
        return ("refresh", due) if due else ("idle", [])

    async def _cycle(self, db: AsyncSession) -> CycleReport:
        total = await self._count_papers(db)
        states = await self._states(db)
        mode, selected = self._select(states, total)
        report = CycleReport(mode=mode)
        failures: dict[str, int] = {}

        for state in selected:
            if not self._available(state.provider, failures):
                continue
            try:
                await self._harvest_page(db, state, mode, report)
            except BudgetExhaustedError as exc:
                self._pause(exc)
                report.errors.append(str(exc))
            except ProviderError as exc:
                failures[state.provider] = failures.get(state.provider, 0) + 1
                logger.warning("harvest_page_failed", topic=state.topic, error=str(exc))
            if mode == "bootstrap":
                if await self._count_papers(db) >= self.settings.harvest_min_papers:
                    break

        await self._maintain(db, report, failures)
        report.papers_total = await self._count_papers(db)
        return report

    async def _maintain(
        self, db: AsyncSession, report: CycleReport, failures: dict[str, int]
    ) -> None:
        """Citation links and open-access locations. Provider trouble is reported."""
        report.references_linked += await resolve_cited_papers(db)
        try:
            if self._available("openalex", failures):
                await fill_reference_dois(db, self.openalex, _REFERENCE_DOI_BATCH)
                # Expand only alongside new pages, so an idle library does not keep growing.
                room = self.settings.harvest_max_papers - await self._count_papers(db)
                if report.pages and room > 0:
                    limit = min(self.settings.harvest_reference_expansion, room)
                    report.inserted += await expand_references(db, self.openalex, limit)
        except BudgetExhaustedError as exc:
            self._pause(exc)
            report.errors.append(str(exc))
        except ProviderError as exc:
            logger.warning("harvest_reference_step_failed", error=str(exc))
            report.errors.append(str(exc))
        report.references_linked += await resolve_cited_papers(db)
        try:
            await enrich_open_access(db, self.unpaywall, _UNPAYWALL_BATCH)
        except ProviderError as exc:
            logger.warning("harvest_unpaywall_step_failed", error=str(exc))
            report.errors.append(str(exc))


async def harvester_loop() -> None:
    """Run harvest cycles until cancelled."""
    settings = get_settings()
    if not settings.harvest_enabled:
        logger.info("harvester_disabled")
        return
    from app.core.db import engine

    harvester = Harvester(engine)
    logger.info(
        "harvester_started",
        topics=len(settings.harvest_topics_list),
        min_papers=settings.harvest_min_papers,
        max_papers=settings.harvest_max_papers,
    )
    while True:
        delay = ERROR_PAUSE_SECONDS
        try:
            if not await harvester.schema_ready():
                logger.error(
                    "harvester_waiting_for_migrations",
                    missing="20261128000003_ingestion_and_dedup.sql",
                )
                delay = SCHEMA_PAUSE_SECONDS
            else:
                report = await harvester.run_cycle()
                delay = IDLE_PAUSE_SECONDS
                if report is not None:
                    logger.info(
                        "harvest_cycle_complete",
                        mode=report.mode,
                        pages=report.pages,
                        inserted=report.inserted,
                        updated=report.updated,
                        references_linked=report.references_linked,
                        papers_total=report.papers_total,
                        errors=len(report.errors),
                    )
                    if report.mode == "bootstrap" and report.inserted:
                        delay = BOOTSTRAP_PAUSE_SECONDS
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.error("harvester_cycle_failed", error=str(exc))
        await asyncio.sleep(delay)
