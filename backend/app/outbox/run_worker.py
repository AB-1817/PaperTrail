"""Standalone entry point for the outbox worker process."""

from __future__ import annotations

import asyncio

from app.core.logging import configure_logging
from app.outbox.worker import outbox_worker_loop

configure_logging()

if __name__ == "__main__":
    asyncio.run(outbox_worker_loop())
