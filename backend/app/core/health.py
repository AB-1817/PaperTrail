from __future__ import annotations

import structlog
from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_db
from app.outbox.indexing_queue import dead_letter_count
from app.providers.throttle import get_throttle_store
from app.search.index import ABSTRACTS, IndexUnavailableError, VectorIndex, get_vector_index

logger = structlog.get_logger(__name__)
router = APIRouter(prefix="/health", tags=["health"])


@router.get("/live")
async def liveness() -> dict[str, str]:
    """Process is alive."""
    return {"status": "ok"}


@router.get("/ready")
async def readiness(
    db: AsyncSession = Depends(get_db),
    index: VectorIndex = Depends(get_vector_index),
) -> dict[str, object]:
    """
    Database is reachable.
    Other checks report degraded states without blocking.
    """
    checks: dict[str, str] = {}

    # PostgreSQL
    try:
        await db.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception as exc:
        logger.error("health_db_failed", error=str(exc))
        checks["database"] = f"error: {exc}"

    # Search index. A failure is reported but does not stop the other routes.
    try:
        indexed = await index.count(ABSTRACTS)
        checks["search_index"] = "ok" if indexed else "empty"
    except IndexUnavailableError as exc:
        logger.warning("health_index_failed", error=str(exc))
        checks["search_index"] = "unavailable"

    # Rows the indexer has given up on.
    if checks["database"] == "ok":
        try:
            dead = await dead_letter_count(db)
            checks["indexing_queue"] = "ok" if not dead else f"{dead} dead-lettered"
        except Exception as exc:
            logger.error("health_queue_failed", error=str(exc))
            checks["indexing_queue"] = "error"

    # Provider rate limits and response cache; without Redis they are per process.
    shared = await get_throttle_store().ping()
    checks["provider_throttle"] = "ok" if shared else "degraded: in-process only"

    all_ok = all(v == "ok" for v in checks.values())
    return {"status": "ok" if all_ok else "degraded", "checks": checks}
