"""Download a PDF without letting the URL, or a redirect, reach anything private.

Redirects are followed by hand and re-validated. Each connection goes to the address
that was checked, while TLS still verifies the hostname, so a second DNS answer
cannot redirect the request. The body is streamed to disk under a size cap.
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urljoin

import httpx
import structlog

from app.core.security import (
    Resolver,
    resolve_public_address,
    system_resolver,
    validate_pdf_url,
)

logger = structlog.get_logger(__name__)

MAX_PDF_BYTES = 52_428_800
MAX_REDIRECTS = 3
_REDIRECTS = {301, 302, 303, 307, 308}
_MAGIC = b"%PDF-"
USER_AGENT = "PaperTrail/0.3 (research document fetcher)"


class DownloadError(Exception):
    """The file could not be fetched. `retryable` marks transient failures."""

    def __init__(self, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable


@dataclass(frozen=True)
class DownloadedPdf:
    path: Path
    sha256: str
    size: int
    final_url: str


async def download_pdf(
    url: str,
    directory: Path,
    *,
    require_allowlist: bool = True,
    max_bytes: int = MAX_PDF_BYTES,
    resolver: Resolver = system_resolver,
    transport: httpx.AsyncBaseTransport | None = None,
) -> DownloadedPdf:
    """Raises SSRFError for a forbidden address and DownloadError otherwise."""
    # trust_env=False: a proxy from the environment would bypass the pinned address.
    async with httpx.AsyncClient(
        timeout=60.0, follow_redirects=False, trust_env=False, transport=transport
    ) as client:
        current = url
        for _ in range(MAX_REDIRECTS + 1):
            validate_pdf_url(current, require_allowlist=require_allowlist)
            target = httpx.URL(current)
            hostname = target.host
            address = await resolve_public_address(hostname, resolver)
            request = client.build_request(
                "GET",
                target.copy_with(host=address),
                headers={"Host": hostname, "User-Agent": USER_AGENT},
                extensions={"sni_hostname": hostname},
            )
            try:
                response = await client.send(request, stream=True)
                try:
                    if response.status_code in _REDIRECTS:
                        location = response.headers.get("location")
                        if not location:
                            raise DownloadError("redirect without a location")
                        # Relative to the hostname URL, not the pinned address.
                        current = urljoin(current, location)
                        continue
                    return await _save(response, current, directory, max_bytes)
                finally:
                    await response.aclose()
            except httpx.HTTPError as exc:
                raise DownloadError(
                    f"request failed: {type(exc).__name__}", retryable=True
                ) from exc
    raise DownloadError(f"more than {MAX_REDIRECTS} redirects")


async def _save(
    response: httpx.Response, url: str, directory: Path, max_bytes: int
) -> DownloadedPdf:
    status = response.status_code
    if status != 200:
        raise DownloadError(
            f"server returned HTTP {status}", retryable=status in {429} or status >= 500
        )
    content_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
    if content_type != "application/pdf":
        raise DownloadError(f"content type is '{content_type}', not application/pdf")

    path = directory / f"{uuid.uuid4().hex}.pdf"
    digest = hashlib.sha256()
    size = 0
    head = b""
    complete = False
    try:
        with path.open("wb") as handle:
            async for block in response.aiter_bytes():
                size += len(block)
                if size > max_bytes:
                    raise DownloadError(f"file exceeds the size limit of {max_bytes} bytes")
                if len(head) < len(_MAGIC):
                    head += block[: len(_MAGIC) - len(head)]
                    if len(head) == len(_MAGIC) and head != _MAGIC:
                        raise DownloadError("file is not a PDF")
                digest.update(block)
                handle.write(block)
        if head != _MAGIC:
            raise DownloadError("file is not a PDF")
        complete = True
    finally:
        if not complete:
            path.unlink(missing_ok=True)
    logger.info("pdf_downloaded", url=url, size=size)
    return DownloadedPdf(path=path, sha256=digest.hexdigest(), size=size, final_url=url)
