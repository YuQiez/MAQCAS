"""Bearer-token authentication for MACQAS internal REST APIs consumed by the Laravel dashboard."""

from __future__ import annotations

import hmac

from fastapi import Depends, Header, HTTPException, status

from src.config.settings import MACQASSettings, get_settings


def verify_internal_bearer_token(
    authorization: str | None = Header(default=None, alias="Authorization"),
    settings: MACQASSettings = Depends(get_settings),
) -> str:
    """Validate `Authorization: Bearer <MACQAS_INTERNAL_API_TOKEN>` in constant time.

    Returns 401 when the Authorization header is missing or malformed, and 403 when the
    bearer token does not match the configured internal API token.
    """
    expected = settings.macqas_internal_api_token.get_secret_value()
    if not expected:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Internal API token is not configured.",
        )

    if not authorization:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing Authorization Bearer token.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    scheme, _, provided = authorization.partition(" ")
    if scheme.lower() != "bearer" or not provided.strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Malformed Authorization header; expected 'Bearer <token>'.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not hmac.compare_digest(expected, provided.strip()):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid internal API bearer token.",
        )

    return provided.strip()
