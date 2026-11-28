"""Fill missing open-access locations from Unpaywall."""

from __future__ import annotations

import json

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.outbox.indexing_queue import enqueue
from app.providers.unpaywall import UnpaywallAdapter

logger = structlog.get_logger(__name__)


async def enrich_open_access(db: AsyncSession, unpaywall: UnpaywallAdapter, limit: int) -> int:
    """Check up to `limit` DOIs once each. Returns how many papers gained a PDF link.

    The `unpaywall` source record doubles as the "already checked" marker.
    A provider failure propagates so the caller can report it and retry later.
    """
    if not unpaywall.configured():
        logger.info("unpaywall_skipped", reason="UNPAYWALL_EMAIL is not set")
        return 0
    rows = await db.execute(
        text(
            """
            SELECT p.id, p.doi FROM papers p
            WHERE p.doi IS NOT NULL
              AND p.oa_url IS NULL
              AND NOT EXISTS (
                  SELECT 1 FROM paper_sources s
                  WHERE s.paper_id = p.id AND s.provider = 'unpaywall'
              )
            ORDER BY p.created_at
            LIMIT :limit
            """
        ),
        {"limit": limit},
    )
    pending = [(str(row.id), str(row.doi)) for row in rows]
    enriched = 0
    for paper_id, doi in pending:
        location = await unpaywall.fetch_oa(doi)
        found = {
            "found": location is not None,
            "is_oa": bool(location and location.is_oa),
            "pdf_url": location.pdf_url if location else None,
            "license": location.license if location else None,
        }
        await db.execute(
            text(
                """
                INSERT INTO paper_sources (paper_id, provider, provider_id, raw_metadata)
                VALUES (:paper_id, 'unpaywall', :doi, CAST(:raw AS jsonb))
                ON CONFLICT (provider, provider_id) DO NOTHING
                """
            ),
            {"paper_id": paper_id, "doi": doi, "raw": json.dumps(found)},
        )
        if location and location.is_oa and location.pdf_url:
            await db.execute(
                text(
                    """
                    UPDATE papers
                    SET oa_url = COALESCE(oa_url, :url), open_access = true, updated_at = now()
                    WHERE id = :id
                    """
                ),
                {"id": paper_id, "url": location.pdf_url},
            )
            # Open access is a search filter.
            await enqueue(db, entity_type="paper", entity_id=paper_id)
            enriched += 1
        await db.commit()
    return enriched
