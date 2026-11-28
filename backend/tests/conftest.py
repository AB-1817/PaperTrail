from __future__ import annotations

import os
import uuid
from collections.abc import AsyncGenerator

import pytest_asyncio
from httpx import ASGITransport, AsyncClient

# Point at the local Supabase test DB before importing app modules
os.environ.setdefault(
    "DATABASE_URL", "postgresql+asyncpg://postgres:postgres@localhost:54322/postgres"
)
os.environ.setdefault("SUPABASE_URL", "http://localhost:54321")
os.environ.setdefault("SUPABASE_ANON_KEY", "test-anon-key")
os.environ.setdefault("SUPABASE_SERVICE_ROLE_KEY", "test-service-role-key")
os.environ.setdefault("SUPABASE_JWT_ISSUER", "http://localhost:54321/auth/v1")
os.environ.setdefault(
    "SUPABASE_JWT_SECRET", "super-secret-jwt-token-with-at-least-32-characters-long"
)
os.environ.setdefault("QDRANT_URL", "http://localhost:6333")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379")
os.environ.setdefault("ENVIRONMENT", "test")
# Never load the real embedding model in tests, whatever the developer's .env says.
os.environ["EMBEDDING_BACKEND"] = "hash"
# One client address makes every test request; the limit has its own test.
os.environ["RATE_LIMIT"] = "100000/minute"

from app.core.config import Settings

# Tests never read the developer's .env, so they behave the same on every machine.
Settings.model_config["env_file"] = None


@pytest_asyncio.fixture
async def client() -> AsyncGenerator[AsyncClient, None]:
    from app.main import app

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as ac:
        yield ac


def make_jwt(user_id: uuid.UUID | None = None) -> str:
    """
    Create a signed HS256 JWT for testing.
    Uses the SUPABASE_JWT_SECRET from the environment.
    """
    import time

    import jwt as pyjwt

    uid = user_id or uuid.uuid4()
    secret = os.environ["SUPABASE_JWT_SECRET"]
    payload = {
        "sub": str(uid),
        "email": f"{uid}@test.example",
        "role": "authenticated",
        "aud": "authenticated",
        "iss": os.environ["SUPABASE_JWT_ISSUER"],
        "iat": int(time.time()),
        "exp": int(time.time()) + 3600,
    }
    return pyjwt.encode(payload, secret, algorithm="HS256")


def auth_headers(user_id: uuid.UUID | None = None) -> dict[str, str]:
    return {"Authorization": f"Bearer {make_jwt(user_id)}"}
