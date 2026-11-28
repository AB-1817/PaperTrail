"""Recommendation settings (PAPERTRAIL.md 7.2), stored with every run.

The weights are untested starting values, not measured optima.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class RecommendationConfig:
    semantic_weight: float = 0.4
    citation_weight: float = 0.3
    topic_weight: float = 0.2
    recency_weight: float = 0.1
    strategy: str = "personalized"
    # Weight of redundancy in MMR: score = (1 - d) * relevance - d * similarity.
    diversity_lambda: float = 0.3
    max_results: int = 20
    interest_half_life_days: float = 30.0
    # Applied to a saved paper in the interest vector; unlisted statuses use `unread`.
    status_weights: dict[str, float] = field(
        default_factory=lambda: {"read": 1.0, "reading": 0.7, "to_read": 0.4, "archived": 0.2}
    )
    unread_weight: float = 0.4
    publication_half_life_years: float = 5.0
    candidate_pool: int = 100
    min_saved_papers: int = 3

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)
