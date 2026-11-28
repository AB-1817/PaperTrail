"""Long-running services: run by the worker process, or inside the API in local development."""

from __future__ import annotations

import asyncio

from app.ingestion.harvester import harvester_loop
from app.outbox.worker import outbox_worker_loop
from app.providers.throttle import get_throttle_store


async def run_background_services() -> None:
    try:
        await asyncio.gather(outbox_worker_loop(), harvester_loop())
    finally:
        await get_throttle_store().aclose()
