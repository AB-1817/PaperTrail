from __future__ import annotations

import asyncio
import contextlib
import uuid
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from app.auth.router import router as auth_router
from app.core.config import get_settings
from app.core.errors import register_exception_handlers
from app.core.health import router as health_router
from app.core.limits import BodyLimitMiddleware, RateLimitMiddleware
from app.core.logging import configure_logging, get_logger
from app.documents.router import router as documents_router
from app.evaluation.router import router as evaluation_router
from app.graph.router import router as graph_router
from app.ingestion.router import router as ingestion_router
from app.papers.router import router as papers_router
from app.rag.router import router as rag_router
from app.recommendations.router import router as recommendations_router
from app.reviews.router import router as reviews_router
from app.search.router import router as search_router
from app.workspace.router import collections_router
from app.workspace.router import router as workspace_router

configure_logging()
logger = get_logger(__name__)

settings = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    from app import background
    from app.core.sentry import init_sentry

    init_sentry()
    if not settings.run_worker_in_api:
        yield
        return

    # Refuse to start rather than run a worker that cannot index.
    await background.load_index_models()
    worker_task = asyncio.create_task(background.run_background_services())
    try:
        yield
    finally:
        worker_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await worker_task


def create_app() -> FastAPI:
    app = FastAPI(
        title="PaperTrail API",
        version="0.3.0",
        docs_url="/api/docs" if settings.environment == "development" else None,
        redoc_url="/api/redoc" if settings.environment == "development" else None,
        openapi_url="/api/openapi.json" if settings.environment == "development" else None,
        lifespan=lifespan,
    )

    # ── Request limits ─────────────────────────────────────────────────────────
    # Added before CORS, so CORS headers are also set on refusals. The last one added
    # runs first: a refused client's body is never read.
    app.add_middleware(BodyLimitMiddleware)
    app.add_middleware(RateLimitMiddleware)

    # ── CORS ───────────────────────────────────────────────────────────────────
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origins_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # ── Request ID middleware ──────────────────────────────────────────────────
    @app.middleware("http")
    async def request_id_middleware(request: Request, call_next: object) -> Response:
        request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        request.state.request_id = request_id
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(request_id=request_id)
        response: Response = await call_next(request)  # type: ignore[operator]
        response.headers["X-Request-ID"] = request_id
        return response

    # ── Exception handlers ────────────────────────────────────────────────────
    register_exception_handlers(app)

    # ── Routers (all prefixed under /api/v1) ──────────────────────────────────
    app.include_router(health_router, prefix="/api/v1")
    app.include_router(auth_router, prefix="/api/v1")
    app.include_router(papers_router, prefix="/api/v1")
    app.include_router(search_router, prefix="/api/v1")
    app.include_router(ingestion_router, prefix="/api/v1")
    app.include_router(workspace_router, prefix="/api/v1")
    app.include_router(collections_router, prefix="/api/v1")
    app.include_router(recommendations_router, prefix="/api/v1")
    app.include_router(documents_router, prefix="/api/v1")
    app.include_router(rag_router, prefix="/api/v1")
    app.include_router(reviews_router, prefix="/api/v1")
    app.include_router(graph_router, prefix="/api/v1")
    app.include_router(evaluation_router, prefix="/api/v1")

    return app


app = create_app()
