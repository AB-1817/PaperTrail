"""Why a result is in the list, built only from numbers the search produced."""

from __future__ import annotations

from typing import Any

from app.search.bm25 import tokenize
from app.search.retrieval import Hit


def explain_result(query: str, paper: dict[str, Any], hit: Hit) -> dict[str, object]:
    words = set(tokenize(f"{paper['title']} {paper.get('abstract') or ''}"))
    matched = [term for term in dict.fromkeys(tokenize(query)) if term in words]
    details: list[str] = []
    if matched:
        details.append("Matched terms: " + ", ".join(matched[:8]))
    if hit.dense_score is not None:
        details.append(f"Semantic similarity {hit.dense_score:.3f}")
    if hit.bm25_score is not None:
        details.append(f"BM25 score {hit.bm25_score:.3f}")
    if hit.rerank_score is not None:
        details.append(f"Reranker score {hit.rerank_score:.3f}")
    if citations := paper.get("citations_in_library"):
        details.append(f"Cited by {citations} papers in this library")
    if topics := paper.get("topics"):
        details.append("Topics: " + ", ".join(topics[:5]))
    return {
        "matched_terms": matched,
        "bm25_score": hit.bm25_score,
        "dense_score": hit.dense_score,
        "rerank_score": hit.rerank_score,
        "details": details,
    }
