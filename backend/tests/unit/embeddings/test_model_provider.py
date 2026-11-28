from __future__ import annotations

import asyncio

from app.core.config import get_settings
from app.embeddings.models import HashDense, ModelProvider


async def test_a_loaded_model_does_not_wait_for_one_that_is_loading() -> None:
    provider = ModelProvider(get_settings())
    first = provider.dense()
    assert isinstance(first, HashDense)

    # Holding the lock stands for another model being loaded in a worker thread.
    with provider._lock:
        again = await asyncio.wait_for(asyncio.to_thread(provider.dense), timeout=5)

    assert again is first
