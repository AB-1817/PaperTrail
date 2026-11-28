"""The signing algorithm named in a token selects how it is verified, safely."""

from __future__ import annotations

import time
import uuid
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec

from app.auth import token_verifier
from app.auth.token_verifier import TokenVerificationError, verify_token
from app.core.config import get_settings

SECRET = "super-secret-jwt-token-with-at-least-32-characters-long"
ISSUER = "http://localhost:54321/auth/v1"
PRIVATE = ec.generate_private_key(ec.SECP256R1())


def claims(**extra: Any) -> dict[str, Any]:
    now = int(time.time())
    return {
        "sub": str(uuid.uuid4()),
        "aud": "authenticated",
        "iss": ISSUER,
        "iat": now,
        "exp": now + 600,
        "role": "authenticated",
        **extra,
    }


@pytest.fixture(autouse=True)
def configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "supabase_jwt_secret", SECRET)
    monkeypatch.setattr(get_settings(), "supabase_jwt_issuer", ISSUER)

    async def keys(force_refresh: bool = False) -> list[dict[str, Any]]:
        jwk = jwt.algorithms.ECAlgorithm.to_jwk(PRIVATE.public_key(), as_dict=True)
        return [{**jwk, "kid": "k1", "alg": "ES256"}]

    monkeypatch.setattr(token_verifier.jwks_client, "get_keys", keys)


async def test_an_es256_token_is_accepted_even_when_a_secret_is_configured() -> None:
    token = jwt.encode(claims(), PRIVATE, algorithm="ES256", headers={"kid": "k1"})

    assert (await verify_token(token)).is_admin is False


async def test_an_hs256_token_is_refused_without_a_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "supabase_jwt_secret", "")
    token = jwt.encode(claims(), SECRET, algorithm="HS256")

    with pytest.raises(TokenVerificationError, match="no shared secret"):
        await verify_token(token)


@pytest.mark.parametrize("algorithm", ["none", "HS512"])
async def test_other_algorithms_are_refused(algorithm: str) -> None:
    key = None if algorithm == "none" else SECRET * 2
    token = jwt.encode(claims(), key, algorithm=algorithm)

    with pytest.raises(TokenVerificationError, match="Unsupported algorithm"):
        await verify_token(token)


async def test_a_malformed_token_is_refused() -> None:
    with pytest.raises(TokenVerificationError):
        await verify_token("not.a.token")


@pytest.mark.parametrize(
    ("extra", "admin"),
    [
        ({"app_metadata": {"role": "admin"}}, True),
        ({"app_metadata": {"role": "editor"}}, False),
        # A user can write user_metadata, so it never grants anything.
        ({"user_metadata": {"role": "admin"}}, False),
        ({"app_metadata": "admin"}, False),
        ({"role": "authenticated"}, False),
    ],
)
async def test_only_app_metadata_makes_an_admin(extra: dict[str, Any], admin: bool) -> None:
    token = jwt.encode(claims(**extra), SECRET, algorithm="HS256")

    assert (await verify_token(token)).is_admin is admin
