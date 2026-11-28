"""Test papers. All values are invented test data, used only against a throwaway database."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.providers.base import NormalizedAuthor, NormalizedPaper


def author(name: str, position: int = 1, orcid: str | None = None) -> NormalizedAuthor:
    return NormalizedAuthor(
        name=name,
        family_name=name.split()[-1],
        orcid=orcid,
        institution=None,
        position=position,
    )


def paper(provider_id: str = "W1", provider: str = "openalex", **overrides: Any) -> NormalizedPaper:
    values: dict[str, Any] = {
        "doi": None,
        "title": "Attention Mechanisms: A Study",
        "abstract": "An abstract.",
        "year": 2024,
        "venue": "Test Venue",
        "volume": None,
        "issue": None,
        "pages": None,
        "open_access": False,
        "oa_url": None,
        "access_license": None,
        "authors": [author("Ada Lovelace")],
        "topics": ["Testing"],
        "reference_dois": [],
        "source_provider": provider,
        "provider_id": provider_id,
        "raw_metadata": {"id": provider_id},
        "fetched_at": datetime.now(UTC),
        "has_abstract": True,
        "has_references": False,
        "has_full_text_url": False,
    }
    values.update(overrides)
    return NormalizedPaper(**values)


async def count(db: AsyncSession, table: str) -> int:
    result = await db.execute(text(f"SELECT count(*) FROM {table}"))
    return int(result.scalar_one())
