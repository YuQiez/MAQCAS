"""Versioned internal REST API package (/api/v1) for the decoupled Laravel dashboard."""

from src.dashboard.auth import verify_internal_bearer_token
from src.dashboard.router import ConsensusConfigUpdate, dashboard_router

__all__ = [
    "ConsensusConfigUpdate",
    "dashboard_router",
    "verify_internal_bearer_token",
]
