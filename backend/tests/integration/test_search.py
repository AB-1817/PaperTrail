"""Retrieval from a real Qdrant and PostgreSQL."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from typing import Any

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from qdrant_client import models
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.db import get_db
from app.embeddings.models import ModelProvider, ModelUnavailableError, get_model_provider
from app.ingestion.persist import persist_batch
from app.main import app
from app.outbox.worker import Indexer
from app.search.filters import FilterSpec
from app.search.index import ABSTRACTS, CHUNKS, VectorIndex, create_client, get_vector_index
from app.search.retrieval import RRF_K, STRATEGIES
from app.search.service import SearchPage, paper_text, search
from tests.integration.factories import author, paper
from tests.integration.search_support import Sessions, StubModelProvider, build_index

GRAPHS = {
    "title": "Graph neural networks for molecules",
    "abstract": "Message passing over molecular graphs.",
}


@pytest_asyncio.fixture
async def corpus(db: AsyncSession, indexer: Indexer) -> dict[str, str]:
    """Three papers, stored and indexed. Returns provider id to database id."""
    records = [
        paper(
            "W1",
            year=2020,
            open_access=True,
            doi="10.1/graphs",
            authors=[author("Maria Chen")],
            topics=["Graph Learning"],
            **GRAPHS,
        ),
        paper(
            "2401.1",
            "arxiv",
            title="Protein folding with transformers",
            abstract="A preferred, preferred approach to structure prediction.",
            year=2023,
            authors=[author("Omar Haddad")],
            topics=["Biology"],
        ),
        paper(
            "W3",
            title="Retrieval augmented generation survey",
            abstract="Grounding language models with retrieved molecules of text.",
            year=2024,
            authors=[author("Li Wei")],
            topics=["Retrieval"],
        ),
    ]
    outcome = await persist_batch(db, records)
    assert outcome.errors == []
    await build_index(indexer)
    return {record.provider_id: result.paper_id for record, result in outcome.stored}


async def run(
    db: AsyncSession,
    index: VectorIndex,
    provider: ModelProvider,
    query: str,
    strategy: str = "hybrid_rrf",
    filters: FilterSpec | None = None,
    page: int = 1,
    per_page: int = 10,
) -> SearchPage:
    return await search(
        db,
        index,
        provider,
        query=query,
        strategy=strategy,
        filters=filters or FilterSpec(),
        page=page,
        per_page=per_page,
    )


async def test_collections_follow_the_specification(index: VectorIndex, indexer: Indexer) -> None:
    await indexer.prepare()

    for base in (ABSTRACTS, CHUNKS):
        info = await index.client.get_collection(index.collection(base))
        vectors = info.config.params.vectors
        assert isinstance(vectors, dict)
        assert (vectors["dense"].size, vectors["dense"].distance) == (768, models.Distance.COSINE)
        sparse = info.config.params.sparse_vectors
        assert sparse is not None and sparse["bm25"].modifier == models.Modifier.IDF
        assert (info.config.hnsw_config.m, info.config.hnsw_config.ef_construct) == (16, 100)
    abstracts = await index.client.get_collection(index.collection(ABSTRACTS))
    assert set(abstracts.payload_schema) >= {
        "paper_id",
        "doi",
        "year",
        "open_access",
        "topics",
        "source_providers",
        "has_abstract",
    }
    chunks = await index.client.get_collection(index.collection(CHUNKS))
    assert set(chunks.payload_schema) == {
        "chunk_id",
        "document_id",
        "paper_id",
        "page_number",
        "section",
        "access_type",
        "owner_id",
    }


async def test_bm25_only_returns_only_papers_with_the_terms(
    db: AsyncSession, index: VectorIndex, provider: StubModelProvider, corpus: dict[str, str]
) -> None:
    found = await run(db, index, provider, "molecular graphs", "bm25_only")

    assert [r["id"] for r in found.results] == [corpus["W1"]]
    explanation = found.results[0]["explanation"]
    assert explanation["bm25_score"] > 0 and explanation["dense_score"] is None
    assert set(found.models) == {"sparse"}


async def test_dense_only_ranks_by_vector_similarity(
    db: AsyncSession, index: VectorIndex, provider: StubModelProvider, corpus: dict[str, str]
) -> None:
    # The test encoder gives identical text an identical vector.
    query = paper_text(GRAPHS["title"], GRAPHS["abstract"])

    found = await run(db, index, provider, query, "dense_only")

    assert found.results[0]["id"] == corpus["W1"]
    assert found.results[0]["score"] == pytest.approx(1.0, abs=1e-4)
    assert found.total == 3
    assert found.results[0]["explanation"]["bm25_score"] is None


async def test_hybrid_rrf_scores_are_reciprocal_ranks_with_k_60(
    db: AsyncSession, index: VectorIndex, provider: StubModelProvider, corpus: dict[str, str]
) -> None:
    query = paper_text(GRAPHS["title"], GRAPHS["abstract"])

    found = await run(db, index, provider, query, "hybrid_rrf")

    # First in both lists.
    assert found.results[0]["id"] == corpus["W1"]
    assert found.results[0]["score"] == pytest.approx(2 / (RRF_K + 1), abs=1e-5)
    assert set(found.models) == {"sparse", "embedding"}


async def test_hybrid_rerank_orders_by_the_reranker_and_names_it(
    db: AsyncSession, index: VectorIndex, provider: StubModelProvider, corpus: dict[str, str]
) -> None:
    found = await run(db, index, provider, "molecules", "hybrid_rerank")

    assert found.results[0]["id"] == corpus["2401.1"]
    assert found.results[0]["explanation"]["rerank_score"] == 2.0
    assert found.models["reranker"] == "stub-reranker"


@pytest.mark.parametrize("strategy", STRATEGIES)
@pytest.mark.parametrize(
    ("filters", "expected"),
    [
        (FilterSpec(year_from=2023, year_to=2023), {"2401.1"}),
        (FilterSpec(open_access=True), {"W1"}),
        (FilterSpec(topics=["graph learning"]), {"W1"}),
        (FilterSpec(source_providers=["arxiv"]), {"2401.1"}),
        (FilterSpec(author="chen"), {"W1"}),
        (FilterSpec(doi="https://doi.org/10.1/GRAPHS"), {"W1"}),
        (FilterSpec(year_from=1990, year_to=1999), set()),
    ],
)
async def test_filters_are_applied_inside_the_index(
    db: AsyncSession,
    index: VectorIndex,
    provider: StubModelProvider,
    corpus: dict[str, str],
    strategy: str,
    filters: FilterSpec,
    expected: set[str],
) -> None:
    # Words from every paper, so BM25 can match whichever passes the filter.
    query = "graphs protein retrieval molecules"

    found = await run(db, index, provider, query, strategy, filters)

    assert {r["id"] for r in found.results} == {corpus[key] for key in expected}
    assert found.matching_filters == len(expected)
    assert found.indexed_papers == 3


@pytest.mark.parametrize("strategy", STRATEGIES)
async def test_the_second_page_continues_where_the_first_ended(
    db: AsyncSession,
    index: VectorIndex,
    provider: StubModelProvider,
    indexer: Indexer,
    strategy: str,
) -> None:
    records = [
        paper(f"W{n}", title=f"Attention study number {n}", abstract=f"Attention {'x ' * n}")
        for n in range(1, 26)
    ]
    await persist_batch(db, records)
    await build_index(indexer)

    pages = [await run(db, index, provider, "attention", strategy, page=page) for page in (1, 2, 3)]

    ids = [r["id"] for page in pages for r in page.results]
    assert [len(page.results) for page in pages] == [10, 10, 5]
    assert len(set(ids)) == 25
    assert {page.total for page in pages} == {25}


async def test_a_paper_deleted_from_the_database_is_reported_then_removed(
    db: AsyncSession,
    index: VectorIndex,
    provider: StubModelProvider,
    indexer: Indexer,
    corpus: dict[str, str],
) -> None:
    await db.execute(text("DELETE FROM papers WHERE id = :id"), {"id": corpus["W1"]})
    await db.commit()

    stale = await run(db, index, provider, "molecular graphs", "bm25_only")
    await build_index(indexer)
    clean = await run(db, index, provider, "molecular graphs", "bm25_only")

    assert (stale.results, stale.missing_from_database) == ([], 1)
    assert (clean.results, clean.missing_from_database, clean.indexed_papers) == ([], 0, 2)


@pytest_asyncio.fixture
async def api(
    sessions: Sessions, index: VectorIndex, provider: StubModelProvider
) -> AsyncGenerator[AsyncClient, None]:
    async def database() -> AsyncGenerator[AsyncSession, None]:
        async with sessions() as session:
            yield session

    app.dependency_overrides.update(
        {
            get_db: database,
            get_vector_index: lambda: index,
            get_model_provider: lambda: provider,
        }
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client
    app.dependency_overrides.clear()


async def search_api(api: AsyncClient, **body: Any) -> Any:
    return await api.post("/api/v1/search", json={"q": "molecular graphs", **body})


async def test_an_empty_index_is_stated_in_the_response(api: AsyncClient) -> None:
    response = await search_api(api)

    assert response.status_code == 200
    assert response.json()["data"] == []
    assert response.json()["meta"]["index_status"] == {"state": "empty", "indexed_papers": 0}


async def test_search_response_reports_index_models_and_totals(
    api: AsyncClient, corpus: dict[str, str]
) -> None:
    response = await search_api(api, strategy="hybrid_rerank", per_page=2)

    body = response.json()
    assert response.status_code == 200
    assert body["meta"]["index_status"] == {"state": "ready", "indexed_papers": 3}
    assert body["meta"]["total"] == 3 and len(body["data"]) == 2
    assert body["meta"]["models"]["reranker"] == "stub-reranker"
    assert {"id", "title", "authors", "topics", "score", "explanation"} <= set(body["data"][0])
    # Every result names the providers its metadata came from.
    assert all(r["source_providers"] for r in body["data"])


async def test_an_unreachable_index_is_a_503_not_an_empty_result(api: AsyncClient) -> None:
    settings = get_settings().model_copy(update={"qdrant_url": "http://127.0.0.1:1"})
    client = create_client(settings)
    app.dependency_overrides[get_vector_index] = lambda: VectorIndex(client, settings)

    response = await search_api(api)
    await client.close()

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "SEARCH_INDEX_UNAVAILABLE"
    assert response.json()["meta"]["index_status"]["state"] == "unavailable"


async def test_a_model_that_cannot_load_is_a_503_with_no_substitute(
    api: AsyncClient, corpus: dict[str, str]
) -> None:
    settings = get_settings().model_copy(
        update={"embedding_backend": "hash", "environment": "development"}
    )
    app.dependency_overrides[get_model_provider] = lambda: ModelProvider(settings)

    response = await search_api(api, strategy="dense_only")

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "SEARCH_MODEL_UNAVAILABLE"


@pytest.mark.parametrize(
    "update",
    [
        {"embedding_backend": "hash", "environment": "development"},
        {"embedding_backend": "hash", "environment": "production"},
        {"embedding_backend": "something-else"},
        {"embedding_backend": "fastembed", "embedding_model": "no-such/model"},
    ],
)
def test_the_hash_encoder_is_never_used_outside_tests(update: dict[str, str]) -> None:
    provider = ModelProvider(get_settings().model_copy(update=update))

    with pytest.raises(ModelUnavailableError):
        provider.dense()


async def test_health_reports_the_index_and_dead_lettered_rows(
    api: AsyncClient, db: AsyncSession, indexer: Indexer
) -> None:
    await indexer.prepare()
    ready = await api.get("/api/v1/health/ready")
    empty = ready.json()

    await persist_batch(db, [paper("W1")])
    await db.execute(text("UPDATE qdrant_indexing_queue SET status = 'failed', attempts = 5"))
    await db.commit()
    failed = (await api.get("/api/v1/health/ready")).json()

    assert (ready.status_code, empty["checks"]["database"]) == (200, "ok")
    assert empty["checks"]["search_index"] == "empty"
    assert empty["checks"]["indexing_queue"] == "ok"
    assert failed["status"] == "degraded"
    assert failed["checks"]["indexing_queue"] == "1 dead-lettered"
