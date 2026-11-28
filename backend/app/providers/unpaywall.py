from __future__ import annotations

import json

from app.core.config import get_settings
from app.ingestion.normalizer import normalize_doi
from app.providers.base import OALocation, ProviderError
from app.providers.http import ProviderHTTP


class UnpaywallAdapter:
    name = "unpaywall"

    def __init__(self, http: ProviderHTTP | None = None) -> None:
        self.http = http or ProviderHTTP(name=self.name)

    @staticmethod
    def configured() -> bool:
        """Unpaywall requires a real contact address; none is ever made up."""
        return bool(get_settings().unpaywall_email)

    async def fetch_oa(self, raw_doi: str) -> OALocation | None:
        """Open-access location for a DOI, or None when Unpaywall does not know it."""
        doi = normalize_doi(raw_doi)
        if not doi:
            return None
        if not self.configured():
            raise ProviderError(self.name, "UNPAYWALL_EMAIL is not set")

        try:
            body = await self.http.get_text(
                f"https://api.unpaywall.org/v2/{doi}",
                {"email": get_settings().unpaywall_email},
                ttl_seconds=86400,
            )
        except ProviderError as exc:
            if exc.status_code == 404:
                return None
            raise
        try:
            data = json.loads(body)
        except json.JSONDecodeError as exc:
            raise ProviderError(self.name, "response was not JSON") from exc

        best = data.get("best_oa_location") or {}
        return OALocation(
            doi=doi,
            is_oa=bool(data.get("is_oa", False)),
            pdf_url=best.get("url_for_pdf") or best.get("url"),
            license=best.get("license"),
        )
