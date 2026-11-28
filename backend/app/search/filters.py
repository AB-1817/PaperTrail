"""Search filters. They are applied inside Qdrant, before candidates are returned."""

from __future__ import annotations

from dataclasses import dataclass

from qdrant_client import models

from app.ingestion.normalizer import normalize_doi


@dataclass
class FilterSpec:
    year_from: int | None = None
    year_to: int | None = None
    open_access: bool | None = None
    topics: list[str] | None = None
    source_providers: list[str] | None = None
    author: str | None = None
    doi: str | None = None


def build_qdrant_filter(spec: FilterSpec) -> models.Filter | None:
    must: list[models.Condition] = []
    if spec.year_from is not None or spec.year_to is not None:
        must.append(
            models.FieldCondition(
                key="year", range=models.Range(gte=spec.year_from, lte=spec.year_to)
            )
        )
    if spec.open_access is not None:
        must.append(
            models.FieldCondition(
                key="open_access", match=models.MatchValue(value=spec.open_access)
            )
        )
    if spec.topics:
        # Topics are stored lower-cased, so matching ignores case.
        wanted = [topic.strip().lower() for topic in spec.topics]
        must.append(models.FieldCondition(key="topics", match=models.MatchAny(any=wanted)))
    if spec.source_providers:
        must.append(
            models.FieldCondition(
                key="source_providers", match=models.MatchAny(any=spec.source_providers)
            )
        )
    if spec.author:
        must.append(
            models.FieldCondition(key="author_names", match=models.MatchText(text=spec.author))
        )
    if spec.doi:
        doi = normalize_doi(spec.doi) or spec.doi.lower()
        must.append(models.FieldCondition(key="doi", match=models.MatchValue(value=doi)))
    return models.Filter(must=must) if must else None
