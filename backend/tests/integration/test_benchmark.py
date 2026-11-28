"""The benchmark runner on a tiny archive in the BEIR layout (invented test data)."""

from __future__ import annotations

import hashlib
import json
import uuid
import zipfile
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.evaluation import benchmark, experiment_runner, rag_metrics
from app.evaluation.metrics import percentile
from app.ingestion.persist import persist_batch
from app.search.index import VectorIndex
from tests.integration.factories import count, paper
from tests.integration.search_support import Sessions, StubModelProvider
from tests.integration.users import make_user

DOCUMENTS = {
    "10": ("Graph networks", "Graph networks predict molecule properties."),
    "11": ("Protein folding", "Transformers predict protein structure."),
    "12": ("Trade history", "Medieval merchants and their trade routes."),
}
QUERIES = {"1": "graph networks molecule", "2": "protein structure transformers"}
JUDGMENTS = [("1", "10", 1), ("2", "11", 1)]


@pytest.fixture
def archive(tmp_path: Path) -> Path:
    path = tmp_path / "scifact.zip"
    with zipfile.ZipFile(path, "w") as target:
        target.writestr(
            "scifact/corpus.jsonl",
            "\n".join(
                json.dumps({"_id": k, "title": t, "text": b}) for k, (t, b) in DOCUMENTS.items()
            ),
        )
        target.writestr(
            "scifact/queries.jsonl",
            "\n".join(json.dumps({"_id": k, "text": v}) for k, v in QUERIES.items()),
        )
        rows = ["query-id\tcorpus-id\tscore"]
        rows += [f"{q}\t{d}\t{s}" for q, d, s in JUDGMENTS]
        target.writestr("scifact/qrels/test.tsv", "\n".join(rows))
    return path


def test_an_unexpected_archive_is_refused(archive: Path) -> None:
    with pytest.raises(benchmark.BenchmarkError, match="checksum"):
        benchmark.download(archive.parent)

    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    assert benchmark.download(archive.parent, sha256=digest) == archive


async def test_a_database_with_other_papers_is_refused(db: AsyncSession, archive: Path) -> None:
    await persist_batch(db, [paper("W1")])

    with pytest.raises(benchmark.BenchmarkError, match="empty one"):
        await benchmark.load(db, archive)

    assert await count(db, "papers") == 1


async def test_loading_twice_adds_nothing_and_labels_the_source(
    db: AsyncSession, archive: Path
) -> None:
    first = await benchmark.load(db, archive)
    second = await benchmark.load(db, archive)

    assert first == second
    assert (await count(db, "papers"), await count(db, "relevance_judgments")) == (3, 2)
    sources = await db.execute(text("SELECT DISTINCT source FROM relevance_judgments"))
    assert sources.scalars().all() == ["public_benchmark:BEIR/scifact"]


async def test_the_run_scores_every_strategy_and_records_how(
    db: AsyncSession,
    sessions: Sessions,
    index: VectorIndex,
    provider: StubModelProvider,
    archive: Path,
) -> None:
    report = await benchmark.run(sessions, index, provider, archive, rerank_queries=1)

    assert report["indexed_documents"] == 3
    plan = [(e["strategy"], e["queries"]) for e in report["experiments"]]
    assert plan == [
        ("bm25_only", 2),
        ("dense_only", 2),
        ("hybrid_rrf", 2),
        ("bm25_only", 1),
        ("dense_only", 1),
        ("hybrid_rrf", 1),
        ("hybrid_rerank", 1),
    ]
    bm25 = report["experiments"][0]
    assert bm25["metrics"]["mrr"] == 1.0 and bm25["metrics"]["map"] == 1.0
    assert bm25["metrics"]["latency_ms_p50"] <= bm25["metrics"]["latency_ms_p99"]
    assert {"ndcg@5", "ndcg@10", "ndcg@20", "precision@5", "recall@20"} <= set(bm25["metrics"])
    assert bm25["config"]["bm25"]["k1"] == 1.2 and bm25["config"]["queries"] == 2
    assert report["experiments"][-1]["config"]["reranker_model"] == "stub-reranker"
    assert report["bm25_comparison"]["qdrant_mrr"] == 1.0
    assert "| bm25_only | 2 |" in benchmark.to_markdown(report)

    # Running an experiment again replaces its results and reproduces the scores.
    experiment = (
        await db.execute(text("SELECT id FROM retrieval_experiments LIMIT 1"))
    ).scalar_one()
    before, scores = await count(db, "evaluation_results"), await scores_of(db, experiment)
    await experiment_runner.run_experiment(str(experiment), db, index, provider)
    assert await count(db, "evaluation_results") == before
    assert scores and await scores_of(db, experiment) == scores


async def scores_of(db: AsyncSession, experiment: uuid.UUID) -> dict[str, float]:
    """Every stored metric except latency, which differs from run to run."""
    rows = await db.execute(
        text(
            "SELECT metric, value FROM evaluation_results "
            "WHERE experiment_id = :id AND metric NOT LIKE 'latency%'"
        ),
        {"id": str(experiment)},
    )
    return {row.metric: float(row.value) for row in rows}


def test_percentiles_are_observed_values() -> None:
    values = [float(n) for n in range(1, 101)]

    assert [percentile(values, p) for p in (50, 95, 99)] == [50.0, 95.0, 99.0]
    assert percentile([7.0], 99) == 7.0 and percentile([], 50) == 0.0


async def add_claim(
    db: AsyncSession, trace: str, index: int, *, structural: bool, semantic: bool | None
) -> None:
    grounded = bool(structural and semantic)
    await db.execute(
        text(
            "INSERT INTO evidence_citations (trace_id, claim_index, claim_text, passage, "
            "structural_valid, semantic_valid, claim_grounded) "
            "VALUES (:t, :i, 'claim', 'quote', :s, :m, :g)"
        ),
        {
            "t": trace,
            "i": index,
            "s": structural,
            "m": semantic,
            "g": grounded,
        },
    )


async def test_automated_and_human_results_are_reported_apart(db: AsyncSession) -> None:
    empty = await rag_metrics.automated_summary(db)
    assert empty["claims"] == 0 and empty["structural_validity_rate"] is None
    user = await make_user(db)
    trace = str(uuid.uuid4())
    await db.execute(
        text(
            "INSERT INTO rag_traces (id, user_id, question, grounding_status) "
            "VALUES (:id, :user, 'q', 'insufficient')"
        ),
        {"id": trace, "user": str(user.user_id)},
    )
    await add_claim(db, trace, 0, structural=True, semantic=True)
    await add_claim(db, trace, 1, structural=True, semantic=False)
    await add_claim(db, trace, 2, structural=False, semantic=None)
    await db.commit()

    assert await rag_metrics.add_human_judgment(db, trace, 0, True, "reader") is True
    assert await rag_metrics.add_human_judgment(db, trace, 1, True, "reader") is True
    assert await rag_metrics.add_human_judgment(db, trace, 9, True, "reader") is False
    automated = await rag_metrics.automated_summary(db)
    human = await rag_metrics.human_summary(db)

    assert automated["structural_validity_rate"] == pytest.approx(2 / 3, abs=1e-4)
    assert automated["semantic_validity_rate"] == 0.5
    assert automated["unsupported_claim_rate"] == pytest.approx(2 / 3, abs=1e-4)
    assert (human["judgments"], human["supported_rate"]) == (2, 1.0)
    assert human["validator_agreement_rate"] == 0.5
