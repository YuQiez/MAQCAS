"""GitHub OAuth flow stub for Project Lead Dashboard access."""

from __future__ import annotations

import secrets
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from src.config.settings import MACQASSettings, get_settings
from src.dashboard.templates import render_login_page

SESSION_COOKIE_NAME = "macqas_lead_session"
STATE_COOKIE_NAME = "macqas_oauth_state"

auth_router = APIRouter(tags=["dashboard-auth"])


def get_current_lead(request: Request) -> dict[str, object]:
    """Read the active Project Lead stub session from cookies."""
    session_user = request.cookies.get(SESSION_COOKIE_NAME)
    if session_user:
        return {
            "authenticated": True,
            "user": session_user,
            "role": "project_lead",
            "provider": "github_oauth_stub",
        }
    return {
        "authenticated": False,
        "user": None,
        "role": "guest",
        "provider": "github_oauth_stub",
    }


@auth_router.get("/dashboard/login", response_class=HTMLResponse)
async def dashboard_login_page(
    request: Request,
    settings: MACQASSettings = Depends(get_settings),
) -> HTMLResponse:
    """Render the Project Lead GitHub OAuth login page."""
    return HTMLResponse(
        render_login_page(
            oauth_client_id=settings.github_oauth_client_id,
            session=get_current_lead(request),
        )
    )


@auth_router.get("/dashboard/auth/github")
async def github_oauth_start(
    settings: MACQASSettings = Depends(get_settings),
) -> RedirectResponse:
    """Initiate GitHub OAuth stub flow (redirects to local callback with CSRF state)."""
    state = secrets.token_urlsafe(16)
    query = urlencode(
        {
            "code": "stub-github-oauth-code",
            "state": state,
            "client_id": settings.github_oauth_client_id,
            "user": "project-lead",
        }
    )
    response = RedirectResponse(
        url=f"/dashboard/auth/github/callback?{query}",
        status_code=302,
    )
    response.set_cookie(STATE_COOKIE_NAME, state, httponly=True, samesite="lax")
    return response


@auth_router.get("/dashboard/auth/github/callback")
async def github_oauth_callback(
    request: Request,
    code: str = Query(..., min_length=1),
    state: str = Query(default=""),
    user: str = Query(default="project-lead"),
) -> RedirectResponse:
    """Complete GitHub OAuth stub handshake and issue a Project Lead session cookie."""
    expected_state = request.cookies.get(STATE_COOKIE_NAME)
    if expected_state and state and expected_state != state:
        return RedirectResponse(url="/dashboard/login?error=state_mismatch", status_code=302)

    safe_user = "".join(ch for ch in user if ch.isalnum() or ch in ("-", "_", ".")) or "project-lead"
    response = RedirectResponse(url="/dashboard", status_code=302)
    response.set_cookie(SESSION_COOKIE_NAME, safe_user, httponly=True, samesite="lax")
    response.delete_cookie(STATE_COOKIE_NAME)
    return response


@auth_router.post("/dashboard/logout")
async def dashboard_logout() -> RedirectResponse:
    """Clear the Project Lead session cookie."""
    response = RedirectResponse(url="/dashboard/login", status_code=302)
    response.delete_cookie(SESSION_COOKIE_NAME)
    return response


@auth_router.get("/api/dashboard/auth/status")
async def dashboard_auth_status(request: Request) -> JSONResponse:
    """Return sanitized authentication state for the dashboard UI."""
    return JSONResponse(get_current_lead(request))
