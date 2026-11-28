"""User-triggered ingestion jobs."""

from __future__ import annotations

import json

import structlog
from sqlalchemy import text

from app.core.db import AsyncSessionLocal
from app.ingestion.job_tracker import final_status
from app.ingestion.persist import persist_batch
from app.ingestion.references import resolve_cited_papers
from app.providers.arxiv import ArXivAdapter
from app.providers.base import ProviderAdapter, ProviderError
from app.providers.crossref import CrossrefAdapter
from app.providers.openalex import OpenAlexAdapter
from app.providers.semantic_scholar import SemanticScholarAdapter

logger = structlog.get_logger(__name__)


def get_adapter(provider_name: str) -> ProviderAdapter:
    adapters: dict[str, type[ProviderAdapter]] = {
        "openalex": OpenAlexAdapter,
        "arxiv": ArXivAdapter,
        "semantic_scholar": SemanticScholarAdapter,
        "crossref": CrossrefAdapter,
    }
    if provider_name not in adapters:
        raise ValueError(f"Unknown provider: {provider_name}")
    return adapters[provider_name]()


async def run_ingestion(
    job_id: str,
    provider_name: str,
    query: str,
    limit: int,
) -> None:
    """Background task — creates its own DB session, never reuses request scope."""
    logger.info("ingestion_started", job_id=job_id, provider=provider_name, query=query)

    async with AsyncSessionLocal() as db:
        await db.execute(
            text(
                "UPDATE ingestion_jobs SET status = 'running', started_at = now() "
                "WHERE id = :jid"
            ),
            {"jid": job_id},
        )
        await db.commit()

        found = inserted = updated = 0
        errors: list[str] = []
        try:
            papers = await get_adapter(provider_name).search(query, limit=limit)
            found = len(papers)
            outcome = await persist_batch(db, papers)
            inserted, updated, errors = outcome.inserted, outcome.updated, outcome.errors
            await resolve_cited_papers(db)
            status = final_status(papers_inserted=inserted, papers_updated=updated, errors=errors)
        except Exception as exc:
            # Any unrecoverable error ends the job as failed instead of leaving it running.
            await db.rollback()
            logger.error("ingestion_failed", job_id=job_id, error=str(exc))
            message = str(exc) if isinstance(exc, ProviderError) else type(exc).__name__
            errors.append(message)
            status = "failed"

        await db.execute(
            text(
                """
                UPDATE ingestion_jobs
                SET status = :status,
                    papers_found = :found,
                    papers_inserted = :inserted,
                    papers_updated = :updated,
                    errors = CAST(:errors AS jsonb),
                    completed_at = now()
                WHERE id = :jid
                """
            ),
            {
                "status": status,
                "found": found,
                "inserted": inserted,
                "updated": updated,
                "errors": json.dumps(errors),
                "jid": job_id,
            },
        )
        await db.commit()
        logger.info("ingestion_completed", job_id=job_id, status=status, inserted=inserted)
