from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.evaluation import benchmark_manager, experiment_runner
from app.ingestion.persist import persist_batch
from app.outbox.worker import Indexer
from app.search.index import VectorIndex
from tests.integration.factories import paper
from tests.integration.search_support import StubModelProvider, build_index


async def test_an_experiment_runs_on_the_index_and_records_its_configuration(
    db: AsyncSession, index: VectorIndex, indexer: Indexer, provider: StubModelProvider
) -> None:
    outcome = await persist_batch(
        db, [paper("W1", title="Graph networks"), paper("W2", title="Protein folding")]
    )
    await build_index(indexer)
    dataset = await benchmark_manager.get_or_create_dataset(db, name="unit", version="1")
    await benchmark_manager.add_judgment(
        db,
        dataset_id=dataset,
        query="graph networks",
        paper_id=outcome.stored[0][1].paper_id,
        relevance=2,
        annotator="test",
    )
    experiment = await experiment_runner.create_experiment(
        db, name="bm25", strategy="bm25_only", config={"note": "kept"}, dataset_id=dataset
    )

    result = await experiment_runner.run_experiment(experiment, db, index, provider)

    assert result == {"status": "complete", "queries_evaluated": 1}
    row = (
        await db.execute(
            text("SELECT config, index_version, reranker_model, status FROM retrieval_experiments")
        )
    ).one()
    assert row.status == "complete" and row.reranker_model is None
    assert row.index_version == indexer.version("paper")
    assert row.config["note"] == "kept"
    assert row.config["bm25"] == {
        "model": "Qdrant/bm25",
        "k1": 1.2,
        "b": 0.75,
        "avg_len": 256.0,
    }
    values = await db.execute(text("SELECT metric, value FROM evaluation_results"))
    metrics = {r.metric: float(r.value) for r in values}
    assert metrics["mrr"] == 1.0 and metrics["map"] == 1.0
    assert metrics["latency_ms_p50"] > 0
