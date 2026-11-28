"""Download, store, parse and chunk one document, in a background task."""

from __future__ import annotations

import asyncio
import tempfile
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import structlog
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.db import AsyncSessionLocal
from app.core.security import Resolver, SSRFError, system_resolver
from app.documents.access import can_read
from app.documents.chunker import Chunk, chunk_document
from app.documents.fetcher import DownloadedPdf, DownloadError, download_pdf
from app.documents.grobid_parser import GrobidError, GROBIDParser
from app.documents.parser_interface import ParsedDocument
from app.documents.pypdf_parser import PyPDFParser, count_pages
from app.outbox.indexing_queue import enqueue
from app.storage.supabase_storage_client import StorageError, SupabaseStorageClient

logger = structlog.get_logger(__name__)

RETRY_DELAYS = (2.0, 4.0, 8.0)


class ProcessingError(Exception):
    """The document cannot be processed; retrying would not help."""


@dataclass
class PipelineServices:
    storage: SupabaseStorageClient = field(default_factory=SupabaseStorageClient)
    grobid: GROBIDParser = field(default_factory=GROBIDParser)
    resolver: Resolver = system_resolver
    transport: Any = None  # replaces the network for PDF downloads in tests
    retry_delays: tuple[float, ...] = RETRY_DELAYS


async def process_document(
    document_id: uuid.UUID,
    services: PipelineServices | None = None,
    sessions: async_sessionmaker[AsyncSession] = AsyncSessionLocal,
) -> None:
    """Background task: opens its own database session and records the outcome."""
    services = services or PipelineServices()
    async with sessions() as db:
        row = await db.execute(
            text(
                "SELECT id, paper_id, source_url, access_type, user_id "
                "FROM documents WHERE id = :id"
            ),
            {"id": str(document_id)},
        )
        document = row.mappings().first()
        if document is None:
            logger.warning("document_missing", doc_id=str(document_id))
            return
        await db.execute(
            text(
                "UPDATE documents SET parse_status = 'processing', error_message = NULL "
                "WHERE id = :id"
            ),
            {"id": str(document_id)},
        )
        await db.commit()

        attempts = len(services.retry_delays) + 1
        for attempt in range(1, attempts + 1):
            try:
                await _run(db, dict(document), services)
                return
            except (DownloadError, StorageError) as exc:
                await db.rollback()
                if exc.retryable and attempt < attempts:
                    logger.warning(
                        "document_retry", doc_id=str(document_id), attempt=attempt, error=str(exc)
                    )
                    await asyncio.sleep(services.retry_delays[attempt - 1])
                    continue
                await _fail(db, document_id, str(exc))
                return
            except (SSRFError, ProcessingError) as exc:
                await db.rollback()
                await _fail(db, document_id, str(exc))
                return
            except Exception as exc:
                await db.rollback()
                logger.error("document_processing_error", doc_id=str(document_id), error=str(exc))
                await _fail(db, document_id, f"unexpected error: {type(exc).__name__}")
                return


async def _fail(db: AsyncSession, document_id: uuid.UUID, message: str) -> None:
    logger.error("document_processing_failed", doc_id=str(document_id), error=message)
    # The checksum is released so that the file can be processed again.
    await db.execute(
        text(
            "UPDATE documents SET parse_status = 'failed', error_message = :message, "
            "file_checksum = NULL WHERE id = :id"
        ),
        {"id": str(document_id), "message": message[:1000]},
    )
    await db.commit()


async def _claim_checksum(db: AsyncSession, document: dict[str, Any], sha256: str) -> str | None:
    """Record the checksum, or return the id of a readable document with the same file."""
    try:
        await db.execute(
            text("UPDATE documents SET file_checksum = :sha WHERE id = :id"),
            {"sha": sha256, "id": str(document["id"])},
        )
        await db.commit()
        return None
    except IntegrityError:
        await db.rollback()
    row = await db.execute(
        text("SELECT id, access_type, user_id FROM documents WHERE file_checksum = :sha"),
        {"sha": sha256},
    )
    other = row.first()
    if other is None or other.id == document["id"]:
        return None
    # A private copy of another user stays unknown to this one: process it separately.
    shareable = can_read(other.access_type, other.user_id, document["user_id"] or uuid.UUID(int=0))
    return str(other.id) if shareable else None


async def _parse(path: Path, services: PipelineServices) -> ParsedDocument:
    try:
        pages = await asyncio.to_thread(count_pages, path)
    except Exception as exc:
        raise ProcessingError(f"the PDF cannot be read: {type(exc).__name__}") from exc
    try:
        return await services.grobid.parse(path, pages)
    except GrobidError as exc:
        # The specified fallback; `parser_used` records which one produced the text.
        logger.warning("grobid_unavailable_using_pypdf", error=str(exc))
    try:
        return await asyncio.to_thread(PyPDFParser().parse, path)
    except Exception as exc:
        raise ProcessingError(f"text extraction failed: {type(exc).__name__}") from exc


async def _run(db: AsyncSession, document: dict[str, Any], services: PipelineServices) -> None:
    document_id = str(document["id"])
    access_type = document["access_type"]
    with tempfile.TemporaryDirectory(prefix="papertrail-pdf-") as directory:
        downloaded: DownloadedPdf = await download_pdf(
            document["source_url"],
            Path(directory),
            # Unpaywall locations are verified against the paper before this point.
            require_allowlist=access_type != "unpaywall_oa",
            resolver=services.resolver,
            transport=services.transport,
        )
        duplicate = await _claim_checksum(db, document, downloaded.sha256)
        if duplicate:
            await db.execute(
                text(
                    "UPDATE documents SET parse_status = 'complete', duplicate_of = :other, "
                    "parsed_at = now() WHERE id = :id"
                ),
                {"other": duplicate, "id": document_id},
            )
            await db.commit()
            logger.info("document_duplicate", doc_id=document_id, duplicate_of=duplicate)
            return

        bucket = "user-documents" if access_type == "user_upload" else "research-pdfs"
        storage_path = await services.storage.upload_pdf(
            bucket,
            f"papers/{document['paper_id']}/{downloaded.sha256}.pdf",
            await asyncio.to_thread(downloaded.path.read_bytes),
        )
        parsed = await _parse(downloaded.path, services)

    chunks = chunk_document(parsed)
    if not chunks:
        raise ProcessingError("no extractable text in the PDF")
    await _store(db, document, parsed, chunks, storage_path)
    logger.info(
        "document_processing_complete",
        doc_id=document_id,
        chunks=len(chunks),
        parser=parsed.parser_name,
    )


async def _store(
    db: AsyncSession,
    document: dict[str, Any],
    parsed: ParsedDocument,
    chunks: list[Chunk],
    storage_path: str,
) -> None:
    """Chunks, their index entries and the final status are one transaction."""
    document_id = str(document["id"])
    await db.execute(
        text("DELETE FROM document_chunks WHERE document_id = :id"), {"id": document_id}
    )
    rows = [
        {
            "id": str(uuid.uuid4()),
            "document_id": document_id,
            "paper_id": str(document["paper_id"]),
            "chunk_index": chunk.chunk_index,
            "text": chunk.text,
            "page_number": chunk.page_number,
            "char_offset": chunk.char_offset,
            "section": chunk.section,
            "token_count": chunk.token_count,
        }
        for chunk in chunks
    ]
    await db.execute(
        text(
            """
            INSERT INTO document_chunks (
                id, document_id, paper_id, chunk_index, text, page_number,
                char_offset, section, token_count
            )
            VALUES (
                :id, :document_id, :paper_id, :chunk_index, :text, :page_number,
                :char_offset, :section, :token_count
            )
            """
        ),
        rows,
    )
    for row in rows:
        await enqueue(db, entity_type="chunk", entity_id=str(row["id"]))
    await db.execute(
        text(
            """
            UPDATE documents
            SET parse_status = 'complete', parser_used = :parser, page_count = :pages,
                storage_path = :path, parsed_at = now()
            WHERE id = :id
            """
        ),
        {
            "id": document_id,
            "parser": parsed.parser_name,
            "pages": parsed.page_count,
            "path": storage_path,
        },
    )
    await db.commit()
