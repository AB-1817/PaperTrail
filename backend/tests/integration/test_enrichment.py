from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.ingestion.enrichment import enrich_open_access
from app.ingestion.persist import persist_batch
from app.providers.base import OALocation
from app.providers.unpaywall import UnpaywallAdapter
from tests.integration.factories import count, paper


class FoundOpenAccess(UnpaywallAdapter):
    @staticmethod
    def configured() -> bool:
        return True

    async def fetch_oa(self, raw_doi: str) -> OALocation | None:
        return OALocation(
            doi=raw_doi, is_oa=True, pdf_url="https://arxiv.org/pdf/1", license="cc-by"
        )


async def test_a_paper_found_open_access_is_queued_for_indexing_again(db: AsyncSession) -> None:
    await persist_batch(db, [paper("W1", doi="10.1/closed")])
    await db.execute(text("DELETE FROM qdrant_indexing_queue"))
    await db.commit()

    assert await enrich_open_access(db, FoundOpenAccess(), 10) == 1

    assert await count(db, "qdrant_indexing_queue") == 1
