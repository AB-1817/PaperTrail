"""The API runs the background services only when no separate worker service does."""

from __future__ import annotations

import asyncio

import pytest

from app import background, main


@pytest.mark.parametrize(("enabled", "expected_starts"), [(True, 1), (False, 0)])
async def test_lifespan_respects_run_worker_in_api(
    monkeypatch: pytest.MonkeyPatch, enabled: bool, expected_starts: int
) -> None:
    starts: list[bool] = []

    async def fake_loop() -> None:
        starts.append(True)
        await asyncio.Event().wait()

    async def no_models() -> None:
        return None

    monkeypatch.setattr(background, "run_background_services", fake_loop)
    monkeypatch.setattr(background, "load_index_models", no_models)
    monkeypatch.setattr(main.settings, "run_worker_in_api", enabled)

    async with main.lifespan(main.app):
        await asyncio.sleep(0)

    assert len(starts) == expected_starts
