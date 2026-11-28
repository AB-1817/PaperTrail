from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol


@dataclass
class NormalizedAuthor:
    name: str
    family_name: str | None
    orcid: str | None
    institution: str | None
    position: int


@dataclass
class NormalizedPaper:
    doi: str | None
    title: str
    abstract: str | None
    year: int | None
    venue: str | None
    volume: str | None
    issue: str | None
    pages: str | None
    open_access: bool
    oa_url: str | None
    access_license: str | None
    authors: list[NormalizedAuthor]
    topics: list[str]
    reference_dois: list[str]
    source_provider: str
    provider_id: str
    raw_metadata: dict[str, object]
    fetched_at: datetime
    has_abstract: bool
    has_references: bool
    has_full_text_url: bool
    # Provider-native ids of cited works, for providers that do not list DOIs.
    reference_ids: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class RawReference:
    """A cited or citing work as a provider describes it."""

    provider_id: str | None
    doi: str | None


@dataclass
class OALocation:
    doi: str
    is_oa: bool
    pdf_url: str | None
    license: str | None


class ProviderAdapter(Protocol):
    name: str

    async def search(self, query: str, limit: int = 20) -> list[NormalizedPaper]: ...


class CitationProvider(Protocol):
    """Providers that expose citation links (OpenAlex, Semantic Scholar)."""

    name: str

    async def fetch_references(self, provider_id: str) -> list[RawReference]: ...

    async def fetch_citations(self, provider_id: str, limit: int = 100) -> list[RawReference]: ...


class ProviderError(Exception):
    """A provider call failed. Never converted into an empty result silently."""

    def __init__(self, provider: str, message: str, status_code: int | None = None) -> None:
        super().__init__(f"{provider}: {message}")
        self.provider = provider
        self.status_code = status_code


class RateLimitedError(ProviderError):
    """No request slot became free within the allowed wait."""

    def __init__(self, provider: str) -> None:
        super().__init__(provider, "rate limit wait exceeded", 429)


class BudgetExhaustedError(ProviderError):
    """The provider's daily allowance is used up; retry after `reset_seconds`."""

    def __init__(self, provider: str, reset_seconds: int) -> None:
        super().__init__(provider, f"daily budget exhausted, resets in {reset_seconds}s", 429)
        self.reset_seconds = reset_seconds


_NAME_SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "phd"}


def family_name_from(display_name: str) -> str | None:
    """The family name in "Given Family" or "Family, Given", ignoring suffixes."""

    def words(part: str) -> list[str]:
        return [w for w in part.split() if w.rstrip(".").lower() not in _NAME_SUFFIXES]

    before, _, after = display_name.partition(",")
    if words(before) and words(after):
        return words(before)[-1]
    parts = words(display_name.replace(",", " "))
    return parts[-1] if parts else None
