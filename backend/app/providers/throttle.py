"""Per-provider token bucket and response cache, shared across processes through Redis.

If Redis cannot be reached the same limits are enforced inside this process, which is
reported by `ThrottleStore.backend` and logged; limiting is never switched off.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable
from dataclasses import dataclass
from typing import cast

import structlog
from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.config import get_settings

logger = structlog.get_logger(__name__)


@dataclass(frozen=True)
class Quota:
    rate_per_second: float
    burst: int


# Verification status and dates are recorded in docs/INGESTION_PROVIDERS.md.
PROVIDER_QUOTAS: dict[str, Quota] = {
    "openalex": Quota(rate_per_second=8, burst=8),  # verified: 10/s without a key
    "arxiv": Quota(rate_per_second=1 / 3, burst=1),  # verified: 1 request per 3 s
    "crossref": Quota(rate_per_second=5, burst=5),  # [U] conservative
    "semantic_scholar": Quota(rate_per_second=0.5, burst=1),  # [U] conservative
    "semantic_scholar_keyed": Quota(rate_per_second=1, burst=1),  # [U] conservative
    "unpaywall": Quota(rate_per_second=5, burst=5),  # [U] conservative
}

# Returns the seconds to wait before a token is free ("0" when one was taken).
_TAKE_SCRIPT = """
local rate = tonumber(ARGV[1])
local burst = tonumber(ARGV[2])
local clock = redis.call('TIME')
local now = tonumber(clock[1]) + tonumber(clock[2]) / 1000000
local state = redis.call('HMGET', KEYS[1], 'tokens', 'at')
local tokens = tonumber(state[1]) or burst
local at = tonumber(state[2]) or now
tokens = math.min(burst, tokens + math.max(0, now - at) * rate)
local wait = 0
if tokens >= 1 then tokens = tokens - 1 else wait = (1 - tokens) / rate end
redis.call('HSET', KEYS[1], 'tokens', tostring(tokens), 'at', tostring(now))
redis.call('EXPIRE', KEYS[1], math.ceil(burst / rate) + 60)
return tostring(wait)
"""


class MemoryStore:
    MAX_CACHE_ITEMS = 500

    def __init__(self) -> None:
        self._buckets: dict[str, tuple[float, float]] = {}
        self._cache: dict[str, tuple[float, str]] = {}

    def take(self, name: str, quota: Quota, now: float | None = None) -> float:
        current = time.monotonic() if now is None else now
        tokens, at = self._buckets.get(name, (float(quota.burst), current))
        tokens = min(quota.burst, tokens + max(0.0, current - at) * quota.rate_per_second)
        wait = 0.0
        if tokens >= 1:
            tokens -= 1
        else:
            wait = (1 - tokens) / quota.rate_per_second
        self._buckets[name] = (tokens, current)
        return wait

    def get(self, key: str) -> str | None:
        item = self._cache.get(key)
        if item is None:
            return None
        if item[0] < time.monotonic():
            del self._cache[key]
            return None
        return item[1]

    def set(self, key: str, value: str, ttl_seconds: int) -> None:
        if len(self._cache) >= self.MAX_CACHE_ITEMS:  # bound memory while degraded
            del self._cache[next(iter(self._cache))]
        self._cache[key] = (time.monotonic() + ttl_seconds, value)


class ThrottleStore:
    RETRY_REDIS_AFTER = 30.0

    def __init__(self, redis_url: str | None) -> None:
        self._redis_url = redis_url
        self._redis: Redis | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._down_until = 0.0
        self.memory = MemoryStore()

    @property
    def backend(self) -> str:
        degraded = not self._redis_url or time.monotonic() < self._down_until
        return "in_process" if degraded else "redis"

    def _client(self) -> Redis | None:
        if not self._redis_url or time.monotonic() < self._down_until:
            return None
        loop = asyncio.get_running_loop()
        if self._redis is None or self._loop is not loop:
            self._redis = Redis.from_url(
                self._redis_url,
                decode_responses=True,
                socket_connect_timeout=1.0,
                socket_timeout=2.0,
            )
            self._loop = loop
        return self._redis

    def _degrade(self, exc: Exception) -> None:
        self._down_until = time.monotonic() + self.RETRY_REDIS_AFTER
        logger.warning("provider_throttle_degraded", backend="in_process", error=str(exc))

    async def ping(self) -> bool:
        """True when limits and cache are currently shared through Redis."""
        client = self._client()
        if client is None:
            return False
        try:
            await cast("Awaitable[bool]", client.ping())
        except (RedisError, OSError) as exc:
            self._degrade(exc)
            return False
        return True

    async def aclose(self) -> None:
        if self._redis is not None and self._loop is asyncio.get_running_loop():
            await self._redis.aclose()
            self._redis = None

    async def take(self, name: str, quota: Quota) -> float:
        client = self._client()
        if client is not None:
            try:
                reply = client.eval(
                    _TAKE_SCRIPT,
                    1,
                    f"pt:bucket:{name}",
                    str(quota.rate_per_second),
                    str(quota.burst),
                )
                return float(await cast("Awaitable[str]", reply))
            except (RedisError, OSError) as exc:
                self._degrade(exc)
        return self.memory.take(name, quota)

    async def get(self, key: str) -> str | None:
        client = self._client()
        if client is not None:
            try:
                value = await client.get(key)
                return None if value is None else str(value)
            except (RedisError, OSError) as exc:
                self._degrade(exc)
        return self.memory.get(key)

    async def set(self, key: str, value: str, ttl_seconds: int) -> None:
        client = self._client()
        if client is not None:
            try:
                await client.set(key, value, ex=ttl_seconds)
                return
            except (RedisError, OSError) as exc:
                self._degrade(exc)
        self.memory.set(key, value, ttl_seconds)


_store: ThrottleStore | None = None


def get_throttle_store() -> ThrottleStore:
    global _store
    if _store is None:
        settings = get_settings()
        # Tests stay self-contained: no shared external state between runs.
        url = None if settings.environment == "test" else settings.redis_url
        _store = ThrottleStore(url)
    return _store
