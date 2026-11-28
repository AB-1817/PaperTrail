from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_db
from app.graph.edge_resolver import GraphFilters, build_graph, find_paper

router = APIRouter(prefix="/graph", tags=["graph"])


def graph_filters(
    year_from: int | None = Query(default=None),
    year_to: int | None = Query(default=None),
    topic: str | None = Query(default=None, max_length=200),
) -> GraphFilters:
    return GraphFilters(year_from, year_to, topic)


async def _graph(
    db: AsyncSession, identifier: str, filters: GraphFilters, existing: set[str] | None
) -> dict[str, Any]:
    paper_id = await find_paper(db, identifier)
    if paper_id is None:
        raise HTTPException(status_code=404, detail="Paper not found")
    data = await build_graph(db, paper_id, filters, existing)
    return {"data": data, "meta": None, "error": None}


@router.get("/seed/{paper_id:path}")
async def get_seed_graph(
    paper_id: str,
    filters: GraphFilters = Depends(graph_filters),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    return await _graph(db, paper_id, filters, None)


@router.get("/expand/{paper_id:path}")
async def expand_graph_node(
    paper_id: str,
    existing_ids: str = Query(default="", max_length=20_000),
    filters: GraphFilters = Depends(graph_filters),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    existing = {value.strip() for value in existing_ids.split(",") if value.strip()}
    return await _graph(db, paper_id, filters, existing)


@router.get("/topics")
async def list_graph_topics(
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    rows = await db.execute(
        text(
            """
            SELECT topic, count(*) as count
            FROM paper_topics
            GROUP BY topic
            ORDER BY count DESC
            LIMIT 50
            """
        )
    )
    items = [dict(r) for r in rows.mappings()]
    return {"data": items, "meta": {"total": len(items)}, "error": None}
