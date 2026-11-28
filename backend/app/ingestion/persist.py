"""The single place papers are written: search, ingestion jobs and the harvester use it.

A paper is matched, in order, by DOI, then normalized title + first author + year, then
(provider, provider_id). A match gains a source record and fills only empty fields.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.ingestion.normalizer import normalize_doi, normalize_title
from app.outbox.indexing_queue import enqueue
from app.providers.base import NormalizedPaper

logger = structlog.get_logger(__name__)

MAX_TOPICS = 5


@dataclass(frozen=True)
class PersistResult:
    paper_id: str
    created: bool
    matched_by: str | None = None  # "doi", "title_author_year" or "provider_id"


@dataclass
class BatchOutcome:
    stored: list[tuple[NormalizedPaper, PersistResult]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def inserted(self) -> int:
        return sum(result.created for _, result in self.stored)

    @property
    def updated(self) -> int:
        return len(self.stored) - self.inserted


def _clean(value: str | None) -> str | None:
    """PostgreSQL text cannot hold NUL bytes; blank strings mean "not supplied"."""
    if value is None:
        return None
    return value.replace("\x00", "").strip() or None


def _clean_year(year: int | None) -> int | None:
    return year if year is not None and 1000 < year <= 2100 else None


def first_author_family(paper: NormalizedPaper) -> str | None:
    ordered = sorted(paper.authors, key=lambda author: author.position)
    if not ordered:
        return None
    family = _clean(ordered[0].family_name)
    return family.lower() if family else None


def identity_keys(paper: NormalizedPaper) -> list[str]:
    """Every key under which another writer could be storing the same paper."""
    keys = [f"source:{paper.source_provider}:{paper.provider_id}"]
    doi = normalize_doi(paper.doi)
    if doi:
        keys.append(f"doi:{doi}")
    title, family = normalize_title(paper.title), first_author_family(paper)
    if title and family and paper.year is not None:
        keys.append(f"title:{title}:{family}:{paper.year}")
    return sorted(keys)


async def _find_existing(db: AsyncSession, paper: NormalizedPaper) -> tuple[str, str] | None:
    """The best match in one query. A missing key is NULL and so matches nothing."""
    found = await db.execute(
        text(
            """
            SELECT id, strategy FROM (
                SELECT id, 'doi' AS strategy, 1 AS priority
                FROM papers WHERE doi = CAST(:doi AS text)
                UNION ALL
                (
                    SELECT p.id, 'title_author_year', 2
                    FROM papers p
                    JOIN paper_authors pa ON pa.paper_id = p.id AND pa.position = 1
                    JOIN authors a ON a.id = pa.author_id
                    WHERE public.normalize_title(p.title) = CAST(:title AS text)
                      AND p.year = CAST(:year AS int)
                      AND lower(a.family_name) = CAST(:family AS text)
                    ORDER BY p.created_at
                    LIMIT 1
                )
                UNION ALL
                SELECT paper_id, 'provider_id', 3
                FROM paper_sources
                WHERE provider = :provider AND provider_id = :provider_id
            ) AS matches
            ORDER BY priority
            LIMIT 1
            """
        ),
        {
            "doi": normalize_doi(paper.doi),
            "title": normalize_title(paper.title) or None,
            "year": _clean_year(paper.year),
            "family": first_author_family(paper),
            "provider": paper.source_provider,
            "provider_id": paper.provider_id,
        },
    )
    row = found.first()
    return None if row is None else (str(row.id), str(row.strategy))


def _paper_values(paper: NormalizedPaper) -> dict[str, object]:
    abstract = _clean(paper.abstract)
    return {
        "doi": normalize_doi(paper.doi),
        "title": _clean(paper.title),
        "abstract": abstract,
        "year": _clean_year(paper.year),
        "venue": _clean(paper.venue),
        "volume": _clean(paper.volume),
        "issue": _clean(paper.issue),
        "pages": _clean(paper.pages),
        "open_access": paper.open_access,
        "oa_url": _clean(paper.oa_url),
        "has_abstract": abstract is not None,
        "has_references": bool(paper.reference_ids or paper.reference_dois),
    }


async def _insert_paper(db: AsyncSession, values: dict[str, object]) -> str:
    paper_id = str(uuid.uuid4())
    await db.execute(
        text(
            """
            INSERT INTO papers (
                id, doi, title, abstract, year, venue, volume, issue, pages,
                open_access, oa_url, has_abstract, has_references
            )
            VALUES (
                :id, :doi, :title, :abstract, :year, :venue, :volume, :issue, :pages,
                :open_access, :oa_url, :has_abstract, :has_references
            )
            """
        ),
        {"id": paper_id, **values},
    )
    return paper_id


async def _fill_missing(db: AsyncSession, paper_id: str, values: dict[str, object]) -> bool:
    """Fill empty columns only. Returns True when a field the search index uses changed."""
    params = {key: value for key, value in values.items() if key != "title"}
    row = await db.execute(
        text(
            """
            WITH old AS (
                SELECT id, doi, abstract, year, open_access, has_abstract
                FROM papers WHERE id = :id FOR UPDATE
            )
            UPDATE papers p SET
                doi = COALESCE(
                    p.doi,
                    CASE WHEN NOT EXISTS (
                        SELECT 1 FROM papers other WHERE other.doi = CAST(:doi AS text)
                    ) THEN CAST(:doi AS text) END
                ),
                abstract       = COALESCE(p.abstract, :abstract),
                year           = COALESCE(p.year, :year),
                venue          = COALESCE(p.venue, :venue),
                volume         = COALESCE(p.volume, :volume),
                issue          = COALESCE(p.issue, :issue),
                pages          = COALESCE(p.pages, :pages),
                oa_url         = COALESCE(p.oa_url, :oa_url),
                open_access    = p.open_access OR :open_access,
                has_abstract   = p.has_abstract OR :has_abstract,
                has_references = p.has_references OR :has_references,
                updated_at     = now()
            FROM old
            WHERE p.id = old.id
            RETURNING (p.doi, p.abstract, p.year, p.open_access, p.has_abstract)
                IS DISTINCT FROM
                (old.doi, old.abstract, old.year, old.open_access, old.has_abstract)
            """
        ),
        {"id": paper_id, **params},
    )
    return bool(row.scalar_one())


async def _upsert_source(db: AsyncSession, paper_id: str, paper: NormalizedPaper) -> bool:
    """Returns True when this provider record is new."""
    # JSON escapes NUL as \u0000, which jsonb rejects.
    raw = json.dumps(paper.raw_metadata, default=str).replace("\\u0000", "")
    row = await db.execute(
        text(
            """
            INSERT INTO paper_sources (paper_id, provider, provider_id, raw_metadata, fetched_at)
            VALUES (:paper_id, :provider, :provider_id, CAST(:raw AS jsonb), :fetched_at)
            ON CONFLICT (provider, provider_id) DO UPDATE
                SET raw_metadata = EXCLUDED.raw_metadata, fetched_at = EXCLUDED.fetched_at
            RETURNING xmax = 0
            """
        ),
        {
            "paper_id": paper_id,
            "provider": paper.source_provider,
            "provider_id": paper.provider_id,
            "raw": raw,
            "fetched_at": paper.fetched_at,
        },
    )
    return bool(row.scalar_one())


async def _add_authors(db: AsyncSession, paper_id: str, paper: NormalizedPaper) -> None:
    """Authors are matched by ORCID only; without one each paper gets its own record.

    One statement for the whole author list: some papers have hundreds of authors.
    """
    ordered = sorted(paper.authors, key=lambda author: author.position)
    named = [author for author in ordered if _clean(author.name)]
    rows: list[dict[str, object]] = []
    seen_orcids: set[str] = set()
    for position, author in enumerate(named, start=1):
        orcid = _clean(author.orcid)
        if orcid:
            # One upsert cannot touch the same row twice.
            if orcid in seen_orcids:
                continue
            seen_orcids.add(orcid)
        rows.append(
            {
                "id": str(uuid.uuid4()),
                "name": _clean(author.name),
                "family_name": _clean(author.family_name),
                "orcid": orcid,
                "position": position,
            }
        )
    if not rows:
        return
    # The no-op update makes RETURNING yield the existing id for a known ORCID.
    await db.execute(
        text(
            """
            WITH input AS (
                SELECT * FROM jsonb_to_recordset(CAST(:authors AS jsonb))
                    AS x(id uuid, name text, family_name text, orcid text, position int)
            ), stored AS (
                INSERT INTO authors (id, name, family_name, orcid)
                SELECT id, name, family_name, orcid FROM input
                ON CONFLICT (orcid) WHERE orcid IS NOT NULL
                    DO UPDATE SET orcid = EXCLUDED.orcid
                RETURNING id, orcid
            )
            INSERT INTO paper_authors (paper_id, author_id, position)
            SELECT CAST(:paper_id AS uuid), stored.id, input.position
            FROM input
            JOIN stored ON stored.id = input.id OR stored.orcid = input.orcid
            ON CONFLICT DO NOTHING
            """
        ),
        {"paper_id": paper_id, "authors": json.dumps(rows)},
    )


async def _has_authors(db: AsyncSession, paper_id: str) -> bool:
    found = await db.execute(
        text("SELECT EXISTS (SELECT 1 FROM paper_authors WHERE paper_id = :id)"), {"id": paper_id}
    )
    return bool(found.scalar())


async def _add_topics(db: AsyncSession, paper_id: str, paper: NormalizedPaper) -> None:
    topics = [topic for raw in paper.topics[:MAX_TOPICS] if (topic := _clean(raw))]
    if not topics:
        return
    await db.execute(
        text(
            """
            INSERT INTO paper_topics (paper_id, topic, source)
            VALUES (:paper_id, :topic, :source)
            ON CONFLICT DO NOTHING
            """
        ),
        [
            {"paper_id": paper_id, "topic": topic, "source": paper.source_provider}
            for topic in topics
        ],
    )


async def _add_references(db: AsyncSession, paper_id: str, paper: NormalizedPaper) -> None:
    own_doi = normalize_doi(paper.doi)
    targets: list[tuple[str | None, str | None]] = [
        (ref_id, None) for ref_id in paper.reference_ids if ref_id != paper.provider_id
    ]
    targets += [
        (None, doi)
        for raw in paper.reference_dois
        if (doi := normalize_doi(raw)) and doi != own_doi
    ]
    if not targets:
        return
    await db.execute(
        text(
            """
            INSERT INTO paper_references
                (citing_paper_id, provider_ref_id, doi_fallback, source)
            VALUES (:paper_id, :ref_id, :doi, :source)
            ON CONFLICT DO NOTHING
            """
        ),
        [
            {"paper_id": paper_id, "ref_id": ref_id, "doi": doi, "source": paper.source_provider}
            for ref_id, doi in targets
        ],
    )


async def persist_paper(db: AsyncSession, paper: NormalizedPaper) -> PersistResult:
    """Insert or merge one paper inside the caller's transaction. Idempotent."""
    if not _clean(paper.title) or not _clean(paper.provider_id):
        raise ValueError("a paper needs a title and a provider id")

    # Serializes concurrent writers of the same paper until this transaction ends.
    # The keys are sorted, and are locked in that order.
    await db.execute(
        text(
            "SELECT pg_advisory_xact_lock(hashtextextended(key, 0)) "
            "FROM unnest(CAST(:keys AS text[])) AS key"
        ),
        {"keys": identity_keys(paper)},
    )

    values = _paper_values(paper)
    match = await _find_existing(db, paper)
    if match is None:
        paper_id = await _insert_paper(db, values)
        result = PersistResult(paper_id, created=True)
        needs_indexing = True
    else:
        paper_id, matched_by = match
        needs_indexing = await _fill_missing(db, paper_id, values)
        result = PersistResult(paper_id, created=False, matched_by=matched_by)
        if matched_by != "provider_id":
            logger.info(
                "paper_merged",
                paper_id=paper_id,
                strategy=matched_by,
                provider=paper.source_provider,
                provider_id=paper.provider_id,
            )

    # A new provider changes the indexed list of sources.
    if await _upsert_source(db, paper_id, paper):
        needs_indexing = True
    if result.created or not await _has_authors(db, paper_id):
        await _add_authors(db, paper_id, paper)
    await _add_topics(db, paper_id, paper)
    await _add_references(db, paper_id, paper)
    if needs_indexing:
        await enqueue(db, entity_type="paper", entity_id=paper_id)
    return result


async def persist_batch(db: AsyncSession, papers: Iterable[NormalizedPaper]) -> BatchOutcome:
    """Persist each paper in its own transaction; failures are reported, not hidden."""
    outcome = BatchOutcome()
    for paper in papers:
        try:
            result = await persist_paper(db, paper)
            await db.commit()
        except Exception as exc:
            await db.rollback()
            logger.warning(
                "paper_persist_failed",
                provider=paper.source_provider,
                provider_id=paper.provider_id,
                error=str(exc),
            )
            outcome.errors.append(
                f"{paper.source_provider}:{paper.provider_id}: {type(exc).__name__}"
            )
        else:
            outcome.stored.append((paper, result))
    return outcome
