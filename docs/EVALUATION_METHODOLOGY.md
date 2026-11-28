# Evaluation Methodology

## Principles
- Human relevance judgments are the reference. Automated measures are signals, not ground truth.
- Every number comes from code run on stored judgments, with the configuration recorded.
- Where nothing has been run, the result is "not measured".

## Retrieval benchmark
No benchmark annotated for this project exists yet. `python -m app.evaluation.benchmark` uses the
public **BEIR SciFact** test split: 5,183 abstracts, 300 claims used as queries, binary relevance
judged by the SciFact authors. The archive's SHA-256 is pinned in the code.

What it shows: how the four strategies rank this one collection. What it does not show: quality
on a user's own library, on other fields, or of generated answers.

Run it against a disposable database and Qdrant (the command refuses a database with other
papers):

```
DATABASE_URL=... QDRANT_URL=... python -m app.evaluation.benchmark --work-dir <directory>
```

All strategies except `hybrid_rerank` run on all queries. Because the cross-encoder is slow on a
CPU, a fixed first N queries (in alphabetical order, `--rerank-queries`, default 50) are run
with all four strategies, so that reranking is compared on equal terms.

## Metrics
- Precision@K, Recall@K, nDCG@K for K = 5, 10, 20 (gain 2^grade - 1, log2 discount).
- MRR: reciprocal rank of the first relevant result. MAP: mean average precision.
- Latency p50, p95, p99 (nearest rank) per query, after one warm-up query.
- Relevance grade 1 or higher counts as relevant. With several annotators the highest grade is used.

## BM25 check
The same queries are ranked with the reference library `rank_bm25` (same k1 and b, its own
tokenizer without stemming). Overlap in the top 10 and nDCG@10, MRR and MAP of both are reported.
The two need not agree exactly: FastEmbed stems words and uses a fixed average document length.

## The support check
`python -m app.evaluation.citation_probe <papers.json>` builds claims from abstracts: copied
sentences (should be supported), sentences from other papers and sentences with a changed number
(should not be). It reports how many the checking model supports. Copied sentences are the
easiest case, so this does not measure accuracy on reworded claims.

## Answers
- Automated: share of citations passing the structural check, share of checked citations the
  inference model finds supported, share of claims with no passing citation.
- Human: judgments entered per claim (`POST /api/v1/evaluation/rag/judgments`), reported
  separately with their agreement with the automated verdicts.
- Passing both automated checks does not establish that a claim is true.
