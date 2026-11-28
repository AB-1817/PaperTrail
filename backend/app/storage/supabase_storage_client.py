from __future__ import annotations

import httpx
import structlog

from app.core.config import get_settings

logger = structlog.get_logger(__name__)


class StorageError(Exception):
    """Supabase Storage rejected or did not receive a request."""

    def __init__(self, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable


class SupabaseStorageClient:
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        settings = get_settings()
        self.base_url = settings.supabase_url.rstrip("/")
        self.service_role_key = settings.supabase_service_role_key
        self.transport = transport

    def _headers(self) -> dict[str, str]:
        # `apikey` is required for the newer secret keys, which are not JWTs.
        return {
            "apikey": self.service_role_key,
            "Authorization": f"Bearer {self.service_role_key}",
        }

    async def _post(self, url: str, timeout: float, **kwargs: object) -> httpx.Response:
        headers = {**self._headers(), **kwargs.pop("headers", {})}  # type: ignore[dict-item]
        try:
            async with httpx.AsyncClient(timeout=timeout, transport=self.transport) as client:
                response = await client.post(url, headers=headers, **kwargs)  # type: ignore[arg-type]
        except httpx.HTTPError as exc:
            raise StorageError(
                f"storage unreachable: {type(exc).__name__}", retryable=True
            ) from exc
        if response.status_code >= 400:
            status = response.status_code
            raise StorageError(
                f"storage returned HTTP {status}", retryable=status == 429 or status >= 500
            )
        return response

    async def upload_pdf(self, bucket: str, path: str, content: bytes) -> str:
        """Upload PDF bytes and return the stored path, "bucket/path"."""
        await self._post(
            f"{self.base_url}/storage/v1/object/{bucket}/{path}",
            60.0,
            content=content,
            headers={
                "Content-Type": "application/pdf",
                "Cache-Control": "3600",
                "x-upsert": "true",
            },
        )
        logger.info("storage_upload_ok", bucket=bucket, path=path, size=len(content))
        return f"{bucket}/{path}"

    async def get_signed_url(self, bucket: str, path: str, expires_in: int = 3600) -> str:
        """A time-limited URL for an object in a private bucket."""
        response = await self._post(
            f"{self.base_url}/storage/v1/object/sign/{bucket}/{path}",
            10.0,
            json={"expiresIn": expires_in},
        )
        return f"{self.base_url}/storage/v1{response.json()['signedURL']}"
