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
    doi = normalize_doi(paper.doi)
    if doi:
        found = await db.execute(text("SELECT id FROM papers WHERE doi = :doi"), {"doi": doi})
        if (paper_id := found.scalar()) is not None:
            return str(paper_id), "doi"

    title, family = normalize_title(paper.title), first_author_family(paper)
    year = _clean_year(paper.year)
    if title and family and year is not None:
        found = await db.execute(
            text(
                """
                SELECT p.id
                FROM papers p
                JOIN paper_authors pa ON pa.paper_id = p.id AND pa.position = 1
                JOIN authors a ON a.id = pa.author_id
                WHERE public.normalize_title(p.title) = :title
                  AND p.year = :year
                  AND lower(a.family_name) = :family
                ORDER BY p.created_at
                LIMIT 1
                """
            ),
            {"title": title, "year": year, "family": family},
        )
        if (paper_id := found.scalar()) is not None:
            return str(paper_id), "title_author_year"

    found = await db.execute(
        text(
            "SELECT paper_id FROM paper_sources "
            "WHERE provider = :provider AND provider_id = :provider_id"
        ),
        {"provider": paper.source_provider, "provider_id": paper.provider_id},
    )
    if (paper_id := found.scalar()) is not None:
        return str(paper_id), "provider_id"
    return None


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
    """Fill empty columns only. Returns True when the paper gained an abstract."""
    row = await db.execute(
        text("SELECT abstract IS NULL FROM papers WHERE id = :id FOR UPDATE"), {"id": paper_id}
    )
    lacked_abstract = bool(row.scalar())
    params = {key: value for key, value in values.items() if key != "title"}
    await db.execute(
        text(
            """
            UPDATE papers SET
                doi = COALESCE(
                    doi,
                    CASE WHEN NOT EXISTS (
                        SELECT 1 FROM papers other WHERE other.doi = CAST(:doi AS text)
                    ) THEN CAST(:doi AS text) END
                ),
                abstract       = COALESCE(abstract, :abstract),
                year           = COALESCE(year, :year),
                venue          = COALESCE(venue, :venue),
                volume         = COALESCE(volume, :volume),
                issue          = COALESCE(issue, :issue),
                pages          = COALESCE(pages, :pages),
                oa_url         = COALESCE(oa_url, :oa_url),
                open_access    = open_access OR :open_access,
                has_abstract   = has_abstract OR :has_abstract,
                has_references = has_references OR :has_references,
                updated_at     = now()
            WHERE id = :id
            """
        ),
        {"id": paper_id, **params},
    )
    return lacked_abstract and values["abstract"] is not None


async def _upsert_source(db: AsyncSession, paper_id: str, paper: NormalizedPaper) -> None:
    # JSON escapes NUL as \u0000, which jsonb rejects.
    raw = json.dumps(paper.raw_metadata, default=str).replace("\\u0000", "")
    await db.execute(
        text(
            """
            INSERT INTO paper_sources (paper_id, provider, provider_id, raw_metadata, fetched_at)
            VALUES (:paper_id, :provider, :provider_id, CAST(:raw AS jsonb), :fetched_at)
            ON CONFLICT (provider, provider_id) DO UPDATE
                SET raw_metadata = EXCLUDED.raw_metadata, fetched_at = EXCLUDED.fetched_at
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


async def _add_authors(db: AsyncSession, paper_id: str, paper: NormalizedPaper) -> None:
    """Authors are matched by ORCID only; without one each paper gets its own record."""
    has_authors = await db.execute(
        text("SELECT EXISTS (SELECT 1 FROM paper_authors WHERE paper_id = :id)"), {"id": paper_id}
    )
    if has_authors.scalar():
        return
    ordered = sorted(paper.authors, key=lambda author: author.position)
    named = [author for author in ordered if _clean(author.name)]
    for position, author in enumerate(named, start=1):
        # The no-op update makes RETURNING yield the existing id for a known ORCID.
        row = await db.execute(
            text(
                """
                INSERT INTO authors (id, name, family_name, orcid)
                VALUES (:id, :name, :family_name, :orcid)
                ON CONFLICT (orcid) WHERE orcid IS NOT NULL
                    DO UPDATE SET orcid = EXCLUDED.orcid
                RETURNING id
                """
            ),
            {
                "id": str(uuid.uuid4()),
                "name": _clean(author.name),
                "family_name": _clean(author.family_name),
                "orcid": _clean(author.orcid),
            },
        )
        await db.execute(
            text(
                """
                INSERT INTO paper_authors (paper_id, author_id, position)
                VALUES (:paper_id, :author_id, :position)
                ON CONFLICT DO NOTHING
                """
            ),
            {"paper_id": paper_id, "author_id": str(row.scalar_one()), "position": position},
        )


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
    for key in identity_keys(paper):
        await db.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": key}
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

    await _upsert_source(db, paper_id, paper)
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
