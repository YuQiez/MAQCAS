"""MACQAS System Dashboard UI, OAuth stub, and Configuration API package."""

from src.dashboard.auth import SESSION_COOKIE_NAME, auth_router, get_current_lead
from src.dashboard.router import DashboardConfigUpdate, dashboard_router

__all__ = [
    "DashboardConfigUpdate",
    "SESSION_COOKIE_NAME",
    "auth_router",
    "dashboard_router",
    "get_current_lead",
]
