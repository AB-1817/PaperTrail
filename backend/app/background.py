"""Long-running services: run by the worker process, or inside the API in local development."""

from __future__ import annotations

import asyncio

from app.embeddings.models import get_model_provider
from app.ingestion.harvester import harvester_loop
from app.outbox.worker import outbox_worker_loop
from app.providers.throttle import get_throttle_store


async def load_index_models() -> None:
    """Load the indexing models now, so a missing model stops the process at startup."""
    provider = get_model_provider()
    await asyncio.to_thread(provider.dense)
    await asyncio.to_thread(provider.sparse)


async def run_background_services() -> None:
    try:
        await load_index_models()
        await asyncio.gather(outbox_worker_loop(), harvester_loop())
    finally:
        await get_throttle_store().aclose()
