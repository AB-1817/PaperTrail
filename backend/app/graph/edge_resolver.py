"""The citation graph around a paper: papers it cites, papers citing it, and topics."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.ingestion.normalizer import normalize_doi

NEIGHBOUR_LIMIT = 25  # per direction
TOPIC_LIMIT = 8
_UUID = re.compile(r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")


@dataclass(frozen=True)
class GraphFilters:
    year_from: int | None = None
    year_to: int | None = None
    topic: str | None = None


async def find_paper(db: AsyncSession, identifier: str) -> uuid.UUID | None:
    """A paper by database id or DOI."""
    if _UUID.fullmatch(identifier):
        row = await db.execute(text("SELECT id FROM papers WHERE id = :v"), {"v": identifier})
    else:
        doi = normalize_doi(identifier)
        row = await db.execute(text("SELECT id FROM papers WHERE doi = :v"), {"v": doi})
    found = row.scalar()
    return uuid.UUID(str(found)) if found else None


_NEIGHBOURS = """
    SELECT p.id
    FROM paper_references r
    JOIN papers p ON p.id = r.{other}
    WHERE r.{this} = :seed AND r.cited_paper_id IS NOT NULL AND p.id <> :seed
      AND (CAST(:year_from AS int) IS NULL OR p.year >= CAST(:year_from AS int))
      AND (CAST(:year_to AS int) IS NULL OR p.year <= CAST(:year_to AS int))
      AND (CAST(:topic AS text) IS NULL OR EXISTS (
            SELECT 1 FROM paper_topics t
            WHERE t.paper_id = p.id AND lower(t.topic) = lower(CAST(:topic AS text))))
    GROUP BY p.id, p.year
    ORDER BY p.year DESC NULLS LAST, p.id
    LIMIT :limit
"""


async def _neighbours(
    db: AsyncSession, seed: str, this: str, other: str, filters: GraphFilters
) -> list[str]:
    rows = await db.execute(
        # `this` and `other` are the two column names passed below.
        text(_NEIGHBOURS.format(this=this, other=other)),
        {
            "seed": seed,
            "year_from": filters.year_from,
            "year_to": filters.year_to,
            "topic": filters.topic,
            "limit": NEIGHBOUR_LIMIT,
        },
    )
    return [str(value) for value in rows.scalars()]


async def build_graph(
    db: AsyncSession,
    seed_id: uuid.UUID,
    filters: GraphFilters | None = None,
    existing_ids: set[str] | None = None,
) -> dict[str, Any]:
    """Nodes and edges around `seed_id`. With `existing_ids` (an expansion), only new
    nodes are returned, with every edge that touches one of them or the expanded paper."""
    filters = filters or GraphFilters()
    seed = str(seed_id)
    cited = await _neighbours(db, seed, "citing_paper_id", "cited_paper_id", filters)
    citing = await _neighbours(db, seed, "cited_paper_id", "citing_paper_id", filters)
    existing = existing_ids or set()
    paper_ids = list(dict.fromkeys([seed, *cited, *citing]))
    visible = list(dict.fromkeys([*paper_ids, *(i for i in existing if _UUID.fullmatch(i))]))

    rows = await db.execute(
        text(
            "SELECT id, title, year, venue, open_access, doi FROM papers "
            "WHERE id = ANY(CAST(:ids AS uuid[]))"
        ),
        {"ids": paper_ids},
    )
    nodes: dict[str, dict[str, Any]] = {
        str(r.id): {
            "id": str(r.id),
            "type": "paper",
            "title": r.title,
            "year": r.year,
            "venue": r.venue,
            "open_access": r.open_access,
            "doi": r.doi,
            "is_seed": str(r.id) == seed,
        }
        for r in rows
    }

    links = await db.execute(
        text(
            """
            SELECT DISTINCT citing_paper_id AS source, cited_paper_id AS target
            FROM paper_references
            WHERE citing_paper_id = ANY(CAST(:ids AS uuid[]))
              AND cited_paper_id = ANY(CAST(:ids AS uuid[]))
              AND citing_paper_id <> cited_paper_id
            ORDER BY 1, 2
            """
        ),
        {"ids": visible},
    )
    edges: list[dict[str, str]] = [
        {"source": str(r.source), "target": str(r.target), "type": "cites"}
        for r in links
        if str(r.source) in nodes or str(r.target) in nodes
    ]

    # Topics of the seed, and topics that connect at least two papers shown.
    topics = await db.execute(
        text(
            """
            SELECT lower(topic) AS topic, array_agg(DISTINCT paper_id::text) AS papers
            FROM paper_topics
            WHERE paper_id = ANY(CAST(:ids AS uuid[]))
            GROUP BY lower(topic)
            HAVING count(DISTINCT paper_id) > 1 OR bool_or(paper_id = :seed)
            ORDER BY bool_or(paper_id = :seed) DESC, count(DISTINCT paper_id) DESC, 1
            LIMIT :limit
            """
        ),
        {"ids": paper_ids, "seed": seed, "limit": TOPIC_LIMIT},
    )
    for row in topics:
        topic_id = f"topic:{row.topic}"
        nodes[topic_id] = {"id": topic_id, "type": "topic", "title": row.topic, "is_seed": False}
        edges += [
            {"source": paper, "target": topic_id, "type": "has_topic"}
            for paper in sorted(row.papers)
        ]

    unresolved = await db.execute(
        text(
            "SELECT count(*) FROM paper_references "
            "WHERE citing_paper_id = :seed AND cited_paper_id IS NULL"
        ),
        {"seed": seed},
    )
    returned = [node for key, node in nodes.items() if key not in existing]
    return {
        "seed": seed,
        "nodes": returned,
        "edges": edges,
        "isolated": not cited and not citing,
        "counts": {
            "cites": len(cited),
            "cited_by": len(citing),
            # References to works that are not in the library.
            "references_outside_library": int(unresolved.scalar_one()),
        },
    }
