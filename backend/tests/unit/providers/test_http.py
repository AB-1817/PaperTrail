"""Rate limiting, caching, retries and failure reporting of the provider HTTP layer."""

from __future__ import annotations

import httpx
import pytest
import respx

from app.core.config import get_settings
from app.providers.base import BudgetExhaustedError, ProviderError, RateLimitedError
from app.providers.http import ProviderHTTP
from app.providers.openalex import OpenAlexAdapter
from app.providers.throttle import MemoryStore, Quota, ThrottleStore

URL = "https://api.openalex.org/works"


def client(**kwargs: object) -> ProviderHTTP:
    return ProviderHTTP(name="openalex", store=ThrottleStore(None), retry_base_seconds=0, **kwargs)


def test_token_bucket_blocks_after_burst_and_refills() -> None:
    store, quota = MemoryStore(), Quota(rate_per_second=1 / 3, burst=1)

    assert store.take("arxiv", quota, now=0.0) == 0
    assert store.take("arxiv", quota, now=1.0) == pytest.approx(2.0)
    assert store.take("arxiv", quota, now=3.0) == 0


async def test_request_is_refused_when_the_wait_is_too_long() -> None:
    http = ProviderHTTP(name="arxiv", store=ThrottleStore(None), max_wait_seconds=0)
    with respx.mock:
        respx.get(URL).respond(200, text="ok")
        await http.get_text(URL, {"q": "1"})
        with pytest.raises(RateLimitedError):
            await http.get_text(URL, {"q": "2"})


async def test_limit_still_applies_when_redis_is_unreachable() -> None:
    store = ThrottleStore("redis://127.0.0.1:1")
    quota = Quota(rate_per_second=0.001, burst=1)

    assert await store.take("x", quota) == 0
    assert await store.take("x", quota) > 0
    assert store.backend == "in_process"


async def test_successful_response_is_cached() -> None:
    http = client()
    with respx.mock:
        route = respx.get(URL).respond(200, text="body")
        assert await http.get_text(URL, {"q": "a"}) == "body"
        assert await http.get_text(URL, {"q": "a"}) == "body"

    assert route.call_count == 1


async def test_zero_ttl_bypasses_the_cache() -> None:
    http = client()
    with respx.mock:
        route = respx.get(URL).respond(200, text="body")
        await http.get_text(URL, {"q": "a"}, ttl_seconds=0)
        await http.get_text(URL, {"q": "a"}, ttl_seconds=0)

    assert route.call_count == 2


async def test_server_errors_are_retried() -> None:
    http = client()
    with respx.mock:
        route = respx.get(URL).mock(
            side_effect=[httpx.Response(503), httpx.ConnectError("x"), httpx.Response(200)]
        )
        await http.get_text(URL, {})

    assert route.call_count == 3


async def test_client_errors_are_not_retried() -> None:
    http = client()
    with respx.mock:
        route = respx.get(URL).respond(403)
        with pytest.raises(ProviderError) as caught:
            await http.get_text(URL, {})

    assert caught.value.status_code == 403
    assert route.call_count == 1


async def test_exhausted_daily_budget_is_reported_with_its_reset_time() -> None:
    http = client()
    headers = {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "120"}
    with respx.mock:
        respx.get(URL).respond(429, headers=headers)
        with pytest.raises(BudgetExhaustedError) as caught:
            await http.get_text(URL, {})

    assert caught.value.reset_seconds == 120


async def test_openalex_key_travels_in_a_header_not_the_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "openalex_api_key", "test-key")
    with respx.mock:
        route = respx.get(URL).respond(200, json={"results": []})
        await OpenAlexAdapter(client()).search("anything")

    request = route.calls.last.request
    assert request.headers["authorization"] == "Bearer test-key"
    assert "test-key" not in str(request.url)
    assert "mailto" not in str(request.url)


async def test_search_failure_raises_instead_of_returning_nothing() -> None:
    with respx.mock:
        respx.get(URL).respond(500)
        with pytest.raises(ProviderError):
            await OpenAlexAdapter(client()).search("anything")


async def test_openalex_ids_are_requested_in_batches_of_one_hundred() -> None:
    ids = [f"https://openalex.org/W{i}" for i in range(150)]
    with respx.mock:
        route = respx.get(URL).respond(200, json={"results": []})
        await OpenAlexAdapter(client()).dois_for_ids(ids)

    assert route.call_count == 2
    first = route.calls[0].request.url.params["filter"]
    assert first.startswith("openalex:W0|W1|") and first.count("|") == 99
