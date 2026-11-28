"""Load the test fixture through the application's own persistence code.

Usage: seed.py <fixture.json>, with the backend settings in the environment.
"""

from __future__ import annotations

import asyncio
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

from app.core.db import AsyncSessionLocal, engine
from app.ingestion.persist import persist_batch
from app.ingestion.references import resolve_cited_papers
from app.providers.base import NormalizedAuthor, NormalizedPaper


def to_paper(item: dict) -> NormalizedPaper:
    authors = [
        NormalizedAuthor(
            name=a["name"],
            family_name=a["family_name"],
            orcid=a["orcid"],
            institution=None,
            position=a["position"],
        )
        for a in item.pop("authors")
    ]
    return NormalizedPaper(
        **item,
        authors=authors,
        access_license=None,
        raw_metadata={},
        fetched_at=datetime.now(UTC),
        has_abstract=bool(item["abstract"]),
        has_references=bool(item["reference_dois"] or item["reference_ids"]),
        has_full_text_url=bool(item["oa_url"]),
    )


async def main(path: Path) -> None:
    records = json.loads(path.read_text(encoding="utf-8"))["papers"]
    async with AsyncSessionLocal() as db:
        outcome = await persist_batch(db, [to_paper(item) for item in records])
        linked = await resolve_cited_papers(db)
    await engine.dispose()
    if outcome.errors:
        raise SystemExit(f"seeding failed: {outcome.errors}")
    sys.stdout.write(f"seeded {outcome.inserted} papers, {linked} citation links\n")


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1])))
