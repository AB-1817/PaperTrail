"""Request size and rate limits (PAPERTRAIL.md 11.4 and 13.1)."""

from __future__ import annotations

import uuid

from limits import parse
from limits.storage import MemoryStorage
from limits.strategies import FixedWindowRateLimiter
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.config import get_settings

MEGABYTE = 1024 * 1024
DEFAULT_BODY_LIMIT = MEGABYTE
UPLOAD_BODY_LIMIT = 50 * MEGABYTE
# Routes that accept file uploads. None exists yet; documents are fetched by URL.
UPLOAD_PATHS: frozenset[str] = frozenset()

_counts = MemoryStorage()
_window = FixedWindowRateLimiter(_counts)


def reset_rate_limits() -> None:
    _counts.reset()


def body_limit(path: str) -> int:
    return UPLOAD_BODY_LIMIT if path in UPLOAD_PATHS else DEFAULT_BODY_LIMIT


def _envelope(status: int, code: str, message: str) -> JSONResponse:
    request_id = str(uuid.uuid4())
    return JSONResponse(
        status_code=status,
        content={
            "data": None,
            "meta": None,
            "error": {"code": code, "message": message, "request_id": request_id},
        },
        headers={"X-Request-ID": request_id},
    )


class RateLimitMiddleware:
    """Refuse a client address that goes over `RATE_LIMIT`.

    Requests are counted before routing, so no route can be missed. The counts are held by
    this process.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            client = scope.get("client")
            limit = parse(get_settings().rate_limit)
            if not _window.hit(limit, client[0] if client else "unknown"):
                refusal = _envelope(
                    429, "RATE_LIMITED", f"Too many requests: the limit is {limit}."
                )
                await refusal(scope, receive, send)
                return
        await self.app(scope, receive, send)


class BodyLimitMiddleware:
    """Refuse a request body over the limit, whatever its Content-Length claims.

    The body is counted as it arrives and handed on only once it is within the limit,
    so a chunked request cannot exceed it either.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        limit = body_limit(scope["path"])
        declared = dict(scope["headers"]).get(b"content-length", b"")
        if declared.isdigit() and int(declared) > limit:
            await self._refuse(limit, scope, receive, send)
            return

        received: list[Message] = []
        size = 0
        while True:
            message = await receive()
            received.append(message)
            if message["type"] != "http.request":
                break
            size += len(message.get("body", b""))
            if size > limit:
                await self._refuse(limit, scope, receive, send)
                return
            if not message.get("more_body", False):
                break

        async def replay() -> Message:
            return received.pop(0) if received else await receive()

        await self.app(scope, replay, send)

    async def _refuse(self, limit: int, scope: Scope, receive: Receive, send: Send) -> None:
        response = _envelope(413, "REQUEST_TOO_LARGE", f"Request body exceeds {limit} bytes")
        await response(scope, receive, send)
