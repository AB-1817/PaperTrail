"""Who may call what (PAPERTRAIL.md 14.2). Every route is listed here or requires sign-in."""

from __future__ import annotations

import re
import uuid
from collections.abc import AsyncGenerator, Iterator
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.limits import reset_rate_limits
from app.embeddings.models import get_model_provider
from app.ingestion import router as ingestion_router
from app.ingestion.persist import persist_batch
from app.main import app
from app.providers.openalex import OpenAlexAdapter
from app.search.index import VectorIndex, get_vector_index
from tests.integration.factories import count, paper
from tests.integration.search_support import Sessions, StubModelProvider
from tests.integration.users import api_client, make_user

# Reachable without signing in: reading the shared library.
PUBLIC = {
    ("GET", "/api/v1/health/live"),
    ("GET", "/api/v1/health/ready"),
    ("GET", "/api/v1/search"),
    ("POST", "/api/v1/search"),
    ("GET", "/api/v1/papers"),
    ("GET", "/api/v1/papers/{paper_id}"),
    ("GET", "/api/v1/papers/{paper_id}/references"),
    ("GET", "/api/v1/graph/seed/{paper_id}"),
    ("GET", "/api/v1/graph/expand/{paper_id}"),
    ("GET", "/api/v1/graph/topics"),
    ("GET", "/api/v1/recommendations/content/{paper_id}"),
    ("GET", "/api/v1/recommendations/citation/{paper_id}"),
}
ADMIN_ONLY = {
    ("POST", "/api/v1/ingestion/trigger"),
    ("POST", "/api/v1/evaluation/datasets"),
    ("POST", "/api/v1/evaluation/datasets/{dataset_id}/judgments"),
    ("POST", "/api/v1/evaluation/experiments"),
    ("POST", "/api/v1/evaluation/experiments/{experiment_id}/run"),
    ("POST", "/api/v1/evaluation/rag/judgments"),
}


def routes() -> Iterator[tuple[str, str]]:
    """Every operation of the API, as its generated description lists it."""
    for path, operations in app.openapi()["paths"].items():
        for method in sorted(operations):
            yield method.upper(), path


def concrete(path: str) -> str:
    return re.sub(r"\{[^}]+\}", str(uuid.uuid4()), path)


PROTECTED = sorted(set(routes()) - PUBLIC)


def test_the_public_and_admin_lists_name_existing_routes() -> None:
    existing = set(routes())

    assert PUBLIC <= existing, PUBLIC - existing
    assert ADMIN_ONLY <= existing, ADMIN_ONLY - existing
    assert len(PROTECTED) >= 40


def test_no_route_is_hidden_from_the_api_description() -> None:
    """A hidden route would escape the sign-in check below."""
    sources = Path(__file__).parents[2].joinpath("app").rglob("*.py")

    assert not [p.name for p in sources if "include_in_schema" in p.read_text("utf-8")]


@pytest.mark.parametrize(("method", "path"), PROTECTED)
async def test_a_non_public_route_requires_sign_in(
    client: AsyncClient, method: str, path: str
) -> None:
    response = await client.request(method, concrete(path), json={})

    assert response.status_code == 401, (method, path, response.text)


@pytest_asyncio.fixture
async def api(
    db: AsyncSession, sessions: Sessions, index: VectorIndex, provider: StubModelProvider
) -> AsyncGenerator[tuple[AsyncClient, Any], None]:
    overrides = {get_vector_index: lambda: index, get_model_provider: lambda: provider}
    async with api_client(sessions, overrides) as (client, sign_in):
        yield client, sign_in


@pytest.mark.parametrize(("method", "path"), sorted(ADMIN_ONLY))
async def test_an_ordinary_user_cannot_use_admin_routes(
    db: AsyncSession, api: tuple[AsyncClient, Any], method: str, path: str
) -> None:
    client, sign_in = api
    sign_in(await make_user(db))

    response = await client.request(method, concrete(path), json={})

    assert response.status_code == 403, (method, path, response.text)


async def test_an_admin_may_trigger_ingestion_and_only_owner_or_admin_see_the_job(
    db: AsyncSession, api: tuple[AsyncClient, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def no_run(**kwargs: object) -> None:
        return None

    monkeypatch.setattr(ingestion_router, "run_ingestion", no_run)
    client, sign_in = api
    admin, other_admin, user = (
        await make_user(db, is_admin=True),
        await make_user(db, is_admin=True),
        await make_user(db),
    )
    sign_in(admin)
    created = await client.post(
        "/api/v1/ingestion/trigger", json={"provider": "arxiv", "query": "graphs"}
    )
    job = created.json()["job_id"]

    seen = {}
    for name, who in (("owner", admin), ("admin", other_admin), ("user", user)):
        sign_in(who)
        seen[name] = (await client.get(f"/api/v1/ingestion/jobs/{job}")).status_code
    listed = (await client.get("/api/v1/ingestion/jobs")).json()["data"]

    assert created.status_code == 202
    assert seen == {"owner": 200, "admin": 200, "user": 403}
    assert listed == []


async def test_anonymous_requests_never_fetch_or_store_a_paper(
    db: AsyncSession, api: tuple[AsyncClient, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def forbidden(self: object, doi: str) -> None:
        raise AssertionError("an anonymous request reached a provider")

    monkeypatch.setattr(OpenAlexAdapter, "get_by_doi", forbidden)
    client, _ = api

    response = await client.get("/api/v1/papers/10.1/unknown")

    assert response.status_code == 404
    assert await count(db, "papers") == 0


@pytest.mark.parametrize(
    "table",
    [
        "profiles",
        "collections",
        "collection_papers",
        "saved_papers",
        "notes",
        "tags",
        "paper_tags",
        "reading_progress",
        "literature_reviews",
        "recommendation_events",
    ],
)
async def test_row_level_security_hides_another_users_rows(db: AsyncSession, table: str) -> None:
    """With the database role and claims the Data API would use."""
    owner, other = await make_user(db), await make_user(db)
    outcome = await persist_batch(db, [paper("W1")])
    paper_id = outcome.stored[0][1].paper_id
    params = {"user": str(owner.user_id), "paper": paper_id, "id": str(uuid.uuid4())}
    statements = [
        "INSERT INTO collections (id, user_id, name) VALUES (:id, :user, 'c')",
        "INSERT INTO collection_papers (collection_id, paper_id) VALUES (:id, :paper)",
        "INSERT INTO saved_papers (user_id, paper_id) VALUES (:user, :paper)",
        "INSERT INTO notes (user_id, paper_id, content) VALUES (:user, :paper, 'n')",
        "INSERT INTO tags (id, user_id, name) VALUES (:id, :user, 't')",
        "INSERT INTO paper_tags (paper_id, tag_id, user_id) VALUES (:paper, :id, :user)",
        "INSERT INTO reading_progress (user_id, paper_id, status) "
        "VALUES (:user, :paper, 'read')",
        "INSERT INTO literature_reviews (user_id, title) VALUES (:user, 'r')",
        "INSERT INTO recommendation_events (user_id, paper_id, event_type) "
        "VALUES (:user, :paper, 'view')",
    ]
    for statement in statements:
        await db.execute(text(statement), params)
    await db.commit()
    visible = text(f"SELECT count(*) FROM {table}")

    counts = {}
    for name, who in (("owner", owner), ("other", other)):
        await db.execute(text("SET LOCAL ROLE authenticated"))
        await db.execute(
            text("SELECT set_config('request.jwt.claim.sub', :sub, true)"),
            {"sub": str(who.user_id)},
        )
        counts[name] = (await db.execute(visible)).scalar_one()
        await db.rollback()

    # `make_user` gives each user one profile row.
    assert counts == {"owner": 1, "other": 1 if table == "profiles" else 0}


@pytest.mark.parametrize("chunked", [False, True])
async def test_an_oversized_body_is_refused_while_it_streams(
    client: AsyncClient, chunked: bool
) -> None:
    sent: list[int] = []

    async def pieces() -> AsyncGenerator[bytes, None]:
        for _ in range(40):
            sent.append(1)
            yield b"x" * 65_536

    content: Any = pieces() if chunked else b"x" * (2 * 1024 * 1024)

    response = await client.post(
        "/api/v1/search", content=content, headers={"Content-Type": "application/json"}
    )

    assert response.status_code == 413
    assert response.json()["error"]["code"] == "REQUEST_TOO_LARGE"
    # Reading stops soon after the limit is passed.
    assert len(sent) <= 18


async def test_requests_over_the_rate_limit_get_429(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "rate_limit", "3/minute")
    reset_rate_limits()
    try:
        codes = [(await client.get("/api/v1/health/live")).status_code for _ in range(5)]
        last = await client.get("/api/v1/search", headers={"Origin": "http://localhost:3000"})
    finally:
        reset_rate_limits()

    assert codes == [200, 200, 200, 429, 429]
    # The limit covers every route, and a browser can read the refusal.
    assert last.status_code == 429
    assert last.json()["error"]["code"] == "RATE_LIMITED"
    assert last.headers["access-control-allow-origin"] == "http://localhost:3000"


async def test_readiness_does_not_reveal_internal_errors(
    db: AsyncSession, api: tuple[AsyncClient, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    original = AsyncSession.execute

    async def failing(self: AsyncSession, *args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("password authentication failed for user 'secret-user'")

    client, _ = api
    monkeypatch.setattr(AsyncSession, "execute", failing)
    response = await client.get("/api/v1/health/ready")
    monkeypatch.setattr(AsyncSession, "execute", original)

    assert response.json()["checks"]["database"] == "unavailable"
    assert "secret-user" not in response.text
