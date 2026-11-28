"""Bibliographic coupling and co-citation (PAPERTRAIL.md 7.1 B)."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

# One identity per cited work, whether or not it is in the library.
_TARGET = "coalesce(r.cited_paper_id::text, r.doi_fallback, r.provider_ref_id)"


@dataclass
class CitationLink:
    score: float = 0.0
    shared_references: int = 0
    shared_with: str | None = None  # title of the seed sharing the most references
    cocitations: int = 0
    cocited_with: str | None = None


async def citation_links(db: AsyncSession, seeds: list[str], limit: int) -> dict[str, CitationLink]:
    """Papers related to the seeds by citations. Scores are shared counts divided by
    the geometric mean of the two totals, so they lie between 0 and 1."""
    if not seeds:
        return {}
    links: dict[str, CitationLink] = {}

    coupling = await db.execute(
        text(
            f"""
            WITH refs AS (
                SELECT DISTINCT r.citing_paper_id AS paper, {_TARGET} AS target
                FROM paper_references r
            ), shared AS (
                SELECT c.paper, s.paper AS seed, count(*) AS common
                FROM refs s JOIN refs c ON c.target = s.target AND c.paper <> s.paper
                WHERE s.paper = ANY(CAST(:seeds AS uuid[]))
                  AND NOT c.paper = ANY(CAST(:seeds AS uuid[]))
                GROUP BY c.paper, s.paper
            ), totals AS (
                SELECT paper, count(*) AS total FROM refs GROUP BY paper
            )
            SELECT shared.paper, p.title AS seed_title, shared.common,
                   shared.common / sqrt(a.total::float8 * b.total) AS score
            FROM shared
            JOIN totals a ON a.paper = shared.paper
            JOIN totals b ON b.paper = shared.seed
            JOIN papers p ON p.id = shared.seed
            ORDER BY score DESC, shared.paper
            LIMIT :limit
            """  # noqa: S608
        ),
        {"seeds": seeds, "limit": limit},
    )
    for row in coupling:
        link = links.setdefault(str(row.paper), CitationLink())
        if row.score > link.score:
            link.score = float(row.score)
        if row.common > link.shared_references:
            link.shared_references, link.shared_with = int(row.common), row.seed_title

    cocited = await db.execute(
        text(
            """
            WITH cites AS (
                SELECT DISTINCT citing_paper_id AS source, cited_paper_id AS paper
                FROM paper_references WHERE cited_paper_id IS NOT NULL
            ), together AS (
                SELECT c.paper, s.paper AS seed, count(*) AS common
                FROM cites s JOIN cites c ON c.source = s.source AND c.paper <> s.paper
                WHERE s.paper = ANY(CAST(:seeds AS uuid[]))
                  AND NOT c.paper = ANY(CAST(:seeds AS uuid[]))
                GROUP BY c.paper, s.paper
            ), totals AS (
                SELECT paper, count(*) AS total FROM cites GROUP BY paper
            )
            SELECT together.paper, p.title AS seed_title, together.common,
                   together.common / sqrt(a.total::float8 * b.total) AS score
            FROM together
            JOIN totals a ON a.paper = together.paper
            JOIN totals b ON b.paper = together.seed
            JOIN papers p ON p.id = together.seed
            ORDER BY score DESC, together.paper
            LIMIT :limit
            """
        ),
        {"seeds": seeds, "limit": limit},
    )
    for row in cocited:
        link = links.setdefault(str(row.paper), CitationLink())
        if row.score > link.score:
            link.score = float(row.score)
        if row.common > link.cocitations:
            link.cocitations, link.cocited_with = int(row.common), row.seed_title
    return links
