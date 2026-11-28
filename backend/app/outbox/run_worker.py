"""Standalone worker process: outbox indexing and the paper harvester."""

from __future__ import annotations

import asyncio

from app.background import run_background_services
from app.core.logging import configure_logging

configure_logging()

if __name__ == "__main__":
    asyncio.run(run_background_services())
