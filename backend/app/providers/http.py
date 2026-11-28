from __future__ import annotations

import asyncio
import hashlib
import time

import httpx
import structlog

from app.providers.base import BudgetExhaustedError, ProviderError, RateLimitedError
from app.providers.throttle import PROVIDER_QUOTAS, ThrottleStore, get_throttle_store

logger = structlog.get_logger(__name__)

USER_AGENT = "PaperTrail/0.3"
MAX_ATTEMPTS = 3
MAX_RETRY_AFTER_SECONDS = 60.0
# arXiv allows a single connection at a time.
_SINGLE_CONNECTION = {"arxiv"}
_connection_locks: dict[tuple[str, int], asyncio.Lock] = {}


def _connection_lock(name: str) -> asyncio.Lock:
    key = (name, id(asyncio.get_running_loop()))
    return _connection_locks.setdefault(key, asyncio.Lock())


def cache_key(name: str, url: str, params: dict[str, str]) -> str:
    query = "&".join(f"{k}={params[k]}" for k in sorted(params))
    digest = hashlib.sha256(f"{url}?{query}".encode()).hexdigest()
    return f"pt:cache:{name}:{digest}"


class ProviderHTTP:
    """Cached, rate-limited GET with retries for one provider.

    Secrets belong in `headers`: URLs and query strings may be logged and cached.
    """

    def __init__(
        self,
        name: str,
        quota_name: str | None = None,
        store: ThrottleStore | None = None,
        max_wait_seconds: float = 60.0,
        retry_base_seconds: float = 0.5,
    ) -> None:
        self.name = name
        self.quota_name = quota_name or name
        self.quota = PROVIDER_QUOTAS[self.quota_name]
        self.store = store or get_throttle_store()
        self.max_wait_seconds = max_wait_seconds
        self.retry_base_seconds = retry_base_seconds

    async def get_text(
        self,
        url: str,
        params: dict[str, str],
        headers: dict[str, str] | None = None,
        ttl_seconds: int = 3600,
    ) -> str:
        """Return the response body. `ttl_seconds=0` bypasses the cache."""
        key = cache_key(self.name, url, params)
        if ttl_seconds > 0:
            cached = await self.store.get(key)
            if cached is not None:
                logger.info("provider_cache_hit", provider=self.name)
                return cached
        if self.name in _SINGLE_CONNECTION:
            async with _connection_lock(self.name):
                body = await self._fetch(url, params, headers or {})
        else:
            body = await self._fetch(url, params, headers or {})
        if ttl_seconds > 0:
            await self.store.set(key, body, ttl_seconds)
        return body

    async def _acquire(self) -> None:
        deadline = time.monotonic() + self.max_wait_seconds
        while True:
            wait = await self.store.take(self.quota_name, self.quota)
            if wait <= 0:
                return
            if time.monotonic() + wait > deadline:
                logger.warning("rate_limit_blocked", provider=self.name)
                raise RateLimitedError(self.name)
            await asyncio.sleep(wait)

    async def _fetch(self, url: str, params: dict[str, str], headers: dict[str, str]) -> str:
        request_headers = {"User-Agent": USER_AGENT, **headers}
        failure = ProviderError(self.name, "request not attempted")
        for attempt in range(1, MAX_ATTEMPTS + 1):
            await self._acquire()
            delay = self.retry_base_seconds * 2 ** (attempt - 1)
            started = time.perf_counter()
            try:
                async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as client:
                    response = await client.get(url, params=params, headers=request_headers)
            except httpx.TransportError as exc:
                failure = ProviderError(self.name, f"transport error: {type(exc).__name__}")
            else:
                status = response.status_code
                logger.info(
                    "provider_request",
                    provider=self.name,
                    endpoint=url,
                    status_code=status,
                    latency_ms=round((time.perf_counter() - started) * 1000, 1),
                )
                if status < 400:
                    return response.text
                if status == 429 and response.headers.get("x-ratelimit-remaining") == "0":
                    reset = int(float(response.headers.get("x-ratelimit-reset", "3600")))
                    raise BudgetExhaustedError(self.name, reset)
                failure = ProviderError(self.name, f"HTTP {status}", status)
                if status != 429 and status < 500:
                    raise failure
                retry_after = response.headers.get("retry-after", "")
                if retry_after.isdigit():
                    delay = min(float(retry_after), MAX_RETRY_AFTER_SECONDS)
            if attempt < MAX_ATTEMPTS:
                await asyncio.sleep(delay)
        raise failure
