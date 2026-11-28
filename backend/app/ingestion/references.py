"""Turn stored references into citation edges.

References arrive as provider ids or DOIs of works that may not be ingested yet.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import affected_rows
from app.ingestion.persist import persist_batch
from app.providers.openalex import OpenAlexAdapter


async def fill_reference_dois(db: AsyncSession, openalex: OpenAlexAdapter, limit: int) -> int:
    """Look up DOIs for OpenAlex references. Each id is checked once. Returns ids checked."""
    rows = await db.execute(
        text(
            """
            SELECT DISTINCT provider_ref_id
            FROM paper_references
            WHERE source = 'openalex'
              AND cited_paper_id IS NULL
              AND doi_fallback IS NULL
              AND doi_checked_at IS NULL
              AND provider_ref_id IS NOT NULL
            LIMIT :limit
            """
        ),
        {"limit": limit},
    )
    ids = [str(value) for value in rows.scalars()]
    if not ids:
        return 0
    dois = await openalex.dois_for_ids(ids)
    await db.execute(
        text(
            """
            UPDATE paper_references
            SET doi_fallback = :doi, doi_checked_at = now()
            WHERE source = 'openalex' AND provider_ref_id = :ref_id AND doi_fallback IS NULL
            """
        ),
        [{"ref_id": ref_id, "doi": dois.get(ref_id)} for ref_id in ids],
    )
    await db.commit()
    return len(ids)


async def resolve_cited_papers(db: AsyncSession) -> int:
    """Link references whose target is now in the library. Returns rows linked."""
    by_doi = await db.execute(
        text(
            """
            UPDATE paper_references r
            SET cited_paper_id = p.id
            FROM papers p
            WHERE r.cited_paper_id IS NULL
              AND r.doi_fallback = p.doi
              AND p.id <> r.citing_paper_id
            """
        )
    )
    by_source = await db.execute(
        text(
            """
            UPDATE paper_references r
            SET cited_paper_id = s.paper_id
            FROM paper_sources s
            WHERE r.cited_paper_id IS NULL
              AND s.provider = r.source
              AND s.provider_id = r.provider_ref_id
              AND s.paper_id <> r.citing_paper_id
            """
        )
    )
    await db.commit()
    return affected_rows(by_doi) + affected_rows(by_source)


async def expand_references(db: AsyncSession, openalex: OpenAlexAdapter, limit: int) -> int:
    """Ingest the works most often cited by the library but missing from it."""
    if limit <= 0:
        return 0
    rows = await db.execute(
        text(
            """
            SELECT provider_ref_id
            FROM paper_references
            WHERE source = 'openalex'
              AND cited_paper_id IS NULL
              AND expanded_at IS NULL
              AND provider_ref_id IS NOT NULL
            GROUP BY provider_ref_id
            HAVING count(*) >= 2
            ORDER BY count(*) DESC, provider_ref_id
            LIMIT :limit
            """
        ),
        {"limit": limit},
    )
    ids = [str(value) for value in rows.scalars()]
    if not ids:
        return 0
    outcome = await persist_batch(db, await openalex.works_by_ids(ids))
    # Mark every id as tried so unknown or unparsable works are not requested again.
    await db.execute(
        text(
            """
            UPDATE paper_references SET expanded_at = now()
            WHERE source = 'openalex' AND provider_ref_id = :ref_id
            """
        ),
        [{"ref_id": ref_id} for ref_id in ids],
    )
    await db.commit()
    return outcome.inserted
