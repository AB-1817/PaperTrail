"""Recommendations from embeddings, citations, topics and publication year.

Every number in an explanation comes from the computation that ranked the paper.
"""

from __future__ import annotations

import json
import math
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from qdrant_client import models
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.recommendations.citations import CitationLink, citation_links
from app.recommendations.config import RecommendationConfig
from app.search.index import ABSTRACTS, DENSE, IndexUnavailableError, VectorIndex

COLD_START_MESSAGE = "Recent open-access papers. Save at least {n} papers for personal results."
_DISMISSED = ("dismiss", "not_relevant")


@dataclass
class Recommendations:
    strategy: str
    items: list[dict[str, Any]] = field(default_factory=list)
    cold_start: bool = False
    message: str | None = None
    inputs: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SavedPaper:
    id: str
    weight: float


def interest_weight(age_days: float, status: str | None, config: RecommendationConfig) -> float:
    """Recency decays by half every `interest_half_life_days`."""
    decay = math.pow(0.5, max(age_days, 0.0) / config.interest_half_life_days)
    return decay * config.status_weights.get(status or "", config.unread_weight)


def recency_score(year: int | None, current_year: int, config: RecommendationConfig) -> float:
    if year is None:
        return 0.0
    age = max(current_year - year, 0)
    return math.pow(0.5, age / config.publication_half_life_years)


def _unit(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vector))
    return [v / norm for v in vector] if norm else vector


def _dot(left: list[float], right: list[float]) -> float:
    return sum(a * b for a, b in zip(left, right, strict=True))


def mmr(
    scored: list[tuple[str, float]],
    vectors: dict[str, list[float]],
    diversity: float,
    limit: int,
) -> list[str]:
    """Maximal Marginal Relevance over unit embeddings."""
    remaining = dict(scored)
    chosen: list[str] = []
    while remaining and len(chosen) < limit:

        def value(key: str) -> float:
            similarity = max(
                (
                    _dot(vectors[key], vectors[other])
                    for other in chosen
                    if key in vectors and other in vectors
                ),
                default=0.0,
            )
            return (1 - diversity) * remaining[key] - diversity * similarity

        best = max(sorted(remaining), key=value)
        chosen.append(best)
        del remaining[best]
    return chosen


async def _vectors(index: VectorIndex, ids: list[str]) -> dict[str, list[float]]:
    if not ids:
        return {}
    try:
        if not await index.client.collection_exists(index.collection(ABSTRACTS)):
            return {}
        points = await index.client.retrieve(
            index.collection(ABSTRACTS), ids, with_vectors=[DENSE], with_payload=False
        )
    except Exception as exc:
        raise IndexUnavailableError(f"Search index error: {exc}") from exc
    found: dict[str, list[float]] = {}
    for point in points:
        vector = point.vector.get(DENSE) if isinstance(point.vector, dict) else None
        if isinstance(vector, list):
            found[str(point.id)] = _unit([float(v) for v in vector])  # type: ignore[arg-type]
    return found


async def _excluded(db: AsyncSession, user_id: str) -> set[str]:
    """Saved and dismissed papers, and any paper with the same DOI as one of those."""
    rows = await db.execute(
        text(
            """
            WITH seen AS (
                SELECT paper_id FROM saved_papers WHERE user_id = :user
                UNION
                SELECT paper_id FROM recommendation_events
                WHERE user_id = :user AND event_type = ANY(:dismissed)
            )
            SELECT paper_id FROM seen
            UNION
            SELECT twin.id FROM seen
            JOIN papers p ON p.id = seen.paper_id AND p.doi IS NOT NULL
            JOIN papers twin ON lower(twin.doi) = lower(p.doi)
            """
        ),
        {"user": user_id, "dismissed": list(_DISMISSED)},
    )
    return {str(value) for value in rows.scalars()}


async def _saved(db: AsyncSession, user_id: str, config: RecommendationConfig) -> list[SavedPaper]:
    rows = await db.execute(
        text(
            """
            SELECT s.paper_id, s.saved_at, r.status
            FROM saved_papers s
            LEFT JOIN reading_progress r
                ON r.paper_id = s.paper_id AND r.user_id = s.user_id
            WHERE s.user_id = :user
            ORDER BY s.saved_at DESC
            LIMIT 200
            """
        ),
        {"user": user_id},
    )
    now = datetime.now(UTC)
    return [
        SavedPaper(
            str(r.paper_id),
            interest_weight((now - r.saved_at).total_seconds() / 86400, r.status, config),
        )
        for r in rows
    ]


async def _metadata(db: AsyncSession, ids: list[str]) -> dict[str, dict[str, Any]]:
    if not ids:
        return {}
    rows = await db.execute(
        text(
            """
            SELECT p.id, p.title, p.year, p.venue, p.open_access,
                   ARRAY(SELECT DISTINCT lower(topic) FROM paper_topics t
                         WHERE t.paper_id = p.id) AS topics
            FROM papers p WHERE p.id = ANY(CAST(:ids AS uuid[]))
            """
        ),
        {"ids": ids},
    )
    return {str(r.id): {**r._mapping, "id": str(r.id), "topics": list(r.topics)} for r in rows}


def _explain(
    components: dict[str, float],
    config: RecommendationConfig,
    link: CitationLink | None,
    topics: list[str],
    year: int | None,
    subject: str,
) -> dict[str, Any]:
    weighted = {
        name: score * getattr(config, f"{name}_weight") for name, score in components.items()
    }
    top = max(weighted, key=lambda name: weighted[name])
    reasons = {
        "semantic": "similar_content",
        "citation": "citation_relationship",
        "topic": "shared_topics",
        "recency": "recent_publication",
    }
    details: list[str] = []
    if components.get("semantic"):
        details.append(f"Semantic similarity {components['semantic']:.2f} to {subject}")
    if link and link.shared_references:
        details.append(f"Shares {link.shared_references} references with '{link.shared_with}'")
    if link and link.cocitations:
        details.append(f"Cited together with '{link.cocited_with}' by {link.cocitations} papers")
    if topics:
        details.append("Topic overlap: " + ", ".join(topics[:5]))
    if year:
        details.append(f"Published {year}")
    return {
        "primary_reason": reasons[top],
        "details": details,
        "component_scores": {name: round(score, 4) for name, score in components.items()},
    }


async def _rank(
    db: AsyncSession,
    index: VectorIndex,
    config: RecommendationConfig,
    centre: list[float],
    seeds: list[str],
    interests: set[str],
    excluded: set[str],
    subject: str,
) -> list[dict[str, Any]]:
    banned = sorted(excluded | set(seeds))
    query_filter = models.Filter(
        must_not=[models.HasIdCondition(has_id=list(banned))] if banned else None
    )
    nearest = dict(await index.dense_search(ABSTRACTS, centre, query_filter, config.candidate_pool))
    links = await citation_links(db, seeds, config.candidate_pool)
    candidates = [i for i in dict.fromkeys([*nearest, *links]) if i not in banned]
    metadata = await _metadata(db, candidates)
    vectors = await _vectors(index, candidates)
    year = datetime.now(UTC).year

    scored: dict[str, tuple[float, dict[str, Any]]] = {}
    for paper_id, paper in metadata.items():
        similarity = nearest.get(paper_id)
        if similarity is None and paper_id in vectors:
            similarity = _dot(_unit(centre), vectors[paper_id])
        overlap = sorted(set(paper["topics"]) & interests)
        link = links.get(paper_id)
        components = {
            "semantic": max(similarity or 0.0, 0.0),
            "citation": link.score if link else 0.0,
            "topic": len(overlap) / len(paper["topics"]) if paper["topics"] else 0.0,
            "recency": recency_score(paper["year"], year, config),
        }
        total = sum(score * getattr(config, f"{name}_weight") for name, score in components.items())
        scored[paper_id] = (
            total,
            _explain(components, config, link, overlap, paper["year"], subject),
        )

    order = mmr(
        [(key, value[0]) for key, value in scored.items()],
        vectors,
        config.diversity_lambda,
        config.max_results,
    )
    return [_item(metadata[i], scored[i][0], scored[i][1]) for i in order]


def _item(paper: dict[str, Any], score: float, explanation: dict[str, Any]) -> dict[str, Any]:
    return {
        "paper_id": paper["id"],
        "title": paper["title"],
        "year": paper["year"],
        "venue": paper["venue"],
        "open_access": paper["open_access"],
        "score": round(score, 4),
        "explanation": explanation,
    }


async def _recent_open_access(
    db: AsyncSession, config: RecommendationConfig, excluded: set[str]
) -> Recommendations:
    rows = await db.execute(
        text(
            """
            SELECT id FROM papers
            WHERE open_access AND NOT id = ANY(CAST(:excluded AS uuid[]))
            ORDER BY year DESC NULLS LAST, created_at DESC, id
            LIMIT :limit
            """
        ),
        {"excluded": sorted(excluded), "limit": config.max_results},
    )
    ids = [str(v) for v in rows.scalars()]
    metadata = await _metadata(db, ids)
    year = datetime.now(UTC).year
    items = []
    for paper_id in ids:
        paper = metadata[paper_id]
        score = recency_score(paper["year"], year, config)
        items.append(
            _item(
                paper,
                score,
                {
                    "primary_reason": "recent_open_access",
                    "details": [f"Open access, published {paper['year'] or 'year unknown'}"],
                    "component_scores": {"recency": round(score, 4)},
                },
            )
        )
    return Recommendations(
        "recent_open_access",
        items,
        cold_start=True,
        message=COLD_START_MESSAGE.format(n=config.min_saved_papers),
    )


def _centre(weighted: list[tuple[list[float], float]]) -> list[float]:
    total = [0.0] * len(weighted[0][0])
    for vector, weight in weighted:
        total = [t + weight * v for t, v in zip(total, vector, strict=True)]
    return _unit(total)


async def personalized(
    db: AsyncSession,
    index: VectorIndex,
    user_id: uuid.UUID,
    config: RecommendationConfig,
) -> Recommendations:
    """Ranked papers for a user, recorded with the configuration used."""
    user = str(user_id)
    saved = await _saved(db, user, config)
    excluded = await _excluded(db, user)
    interests_row = await db.execute(
        text("SELECT interests FROM profiles WHERE id = :user"), {"user": user}
    )
    interests = {value.lower() for value in (interests_row.scalar() or [])}

    seeds = saved
    strategy, subject = "personalized", "the papers you saved"
    if len(saved) < config.min_saved_papers:
        recent = await db.execute(
            text(
                "SELECT paper_id FROM recommendation_events WHERE user_id = :user "
                "AND event_type IN ('view', 'click') ORDER BY created_at DESC LIMIT 1"
            ),
            {"user": user},
        )
        viewed = recent.scalar()
        seeds = [SavedPaper(str(viewed), 1.0)] if viewed else []
        strategy, subject = "similar_to_recently_viewed", "the paper you viewed last"

    vectors = await _vectors(index, [s.id for s in seeds])
    usable = [s for s in seeds if s.id in vectors]
    if not usable:
        result = await _recent_open_access(db, config, excluded)
    else:
        if interests or strategy == "personalized":
            metadata = await _metadata(db, [s.id for s in usable])
            interests |= {t for paper in metadata.values() for t in paper["topics"]}
        items = await _rank(
            db,
            index,
            config,
            _centre([(vectors[s.id], s.weight) for s in usable]),
            [s.id for s in usable],
            interests,
            excluded,
            subject,
        )
        result = Recommendations(strategy, items, cold_start=strategy != "personalized")
    result.inputs = {
        "seed_papers": [{"id": s.id, "weight": round(s.weight, 4)} for s in usable],
        "excluded": len(excluded),
    }
    return result


async def record_run(
    db: AsyncSession,
    user_id: uuid.UUID,
    config: RecommendationConfig,
    result: Recommendations,
) -> str:
    run_id = str(uuid.uuid4())
    await db.execute(
        text(
            """
            INSERT INTO recommendation_runs (id, user_id, strategy, config, inputs, results)
            VALUES (:id, :user, :strategy, CAST(:config AS jsonb), CAST(:inputs AS jsonb),
                    CAST(:results AS jsonb))
            """
        ),
        {
            "id": run_id,
            "user": str(user_id),
            "strategy": result.strategy,
            "config": json.dumps(config.as_dict()),
            "inputs": json.dumps(result.inputs),
            "results": json.dumps(
                [{"id": i["paper_id"], "score": i["score"]} for i in result.items]
            ),
        },
    )
    return run_id


async def similar_to_paper(
    db: AsyncSession,
    index: VectorIndex,
    paper_id: uuid.UUID,
    limit: int,
) -> Recommendations | None:
    """Nearest neighbours of one paper by embedding. None if the paper is not indexed."""
    key = str(paper_id)
    vectors = await _vectors(index, [key])
    if key not in vectors:
        return None
    title = (await _metadata(db, [key])).get(key, {}).get("title", "this paper")
    nearest = await index.dense_search(
        ABSTRACTS,
        vectors[key],
        models.Filter(must_not=[models.HasIdCondition(has_id=[key])]),
        limit,
    )
    metadata = await _metadata(db, [i for i, _ in nearest])
    items = [
        _item(
            metadata[i],
            score,
            {
                "primary_reason": "similar_content",
                "details": [f"Semantic similarity {score:.2f} to '{title}'"],
                "component_scores": {"semantic": round(score, 4)},
            },
        )
        for i, score in nearest
        if i in metadata
    ]
    return Recommendations("similar_content", items)


async def related_by_citation(db: AsyncSession, paper_id: uuid.UUID, limit: int) -> Recommendations:
    links = await citation_links(db, [str(paper_id)], limit * 2)
    metadata = await _metadata(db, list(links))
    ranked = sorted(metadata, key=lambda i: (-links[i].score, i))[:limit]
    items = []
    for i in ranked:
        link = links[i]
        details = []
        if link.shared_references:
            details.append(f"Shares {link.shared_references} references with '{link.shared_with}'")
        if link.cocitations:
            details.append(f"Cited together with it by {link.cocitations} papers")
        items.append(
            _item(
                metadata[i],
                link.score,
                {
                    "primary_reason": "citation_relationship",
                    "details": details,
                    "component_scores": {"citation": round(link.score, 4)},
                },
            )
        )
    return Recommendations(
        "citation_relationship",
        items,
        message=None if items else "No citation links to other papers in the library yet.",
    )
