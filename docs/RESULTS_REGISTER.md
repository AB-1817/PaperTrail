# Evaluation Results Register

Every number here comes from a run of the code. Method and metric definitions are in
[EVALUATION_METHODOLOGY.md](EVALUATION_METHODOLOGY.md).

## Retrieval, public benchmark: BEIR SciFact — 28 November 2026

**What this is:** 5,183 biomedical abstracts and 300 claims used as queries, with relevance
judged by the SciFact authors. It is not PaperTrail's library, and nobody annotated it for this
project.

| | |
| --- | --- |
| Commit | `dc4871b` |
| Command | `python -m app.evaluation.benchmark --work-dir <empty directory>` on a fresh clone, with a throwaway PostgreSQL 17 and Qdrant 1.12.6 |
| Embedding | `BAAI/bge-base-en-v1.5` |
| Sparse | `Qdrant/bm25`, k1 1.2, b 0.75, average length 256, IDF in Qdrant |
| Fusion | reciprocal rank fusion, k = 60, 150 candidates per retriever |
| Reranker | `BAAI/bge-reranker-base`, top 50 |
| Machine | Windows laptop, Intel, 16 logical CPUs, no GPU |

### All 300 queries (the reranker is not included)

| Strategy | nDCG@10 | P@5 | R@10 | R@20 | MRR | MAP | p50 ms | p95 ms | p99 ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `bm25_only` | 0.6830 | 0.1607 | 0.8088 | 0.8599 | 0.6514 | 0.6441 | 71 | 160 | 210 |
| `dense_only` | 0.7364 | 0.1833 | 0.8659 | 0.9132 | 0.7027 | 0.6956 | 291 | 714 | 1008 |
| `hybrid_rrf` | 0.7404 | 0.1793 | 0.8561 | 0.9069 | 0.7145 | 0.7044 | 329 | 882 | 1375 |

### The same first 50 queries for all four strategies

| Strategy | nDCG@10 | P@5 | R@10 | R@20 | MRR | MAP | p50 ms | p95 ms | p99 ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `bm25_only` | 0.7950 | 0.1880 | 0.9040 | 0.9130 | 0.7704 | 0.7580 | 81 | 146 | 384 |
| `dense_only` | 0.8068 | 0.2080 | 0.9260 | 0.9360 | 0.7771 | 0.7658 | 335 | 836 | 986 |
| `hybrid_rrf` | **0.8392** | 0.1960 | 0.9010 | 0.9260 | **0.8329** | **0.8164** | 351 | 610 | 686 |
| `hybrid_rerank` | 0.7967 | 0.1960 | 0.9260 | 0.9360 | 0.7565 | 0.7524 | 38288 | 66447 | 75307 |

### What the numbers say
- **Reranking lost.** On the same 50 queries `hybrid_rerank` ranked worse than `hybrid_rrf`
  (nDCG@10 0.797 against 0.839, MRR 0.757 against 0.833) and took about 38 seconds per query
  instead of a third of a second. It found slightly more relevant documents in the top 10.
- On 300 queries, dense retrieval and the hybrid both ranked above BM25 alone (nDCG@10 0.736
  and 0.740 against 0.683).
- `hybrid_rrf`, the default, had the highest nDCG@10, MRR and MAP. Its lead over `dense_only`
  on 300 queries (0.7404 against 0.7364) is very small, and dense had the higher precision and
  recall.
- No significance test was run, and 50 queries are few.

### BM25 against the reference library (300 queries)

| | nDCG@10 | MRR | MAP |
| --- | --- | --- | --- |
| Qdrant `Qdrant/bm25` | 0.6830 | 0.6514 | 0.6441 |
| `rank_bm25` | 0.6650 | 0.6357 | 0.6263 |

The two top-10 lists share 64.5% of their documents on average. The tokenizers differ
(FastEmbed stems words).

### Speed
Indexing the 5,183 abstracts took 5,501 s (about 0.9 per second). The laptop was heavily loaded
during this run (browser tests, a harvester and other containers, under 1 GB of memory free), so
latency and indexing speed are pessimistic. Ranking scores do not depend on load.

## Answer checking: the support model — 28 November 2026

See the Phase 8 entry in [CHANGES.md](../CHANGES.md).
