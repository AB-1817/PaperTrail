from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import UserContext, get_current_user
from app.core.db import get_db
from app.core.security import Resolver, system_resolver
from app.documents.access import VISIBLE_DOCUMENT_SQL, can_read
from app.documents.pipeline import process_document
from app.documents.submission import check_url, justify_access
from app.providers.unpaywall import UnpaywallAdapter

router = APIRouter(prefix="/documents", tags=["documents"])


class IngestDocumentRequest(BaseModel):
    paper_id: uuid.UUID
    source_url: str = Field(..., max_length=2000)
    access_type: str = Field(..., pattern="^(arxiv_oa|unpaywall_oa|user_upload)$")


def get_resolver() -> Resolver:
    return system_resolver


def get_unpaywall() -> UnpaywallAdapter:
    return UnpaywallAdapter()


@router.post("/ingest", status_code=status.HTTP_202_ACCEPTED)
async def ingest_document(
    body: IngestDocumentRequest,
    background_tasks: BackgroundTasks,
    current_user: UserContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    resolver: Resolver = Depends(get_resolver),
    unpaywall: UnpaywallAdapter = Depends(get_unpaywall),
) -> dict[str, Any]:
    await check_url(body.source_url, body.access_type, resolver)
    justification = await justify_access(
        db, str(body.paper_id), body.source_url, body.access_type, unpaywall
    )
    document_id = uuid.uuid4()
    await db.execute(
        text(
            """
            INSERT INTO documents
                (id, paper_id, source_url, access_type, parse_status, user_id,
                 access_justification)
            VALUES (:id, :paper_id, :url, :type, 'pending', :user_id, :why)
            """
        ),
        {
            "id": str(document_id),
            "paper_id": str(body.paper_id),
            "url": body.source_url,
            "type": body.access_type,
            "user_id": str(current_user.user_id),
            "why": justification,
        },
    )
    await db.commit()
    background_tasks.add_task(process_document, document_id)
    return {
        "data": {"document_id": str(document_id), "status": "pending"},
        "meta": None,
        "error": None,
    }


@router.get("/status/{document_id}")
async def get_document_status(
    document_id: uuid.UUID,
    current_user: UserContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    row = await db.execute(
        text(
            """
            SELECT id, paper_id, access_type, user_id, parse_status, parser_used,
                   page_count, parsed_at, error_message, duplicate_of
            FROM documents
            WHERE id = :id
            """
        ),
        {"id": str(document_id)},
    )
    item = row.mappings().first()
    if not item:
        raise HTTPException(status_code=404, detail="Document not found")
    if not can_read(item["access_type"], item["user_id"], current_user.user_id):
        raise HTTPException(status_code=403, detail="This document belongs to another user")
    data = {key: value for key, value in item.items() if key != "user_id"}
    return {"data": data, "meta": None, "error": None}


@router.get("/chunks/{paper_id}")
async def get_paper_chunks(
    paper_id: uuid.UUID,
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=50, ge=1, le=100),
    current_user: UserContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    params = {"paper_id": str(paper_id), "user_id": str(current_user.user_id)}
    counts = (
        await db.execute(
            text(
                f"""
                SELECT count(*) AS documents,
                       count(*) FILTER (WHERE {VISIBLE_DOCUMENT_SQL}) AS visible
                FROM documents d WHERE d.paper_id = :paper_id
                """
            ),
            params,
        )
    ).one()
    if not counts.documents:
        raise HTTPException(status_code=404, detail="No document has been processed for this paper")
    if not counts.visible:
        raise HTTPException(status_code=403, detail="These documents belong to another user")

    base = f"""
        FROM document_chunks c JOIN documents d ON d.id = c.document_id
        WHERE c.paper_id = :paper_id AND {VISIBLE_DOCUMENT_SQL}
    """
    total = (await db.execute(text(f"SELECT count(*) {base}"), params)).scalar_one()
    rows = await db.execute(
        text(
            f"""
            SELECT c.id, c.document_id, c.chunk_index, c.page_number, c.char_offset,
                   c.section, c.token_count, c.text
            {base}
            ORDER BY c.document_id, c.chunk_index
            LIMIT :limit OFFSET :offset
            """
        ),
        {**params, "limit": per_page, "offset": (page - 1) * per_page},
    )
    return {
        "data": [dict(r) for r in rows.mappings()],
        "meta": {"page": page, "per_page": per_page, "total": total},
        "error": None,
    }
