from __future__ import annotations

import json
import time
import uuid
from typing import Any

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.db import AsyncSessionLocal
from app.embeddings.models import ModelProvider, get_model_provider
from app.evaluation.metrics import compute_all_metrics, percentile
from app.search.index import ABSTRACTS, VectorIndex, get_vector_index
from app.search.query_preprocessor import preprocess
from app.search.retrieval import RERANK_HEAD, RRF_K, TOP_N, retrieve
from app.search.service import load_texts

logger = structlog.get_logger(__name__)


async def create_experiment(
    db: AsyncSession,
    name: str,
    strategy: str,
    config: dict[str, Any],
    dataset_id: str | None = None,
) -> str:
    settings = get_settings()
    exp_id = str(uuid.uuid4())
    await db.execute(
        text(
            """
            INSERT INTO retrieval_experiments (
                id, name, strategy, config, dataset_id,
                embedding_model, reranker_model, status
            )
            VALUES (:id, :name, :strategy, :config, :did, :emb, :rerank, 'pending')
            """
        ),
        {
            "id": exp_id,
            "name": name,
            "strategy": strategy,
            "config": json.dumps(config),
            "did": dataset_id,
            "emb": settings.embedding_model,
            "rerank": settings.reranker_model if strategy == "hybrid_rerank" else None,
        },
    )
    await db.commit()
    return exp_id


def run_config(strategy: str, index: VectorIndex, provider: ModelProvider) -> dict[str, Any]:
    """Everything needed to repeat a run (PAPERTRAIL.md 6.3 and 10.5)."""
    s = index.settings
    config: dict[str, Any] = {
        "top_n": TOP_N,
        "rrf_k": RRF_K,
        "collection": index.collection(ABSTRACTS),
    }
    if strategy != "dense_only":
        config["bm25"] = {
            "model": provider.sparse().model_id,
            "k1": s.bm25_k1,
            "b": s.bm25_b,
            "avg_len": s.bm25_avg_len,
        }
    if strategy != "bm25_only":
        config["embedding_model"] = provider.dense().model_id
        config["embedding_model_version"] = s.embedding_model_version
    if strategy == "hybrid_rerank":
        config["reranker_model"] = provider.reranker().model_id
        config["rerank_head"] = RERANK_HEAD
    return config


async def run_experiment_task(experiment_id: str) -> None:
    """Background task: opens its own session and records a failure."""
    async with AsyncSessionLocal() as db:
        try:
            await run_experiment(experiment_id, db, get_vector_index(), get_model_provider())
        except Exception as exc:
            await db.rollback()
            logger.error(
                "evaluation_experiment_failed", experiment_id=experiment_id, error=str(exc)
            )
            await db.execute(
                text("UPDATE retrieval_experiments SET status = 'failed' WHERE id = :id"),
                {"id": experiment_id},
            )
            await db.commit()


async def run_experiment(
    experiment_id: str, db: AsyncSession, index: VectorIndex, provider: ModelProvider
) -> dict[str, Any]:
    logger.info("evaluation_experiment_started", experiment_id=experiment_id)

    # Update to running
    await db.execute(
        text("UPDATE retrieval_experiments SET status = 'running' WHERE id = :id"),
        {"id": experiment_id},
    )
    await db.commit()

    # Load experiment
    exp_row = await db.execute(
        text("SELECT * FROM retrieval_experiments WHERE id = :id"),
        {"id": experiment_id},
    )
    exp = exp_row.mappings().first()
    if not exp:
        raise ValueError(f"Experiment {experiment_id} not found")

    dataset_id = str(exp["dataset_id"]) if exp["dataset_id"] else None
    strategy = exp["strategy"]

    if not await index.count(ABSTRACTS):
        raise RuntimeError("The search index is empty; there is nothing to evaluate")
    version = index.version(ABSTRACTS, provider.dense().model_id)
    await db.execute(
        text(
            """
            UPDATE retrieval_experiments
            SET config = config || CAST(:config AS jsonb), index_version = :version
            WHERE id = :id
            """
        ),
        {
            "config": json.dumps(run_config(strategy, index, provider)),
            "version": version,
            "id": experiment_id,
        },
    )
    await db.commit()

    judgments_query = "SELECT query, paper_id, relevance FROM relevance_judgments"
    params: dict[str, Any] = {}
    if dataset_id:
        judgments_query += " WHERE dataset_id = :did"
        params["did"] = dataset_id
    # A fixed order, so that a query limit always selects the same queries.
    judgments_query += " ORDER BY query, paper_id, relevance"

    query_judgments: dict[str, dict[str, int]] = {}
    for r in (await db.execute(text(judgments_query), params)).mappings():
        graded = query_judgments.setdefault(r["query"], {})
        paper_id = str(r["paper_id"])
        # With several annotators, the highest grade counts.
        graded[paper_id] = max(graded.get(paper_id, 0), r["relevance"])

    stored_config = exp["config"] if isinstance(exp["config"], dict) else {}
    limit = stored_config.get("query_limit")
    if limit:
        query_judgments = dict(list(query_judgments.items())[: int(limit)])

    metric_accumulators: dict[str, list[float]] = {}
    latencies: list[float] = []
    if query_judgments:
        # Loading models is not part of a query's latency.
        await _search(db, index, provider, strategy, next(iter(query_judgments)))
    for query, graded_rel in query_judgments.items():
        started = time.perf_counter()
        ranked_ids = await _search(db, index, provider, strategy, query)
        latencies.append((time.perf_counter() - started) * 1000)
        for name, value in compute_all_metrics(ranked_ids, graded_rel).items():
            # The mean of average precision over queries is MAP.
            metric_accumulators.setdefault("map" if name == "ap" else name, []).append(value)

    results = {name: sum(v) / len(v) for name, v in metric_accumulators.items()}
    if latencies:
        results.update({f"latency_ms_p{p}": percentile(latencies, p) for p in (50, 95, 99)})

    # A repeated run replaces the earlier numbers.
    await db.execute(
        text("DELETE FROM evaluation_results WHERE experiment_id = :id"),
        {"id": experiment_id},
    )
    for metric_name, value in results.items():
        await db.execute(
            text(
                """
                INSERT INTO evaluation_results (id, experiment_id, metric, value, k)
                VALUES (:id, :eid, :metric, :val, :k)
                """
            ),
            {
                "id": str(uuid.uuid4()),
                "eid": experiment_id,
                "metric": metric_name,
                "val": round(value, 4),
                "k": int(metric_name.split("@")[-1]) if "@" in metric_name else None,
            },
        )

    await db.execute(
        text(
            """
            UPDATE retrieval_experiments
            SET status = 'complete', completed_at = now(),
                config = config || CAST(:ran AS jsonb)
            WHERE id = :id
            """
        ),
        {"id": experiment_id, "ran": json.dumps({"queries": len(query_judgments)})},
    )
    await db.commit()
    logger.info("evaluation_experiment_completed", experiment_id=experiment_id)
    return {"status": "complete", "queries_evaluated": len(query_judgments)}


async def _search(
    db: AsyncSession,
    index: VectorIndex,
    provider: ModelProvider,
    strategy: str,
    query: str,
) -> list[str]:
    hits = await retrieve(
        index,
        provider,
        strategy,
        preprocess(query).text,
        None,
        lambda ids: load_texts(db, ids),
    )
    return [hit.id for hit in hits]
