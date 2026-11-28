from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

import jwt
import structlog

from app.auth.jwks_client import jwks_client
from app.core.config import get_settings

logger = structlog.get_logger(__name__)


class TokenVerificationError(Exception):
    pass


@dataclass(frozen=True)
class VerifiedClaims:
    user_id: uuid.UUID
    email: str | None
    role: str


async def verify_token(token: str) -> VerifiedClaims:
    """
    Verify a Supabase JWT.

    Supabase projects use HS256 by default (signed with the JWT secret).
    RS256/ES256 projects expose a JWKS endpoint. We support all three:
      - If supabase_jwt_secret is set → HS256 verification.
      - Otherwise → RS256 or ES256 via JWKS (algorithm detected from token header).
    """
    settings = get_settings()

    try:
        if settings.supabase_jwt_secret:
            payload = _verify_hs256(token, settings)
        else:
            payload = await _verify_jwks(token, settings)
    except jwt.ExpiredSignatureError as exc:
        raise TokenVerificationError("Token has expired") from exc
    except jwt.InvalidAudienceError as exc:
        raise TokenVerificationError("Invalid token audience") from exc
    except jwt.InvalidIssuerError as exc:
        raise TokenVerificationError("Invalid token issuer") from exc
    except jwt.PyJWTError as exc:
        raise TokenVerificationError(f"Token verification failed: {exc}") from exc

    sub = payload.get("sub", "")
    if not sub or not str(sub).strip():
        raise TokenVerificationError("Token missing or empty 'sub' claim")

    try:
        user_id = uuid.UUID(sub)
    except ValueError as exc:
        raise TokenVerificationError("Token 'sub' claim is not a valid UUID") from exc

    return VerifiedClaims(
        user_id=user_id,
        email=payload.get("email"),
        role=payload.get("role", "authenticated"),
    )


def _verify_hs256(token: str, settings: Any) -> dict[str, Any]:
    payload = jwt.decode(
        token,
        settings.supabase_jwt_secret,
        algorithms=["HS256"],
        audience="authenticated",
        issuer=settings.supabase_jwt_issuer,
        options={"require": ["exp", "iss", "aud"]},
    )
    # PyJWT's 'require' accepts empty strings; enforce non-empty sub explicitly
    if not payload.get("sub", "").strip():
        raise jwt.MissingRequiredClaimError("sub")
    return payload


async def _verify_jwks(token: str, settings: Any) -> dict[str, Any]:
    """Verify RS256 or ES256 token via JWKS endpoint."""
    header = jwt.get_unverified_header(token)
    kid = header.get("kid")
    alg = header.get("alg", "RS256")

    if alg not in ("RS256", "ES256"):
        raise TokenVerificationError(f"Unsupported algorithm in token header: {alg}")

    keys = await jwks_client.get_keys()
    public_key = _find_key(keys, kid, alg)

    if public_key is None:
        keys = await jwks_client.get_keys(force_refresh=True)
        public_key = _find_key(keys, kid, alg)

    if public_key is None:
        raise TokenVerificationError(f"No matching JWKS key for kid='{kid}' alg='{alg}'")

    return jwt.decode(
        token,
        public_key,
        algorithms=[alg],
        audience="authenticated",
        issuer=settings.supabase_jwt_issuer,
        options={"require": ["sub", "exp", "iss", "aud"]},
    )


async def _verify_rs256(token: str, settings: Any) -> dict[str, Any]:
    """Legacy alias kept for backward compatibility."""
    return await _verify_jwks(token, settings)


def _find_key(keys: list[dict[str, Any]], kid: str | None, alg: str = "RS256") -> Any:
    for key_data in keys:
        if kid is not None and key_data.get("kid") != kid:
            continue
        try:
            if alg == "ES256":
                return jwt.algorithms.ECAlgorithm.from_jwk(key_data)
            return jwt.algorithms.RSAAlgorithm.from_jwk(key_data)
        except Exception as exc:
            logger.warning("jwks_key_unusable", kid=key_data.get("kid"), error=str(exc))
            continue
    return None
