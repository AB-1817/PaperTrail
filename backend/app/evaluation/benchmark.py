"""Run the four retrieval strategies on the public BEIR SciFact test set.

    python -m app.evaluation.benchmark --work-dir <directory>

SciFact is a public benchmark of scientific claims and abstracts with binary relevance.
It measures this retrieval stack on that collection, not on a user's own library.
Use a disposable database and Qdrant: the command refuses a database holding other
papers.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
import time
import uuid
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.embeddings.models import ModelProvider
from app.evaluation import experiment_runner
from app.evaluation.benchmark_manager import get_or_create_dataset
from app.evaluation.metrics import average_precision, ndcg_at_k, reciprocal_rank
from app.outbox.worker import Indexer
from app.search.bm25 import tokenize
from app.search.index import ABSTRACTS, VectorIndex
from app.search.retrieval import STRATEGIES, retrieve
from app.search.service import paper_text

logger = structlog.get_logger(__name__)

URL = "https://public.ukp.informatik.tu-darmstadt.de/thakur/BEIR/datasets/scifact.zip"
# The archive this code was written against; another file is refused.
SHA256 = "536e14446a0ba56ed1398ab1055f39fe852686ecad24a6306c80c490fa8e0165"
PROVIDER = "beir_scifact"
DATASET = "beir-scifact-test"
ANNOTATOR = "SciFact annotators (public dataset)"
SOURCE = "public_benchmark:BEIR/scifact"


class BenchmarkError(RuntimeError):
    pass


def download(work_dir: Path, url: str = URL, sha256: str = SHA256) -> Path:
    path = work_dir / "scifact.zip"
    if not path.exists():
        with httpx.stream("GET", url, timeout=300, follow_redirects=False) as response:
            response.raise_for_status()
            with path.open("wb") as handle:
                for block in response.iter_bytes():
                    handle.write(block)
    found = hashlib.sha256(path.read_bytes()).hexdigest()
    if found != sha256:
        raise BenchmarkError(f"{path.name} has checksum {found}, expected {sha256}")
    return path


def read_archive(
    path: Path,
) -> tuple[dict[str, tuple[str, str]], dict[str, str], list[tuple[str, str, int]]]:
    """Documents, queries and test judgments. Members are read by name, not extracted."""

    def lines(archive: zipfile.ZipFile, name: str) -> Iterator[str]:
        yield from archive.read(f"scifact/{name}").decode("utf-8").splitlines()

    with zipfile.ZipFile(path) as archive:
        documents = {}
        for line in lines(archive, "corpus.jsonl"):
            item = json.loads(line)
            documents[str(item["_id"])] = (str(item["title"]), str(item["text"]))
        queries = {
            str(item["_id"]): str(item["text"])
            for item in map(json.loads, lines(archive, "queries.jsonl"))
        }
        judgments = []
        for line in list(lines(archive, "qrels/test.tsv"))[1:]:
            query_id, document_id, score = line.split("\t")
            judgments.append((query_id, document_id, int(score)))
    return documents, queries, judgments


async def load(db: AsyncSession, path: Path) -> str:
    """Load the corpus and judgments. Returns the dataset id."""
    other = await db.execute(
        text(
            "SELECT count(*) FROM papers p WHERE NOT EXISTS (SELECT 1 FROM paper_sources s "
            "WHERE s.paper_id = p.id AND s.provider = :provider)"
        ),
        {"provider": PROVIDER},
    )
    if other.scalar_one():
        raise BenchmarkError(
            "this database holds papers that are not part of the benchmark; use an empty one"
        )
    documents, queries, judgments = read_archive(path)
    existing = await db.execute(
        text("SELECT provider_id, paper_id FROM paper_sources WHERE provider = :provider"),
        {"provider": PROVIDER},
    )
    ids = {str(r.provider_id): str(r.paper_id) for r in existing}
    new = [key for key in documents if key not in ids]
    if new:
        ids.update({key: str(uuid.uuid4()) for key in new})
        await db.execute(
            text(
                "INSERT INTO papers (id, title, abstract, has_abstract) "
                "VALUES (:id, :title, :abstract, true)"
            ),
            [{"id": ids[k], "title": documents[k][0], "abstract": documents[k][1]} for k in new],
        )
        await db.execute(
            text(
                "INSERT INTO paper_sources (paper_id, provider, provider_id) "
                "VALUES (:id, :provider, :key)"
            ),
            [{"id": ids[k], "provider": PROVIDER, "key": k} for k in new],
        )
        await db.commit()
    dataset_id = await get_or_create_dataset(
        db,
        name=DATASET,
        version=hashlib.sha256(path.read_bytes()).hexdigest()[:12],
        description="Public BEIR SciFact test split (binary relevance). Not annotated here.",
        domain="biomedical_science",
    )
    await db.execute(
        text(
            """
            INSERT INTO relevance_judgments
                (dataset_id, query, paper_id, relevance, annotator, source)
            VALUES (:dataset, :query, :paper, :relevance, :annotator, :source)
            ON CONFLICT (dataset_id, query, paper_id, annotator) DO NOTHING
            """
        ),
        [
            {
                "dataset": dataset_id,
                "query": queries[query_id],
                "paper": ids[document_id],
                "relevance": min(max(score, 0), 2),
                "annotator": ANNOTATOR,
                "source": SOURCE,
            }
            for query_id, document_id, score in judgments
        ],
    )
    await db.commit()
    return dataset_id


async def build_index(indexer: Indexer) -> int:
    await indexer.prepare()
    await indexer.reconcile()
    started, done = time.monotonic(), 0
    while claimed := await indexer.process_batch():
        done += claimed
        if done % 640 < claimed:
            logger.info(
                "benchmark_indexing", done=done, per_second=done / (time.monotonic() - started)
            )
    return await indexer.index.count(ABSTRACTS)


async def judged_queries(
    db: AsyncSession, dataset_id: str, limit: int | None
) -> dict[str, dict[str, int]]:
    rows = await db.execute(
        text(
            "SELECT query, paper_id, relevance FROM relevance_judgments "
            "WHERE dataset_id = :dataset ORDER BY query, paper_id"
        ),
        {"dataset": dataset_id},
    )
    queries: dict[str, dict[str, int]] = {}
    for row in rows:
        queries.setdefault(row.query, {})[str(row.paper_id)] = row.relevance
    return dict(list(queries.items())[:limit])


async def compare_bm25(
    db: AsyncSession,
    index: VectorIndex,
    provider: ModelProvider,
    queries: dict[str, dict[str, int]],
) -> dict[str, float]:
    """Qdrant's sparse BM25 against the reference `rank_bm25` on the same corpus."""
    from rank_bm25 import BM25Okapi

    s = index.settings
    rows = (await db.execute(text("SELECT id, title, abstract FROM papers ORDER BY id"))).all()
    ids = [str(r.id) for r in rows]
    reference = BM25Okapi(
        [tokenize(paper_text(r.title, r.abstract)) for r in rows], k1=s.bm25_k1, b=s.bm25_b
    )

    async def no_texts(wanted: list[str]) -> dict[str, str]:
        return {}

    totals = {"overlap@10": 0.0}
    for name in ("qdrant", "rank_bm25"):
        totals |= {f"{name}_ndcg@10": 0.0, f"{name}_mrr": 0.0, f"{name}_map": 0.0}
    for query, relevance in queries.items():
        hits = await retrieve(index, provider, "bm25_only", query.lower(), None, no_texts)
        scores = reference.get_scores(tokenize(query))
        order = sorted(range(len(ids)), key=lambda i: (-scores[i], ids[i]))[:150]
        rankings = {
            "qdrant": [hit.id for hit in hits],
            "rank_bm25": [ids[i] for i in order if scores[i] > 0],
        }
        relevant = {key for key, grade in relevance.items() if grade >= 1}
        for name, ranked in rankings.items():
            totals[f"{name}_ndcg@10"] += ndcg_at_k(ranked, relevance, 10)
            totals[f"{name}_mrr"] += reciprocal_rank(ranked, relevant)
            totals[f"{name}_map"] += average_precision(ranked, relevant)
        top = [set(ranked[:10]) for ranked in rankings.values()]
        totals["overlap@10"] += len(top[0] & top[1]) / 10
    return {key: round(value / len(queries), 4) for key, value in totals.items()}


async def run(
    sessions: async_sessionmaker[AsyncSession],
    index: VectorIndex,
    provider: ModelProvider,
    archive: Path,
    rerank_queries: int,
) -> dict[str, Any]:
    async with sessions() as db:
        dataset_id = await load(db, archive)
    started = time.monotonic()
    indexed = await build_index(Indexer(sessions, index, provider))
    report: dict[str, Any] = {
        "dataset": DATASET,
        "archive_sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
        "indexed_documents": indexed,
        "indexing_seconds": round(time.monotonic() - started),
        "experiments": [],
    }
    async with sessions() as db:
        total = len(await judged_queries(db, dataset_id, None))
        # The cross-encoder is slow on a CPU, so it is compared on a fixed subset on
        # which every strategy is also run.
        plan: list[tuple[str, int | None]] = [(s, None) for s in STRATEGIES if s != "hybrid_rerank"]
        if rerank_queries:
            plan += [(s, rerank_queries) for s in STRATEGIES]
        for strategy, limit in plan:
            config: dict[str, Any] = {"query_limit": limit} if limit else {}
            experiment = await experiment_runner.create_experiment(
                db,
                name=f"{DATASET} {strategy} {limit or total} queries",
                strategy=strategy,
                config=config,
                dataset_id=dataset_id,
            )
            outcome = await experiment_runner.run_experiment(experiment, db, index, provider)
            metrics = await db.execute(
                text("SELECT metric, value FROM evaluation_results WHERE experiment_id = :id"),
                {"id": experiment},
            )
            stored = await db.execute(
                text("SELECT config, index_version FROM retrieval_experiments WHERE id = :id"),
                {"id": experiment},
            )
            row = stored.one()
            report["experiments"].append(
                {
                    "strategy": strategy,
                    "queries": outcome["queries_evaluated"],
                    "metrics": {r.metric: float(r.value) for r in metrics},
                    "config": row.config,
                    "index_version": row.index_version,
                }
            )
            logger.info("benchmark_experiment_done", strategy=strategy, queries=limit or total)
        report["bm25_comparison"] = await compare_bm25(
            db, index, provider, await judged_queries(db, dataset_id, None)
        )
    return report


COLUMNS = [
    ("ndcg@10", "nDCG@10"),
    ("precision@5", "P@5"),
    ("recall@10", "R@10"),
    ("recall@20", "R@20"),
    ("mrr", "MRR"),
    ("map", "MAP"),
    ("latency_ms_p50", "p50 ms"),
    ("latency_ms_p95", "p95 ms"),
    ("latency_ms_p99", "p99 ms"),
]


def to_markdown(report: dict[str, Any]) -> str:
    lines = [
        "| Strategy | Queries | " + " | ".join(label for _, label in COLUMNS) + " |",
        "|" + " --- |" * (len(COLUMNS) + 2),
    ]
    for item in report["experiments"]:
        cells = []
        for key, _ in COLUMNS:
            value = item["metrics"][key]
            cells.append(f"{value:.0f}" if key.startswith("latency") else f"{value:.4f}")
        lines.append(f"| {item['strategy']} | {item['queries']} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--rerank-queries", type=int, default=50)
    arguments = parser.parse_args()

    from app.core.db import AsyncSessionLocal
    from app.core.logging import configure_logging
    from app.embeddings.models import get_model_provider
    from app.search.index import get_vector_index

    configure_logging()
    arguments.work_dir.mkdir(parents=True, exist_ok=True)
    archive = download(arguments.work_dir)
    report = asyncio.run(
        run(
            AsyncSessionLocal,
            get_vector_index(),
            get_model_provider(),
            archive,
            arguments.rerank_queries,
        )
    )
    (arguments.work_dir / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    sys.stdout.write(
        f"\n{to_markdown(report)}\n\nBM25 comparison: {report['bm25_comparison']}\n"
        f"Indexed {report['indexed_documents']} documents in "
        f"{report['indexing_seconds']} s.\n"
    )


if __name__ == "__main__":
    main()
