"""The citation graph and recommendations on a seeded library."""

from __future__ import annotations

import uuid
from collections.abc import AsyncGenerator
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.ingestion.persist import persist_batch
from app.outbox.worker import Indexer
from app.recommendations.config import RecommendationConfig
from app.recommendations.recommender import interest_weight, mmr, recency_score
from app.search.index import VectorIndex, create_client, get_vector_index
from tests.integration.factories import paper
from tests.integration.search_support import Sessions, build_index
from tests.integration.users import api_client, make_user

# seed cites a and b; c and d cite seed; a cites b; x and y share references with a.
TITLES = {
    "seed": "graph networks for molecules",
    "a": "graph networks for proteins",
    "b": "graph networks theory",
    "c": "molecules property benchmark",
    "d": "survey of chemistry",
    "x": "protein folding method",
    "y": "image segmentation transformers",
    "lonely": "medieval history of trade",
}


@pytest_asyncio.fixture
async def library(
    db: AsyncSession, sessions: Sessions, index: VectorIndex, indexer: Indexer
) -> AsyncGenerator[dict[str, Any], None]:
    outcome = await persist_batch(
        db,
        [
            paper(
                key,
                title=title,
                abstract=title,
                year=2015 + n,
                doi=f"10.1/{key}",
                open_access=key != "y",
                topics=["Graphs"] if "graph" in title else [f"Topic {key}"],
                reference_ids=[],
            )
            for n, (key, title) in enumerate(TITLES.items())
        ],
    )
    ids = {record.provider_id: result.paper_id for record, result in outcome.stored}
    links = [
        ("seed", "a"),
        ("seed", "b"),
        ("c", "seed"),
        ("d", "seed"),
        ("a", "b"),
        ("c", "a"),
    ]
    for citing, cited in links:
        await db.execute(
            text(
                "INSERT INTO paper_references (citing_paper_id, cited_paper_id, doi_fallback, "
                "source) VALUES (:citing, :cited, :doi, 'test')"
            ),
            {"citing": ids[citing], "cited": ids[cited], "doi": f"10.1/{cited}"},
        )
    # Works outside the library: one reference of seed, shared with x.
    for citing in ("seed", "x"):
        await db.execute(
            text(
                "INSERT INTO paper_references (citing_paper_id, doi_fallback, source) "
                "VALUES (:citing, '10.9/outside', 'test')"
            ),
            {"citing": ids[citing]},
        )
    await db.commit()
    await build_index(indexer)
    user = await make_user(db)
    async with api_client(sessions, {get_vector_index: lambda: index}) as (client, sign_in):
        sign_in(user)
        yield {"client": client, "ids": ids, "user": user, "sign_in": sign_in}


def names(library: dict[str, Any], ids: list[str]) -> set[str]:
    lookup = {value: key for key, value in library["ids"].items()}
    return {lookup[i] for i in ids}


async def graph(library: dict[str, Any], paper_key: str, **params: Any) -> Any:
    response = await library["client"].get(
        f"/api/v1/graph/seed/{library['ids'][paper_key]}", params=params
    )
    return response.json()["data"]


async def test_the_graph_has_both_directions_and_topic_edges(library: dict[str, Any]) -> None:
    data = await graph(library, "seed")

    papers = [n for n in data["nodes"] if n["type"] == "paper"]
    assert names(library, [n["id"] for n in papers]) == {"seed", "a", "b", "c", "d"}
    assert data["counts"] == {"cites": 2, "cited_by": 2, "references_outside_library": 1}
    cites = [e for e in data["edges"] if e["type"] == "cites"]
    # Every citation among the papers shown, including a-b and c-a.
    assert len(cites) == 6
    topic_edges = [e for e in data["edges"] if e["type"] == "has_topic"]
    assert {e["target"] for e in topic_edges} == {"topic:graphs"}
    assert len(topic_edges) == 3
    assert [n["title"] for n in data["nodes"] if n["type"] == "topic"] == ["graphs"]


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({"year_from": 2018}, {"seed", "c", "d"}),
        ({"year_to": 2016}, {"seed", "a"}),
        ({"topic": "graphs"}, {"seed", "a", "b"}),
    ],
)
async def test_graph_filters_limit_the_neighbours(
    library: dict[str, Any], params: dict[str, Any], expected: set[str]
) -> None:
    data = await graph(library, "seed", **params)

    assert names(library, [n["id"] for n in data["nodes"] if n["type"] == "paper"]) == expected


async def test_expansion_returns_only_new_nodes(library: dict[str, Any]) -> None:
    shown = await graph(library, "a")
    existing = ",".join(n["id"] for n in shown["nodes"])

    response = await library["client"].get(
        f"/api/v1/graph/expand/{library['ids']['seed']}", params={"existing_ids": existing}
    )

    data = response.json()["data"]
    new = [n["id"] for n in data["nodes"] if n["type"] == "paper"]
    assert names(library, new) == {"d"}
    assert any(e["source"] == library["ids"]["d"] for e in data["edges"])


async def test_a_paper_without_links_is_a_single_node(library: dict[str, Any]) -> None:
    data = await graph(library, "lonely")

    assert data["isolated"] is True
    assert [n["type"] for n in data["nodes"]] == ["paper", "topic"]


async def test_the_graph_accepts_a_doi_and_reports_unknown_papers(
    library: dict[str, Any],
) -> None:
    found = await library["client"].get("/api/v1/graph/seed/10.1/seed")
    missing = await library["client"].get("/api/v1/graph/seed/10.1/nothing")

    assert found.json()["data"]["seed"] == library["ids"]["seed"]
    assert missing.status_code == 404


async def save(library: dict[str, Any], *keys: str) -> None:
    for key in keys:
        response = await library["client"].post(
            "/api/v1/workspace/saved-papers", json={"paper_id": library["ids"][key]}
        )
        assert response.status_code == 201


async def recommend(library: dict[str, Any]) -> Any:
    return (await library["client"].get("/api/v1/recommendations/personalized")).json()


async def test_cold_start_is_labelled_as_recent_open_access(library: dict[str, Any]) -> None:
    body = await recommend(library)

    assert body["meta"]["strategy"] == "recent_open_access"
    assert body["meta"]["cold_start"] is True
    assert body["meta"]["message"].startswith("Recent open-access papers")
    assert "y" not in names(library, [i["paper_id"] for i in body["data"]])
    years = [i["year"] for i in body["data"]]
    assert years == sorted(years, reverse=True)


async def test_a_viewed_paper_seeds_recommendations_before_three_saves(
    library: dict[str, Any],
) -> None:
    await library["client"].post(
        "/api/v1/recommendations/events",
        json={"paper_id": library["ids"]["a"], "event_type": "view"},
    )

    body = await recommend(library)

    assert body["meta"]["strategy"] == "similar_to_recently_viewed"
    assert "a" not in names(library, [i["paper_id"] for i in body["data"]])


async def test_personalized_results_exclude_saved_and_dismissed_and_explain_numbers(
    db: AsyncSession, library: dict[str, Any]
) -> None:
    await save(library, "seed", "a", "b")
    await library["client"].post(
        "/api/v1/recommendations/events",
        json={"paper_id": library["ids"]["lonely"], "event_type": "dismiss"},
    )

    body = await recommend(library)

    assert body["meta"]["strategy"] == "personalized" and not body["meta"]["cold_start"]
    found = names(library, [i["paper_id"] for i in body["data"]])
    assert found.isdisjoint({"seed", "a", "b", "lonely"})
    assert {"c", "d", "x"} <= found
    config = RecommendationConfig()
    for item in body["data"]:
        parts = item["explanation"]["component_scores"]
        total = sum(parts[name] * getattr(config, f"{name}_weight") for name in parts)
        assert item["score"] == pytest.approx(total, abs=1e-3)
    x = next(i for i in body["data"] if i["paper_id"] == library["ids"]["x"])
    assert any(d.startswith("Shares 1 references with") for d in x["explanation"]["details"])
    run = (await db.execute(text("SELECT * FROM recommendation_runs"))).mappings().one()
    assert str(run["id"]) == body["meta"]["run_id"]
    assert run["config"]["diversity_lambda"] == 0.3 and len(run["inputs"]["seed_papers"]) == 3
    assert len(run["results"]) == len(body["data"])


async def test_citation_and_content_recommendations(library: dict[str, Any]) -> None:
    client, ids = library["client"], library["ids"]

    cited = await client.get(f"/api/v1/recommendations/citation/{ids['seed']}")
    similar = await client.get(
        f"/api/v1/recommendations/content/{ids['seed']}", params={"limit": 2}
    )
    missing = await client.get(f"/api/v1/recommendations/content/{uuid.uuid4()}")

    related = names(library, [i["paper_id"] for i in cited.json()["data"]])
    assert "x" in related and "lonely" not in related
    assert all(0 < i["score"] <= 1 for i in cited.json()["data"])
    top = similar.json()["data"]
    assert len(top) == 2 and ids["seed"] not in [i["paper_id"] for i in top]
    assert missing.status_code == 404


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ({"event_type": "like"}, 422),
        ({"event_type": "view", "paper_id": str(uuid.uuid4())}, 404),
    ],
)
async def test_invalid_events_are_rejected(
    library: dict[str, Any], body: dict[str, str], status: int
) -> None:
    payload = {"paper_id": library["ids"]["a"], **body}

    response = await library["client"].post("/api/v1/recommendations/events", json=payload)

    assert response.status_code == status


async def test_recommendations_report_an_unreachable_index(
    db: AsyncSession, sessions: Sessions, index: VectorIndex
) -> None:
    outcome = await persist_batch(db, [paper("W1")])
    settings = index.settings.model_copy(update={"qdrant_url": "http://127.0.0.1:1"})
    client = create_client(settings)
    broken = VectorIndex(client, settings)
    async with api_client(sessions, {get_vector_index: lambda: broken}) as (api, _):
        response = await api.get(f"/api/v1/recommendations/content/{outcome.stored[0][1].paper_id}")
    await client.close()

    assert response.status_code == 503


def test_interest_decays_by_half_every_thirty_days_and_weights_status() -> None:
    config = RecommendationConfig()

    assert interest_weight(0, "read", config) == 1.0
    assert interest_weight(30, "read", config) == pytest.approx(0.5)
    assert interest_weight(60, "read", config) == pytest.approx(0.25)
    order = [interest_weight(0, s, config) for s in ("read", "reading", "to_read", None)]
    assert order == sorted(order, reverse=True)
    assert recency_score(2021, 2026, config) == pytest.approx(0.5)
    assert recency_score(None, 2026, config) == 0.0


def test_mmr_prefers_a_different_paper_over_a_near_duplicate() -> None:
    vectors = {"first": [1.0, 0.0], "twin": [1.0, 0.0], "other": [0.0, 1.0]}
    scored = [("first", 0.9), ("twin", 0.85), ("other", 0.7)]

    assert mmr(scored, vectors, diversity=0.3, limit=2) == ["first", "other"]
    assert mmr(scored, vectors, diversity=0.0, limit=2) == ["first", "twin"]
