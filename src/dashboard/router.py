"""FastAPI Dashboard UI routes and JSON APIs for Hub, Audit Trail, Observability, and Config."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field, ValidationError

from src.agents.schemas import AgentRole
from src.config.settings import MACQASSettings, get_settings
from src.consensus.audit import AuditStore, ConsensusAuditRecord, ObservabilityMetrics
from src.consensus.config import ConsensusConfig
from src.dashboard.auth import auth_router, get_current_lead
from src.dashboard.templates import (
    render_config_view,
    render_dashboard_hub,
    render_observability_view,
    render_pr_audit_trail,
)
from src.orchestrator.debate import DebateEngine

dashboard_router = APIRouter(tags=["dashboard"])
dashboard_router.include_router(auth_router)


class DashboardConfigUpdate(BaseModel):
    """Validated payload for live AI & Consensus configuration updates (no secrets)."""

    consensus_threshold: float | None = Field(default=None, ge=0.0, le=1.0)
    similarity_threshold: float | None = Field(default=None, ge=0.0, le=1.0)
    auto_post_threshold: float | None = Field(default=None, ge=0.0, le=1.0)
    human_review_threshold: float | None = Field(default=None, ge=0.0, le=1.0)
    max_debate_rounds: int | None = Field(default=None, ge=1, le=3)
    agent_weights: dict[AgentRole, float] | None = None
    llm_model: str | None = Field(default=None, min_length=1)
    llm_provider: Literal["openai_compatible", "ollama"] | None = None


def _get_audit_store(request: Request) -> AuditStore:
    store: AuditStore | None = getattr(request.app.state, "audit_store", None)
    if store is None:
        store = AuditStore()
        request.app.state.audit_store = store
    return store


def _get_consensus_config(request: Request, settings: MACQASSettings) -> ConsensusConfig:
    cfg: ConsensusConfig | None = getattr(request.app.state, "consensus_config", None)
    if cfg is None:
        cfg = ConsensusConfig.from_settings(settings)
        request.app.state.consensus_config = cfg
    return cfg


def _get_active_concurrency(request: Request) -> int:
    orchestrator = getattr(request.app.state, "orchestrator", None)
    return int(getattr(orchestrator, "active_session_count", 0))


def _serialize_sanitized_config(
    settings: MACQASSettings,
    config: ConsensusConfig,
) -> dict[str, Any]:
    """Return AI & Consensus configuration strictly omitting all secret values."""
    return {
        "consensus_threshold": config.consensus_threshold,
        "similarity_threshold": config.similarity_threshold,
        "auto_post_threshold": config.auto_post_threshold,
        "human_review_threshold": config.human_review_threshold,
        "max_debate_rounds": config.max_debate_rounds,
        "convergence_confidence_delta": config.convergence_confidence_delta,
        "agent_weights": {role.value: weight for role, weight in config.agent_weights.items()},
        "llm_provider": settings.llm_provider,
        "llm_model": settings.llm_model,
        "llm_temperature": settings.llm_temperature,
        "llm_do_sample": settings.llm_do_sample,
        "llm_seed": settings.llm_seed,
        "token_budget": settings.token_budget,
        "max_concurrent_reviews": settings.max_concurrent_reviews,
        "llm_api_key_configured": bool(settings.llm_api_key.get_secret_value()),
        "github_token_configured": bool(settings.github_token.get_secret_value()),
        "github_webhook_secret_configured": bool(settings.github_webhook_secret.get_secret_value()),
    }


@dashboard_router.get("/dashboard", response_class=HTMLResponse)
async def dashboard_hub_view(
    request: Request,
    settings: MACQASSettings = Depends(get_settings),
) -> HTMLResponse:
    """Main Dashboard Hub: webhook feed, recent PR summaries, latency SLA, concurrency."""
    store = _get_audit_store(request)
    metrics = store.compute_metrics(
        active_concurrent_reviews=_get_active_concurrency(request),
        max_concurrent_reviews=settings.max_concurrent_reviews,
        token_budget_limit=settings.token_budget,
    )
    return HTMLResponse(
        render_dashboard_hub(
            metrics=metrics,
            audits=store.list_audits(limit=25),
            events=store.list_webhook_events(limit=25),
            session=get_current_lead(request),
        )
    )


@dashboard_router.get("/dashboard/pr/{audit_id}", response_class=HTMLResponse)
async def dashboard_pr_audit_view(
    audit_id: str,
    request: Request,
) -> HTMLResponse:
    """PR Audit Trail View (Branch A): header, verdict card, line map, debate accordion, Meta-Agent panel."""
    store = _get_audit_store(request)
    audit = store.get_audit(audit_id)
    if audit is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Audit record '{audit_id}' not found.",
        )
    return HTMLResponse(
        render_pr_audit_trail(
            audit=audit,
            session=get_current_lead(request),
        )
    )


@dashboard_router.get("/dashboard/observability", response_class=HTMLResponse)
async def dashboard_observability_view(
    request: Request,
    settings: MACQASSettings = Depends(get_settings),
) -> HTMLResponse:
    """System Observability View (Branch B): latency, throughput, concurrency, token budget."""
    store = _get_audit_store(request)
    metrics = store.compute_metrics(
        active_concurrent_reviews=_get_active_concurrency(request),
        max_concurrent_reviews=settings.max_concurrent_reviews,
        token_budget_limit=settings.token_budget,
    )
    return HTMLResponse(
        render_observability_view(
            metrics=metrics,
            session=get_current_lead(request),
        )
    )


@dashboard_router.get("/dashboard/config", response_class=HTMLResponse)
async def dashboard_config_view(
    request: Request,
    settings: MACQASSettings = Depends(get_settings),
) -> HTMLResponse:
    """AI & Consensus Configuration View (no secrets exposed)."""
    config = _get_consensus_config(request, settings)
    payload = _serialize_sanitized_config(settings, config)
    return HTMLResponse(
        render_config_view(
            config_payload=payload,
            session=get_current_lead(request),
        )
    )


@dashboard_router.get("/api/dashboard/overview")
async def api_dashboard_overview(
    request: Request,
    settings: MACQASSettings = Depends(get_settings),
) -> dict[str, Any]:
    """JSON overview backing the live Dashboard Hub."""
    store = _get_audit_store(request)
    metrics = store.compute_metrics(
        active_concurrent_reviews=_get_active_concurrency(request),
        max_concurrent_reviews=settings.max_concurrent_reviews,
        token_budget_limit=settings.token_budget,
    )
    return {
        "metrics": metrics.model_dump(mode="json"),
        "recent_audits": [a.model_dump(mode="json") for a in store.list_audits(limit=25)],
        "webhook_events": [e.model_dump(mode="json") for e in store.list_webhook_events(limit=25)],
    }


@dashboard_router.get("/api/dashboard/audits", response_model=list[ConsensusAuditRecord])
async def api_list_audits(request: Request) -> list[ConsensusAuditRecord]:
    """List recent diff-scrubbed, non-PII PR audit records."""
    return _get_audit_store(request).list_audits(limit=50)


@dashboard_router.get("/api/dashboard/audits/{audit_id}", response_model=ConsensusAuditRecord)
async def api_get_audit(audit_id: str, request: Request) -> ConsensusAuditRecord:
    """Return a single PR Audit Trail JSON record (Branch A)."""
    audit = _get_audit_store(request).get_audit(audit_id)
    if audit is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Audit record '{audit_id}' not found.",
        )
    return audit


@dashboard_router.get("/api/dashboard/observability", response_model=ObservabilityMetrics)
async def api_observability_metrics(
    request: Request,
    settings: MACQASSettings = Depends(get_settings),
) -> ObservabilityMetrics:
    """Return latency SLA, concurrency, and token budget observability metrics (Branch B)."""
    store = _get_audit_store(request)
    return store.compute_metrics(
        active_concurrent_reviews=_get_active_concurrency(request),
        max_concurrent_reviews=settings.max_concurrent_reviews,
        token_budget_limit=settings.token_budget,
    )


@dashboard_router.get("/api/dashboard/config")
async def api_get_config(
    request: Request,
    settings: MACQASSettings = Depends(get_settings),
) -> dict[str, Any]:
    """Return sanitized AI & Consensus configuration (never exposes raw secrets)."""
    config = _get_consensus_config(request, settings)
    return _serialize_sanitized_config(settings, config)


@dashboard_router.put("/api/dashboard/config")
async def api_update_config(
    update: DashboardConfigUpdate,
    request: Request,
    settings: MACQASSettings = Depends(get_settings),
) -> dict[str, Any]:
    """Validate and apply live AI & Consensus configuration updates."""
    current = _get_consensus_config(request, settings)
    merged_weights = dict(current.agent_weights)
    if update.agent_weights is not None:
        merged_weights.update(update.agent_weights)

    candidate_data = {
        "consensus_threshold": (
            update.consensus_threshold
            if update.consensus_threshold is not None
            else current.consensus_threshold
        ),
        "similarity_threshold": (
            update.similarity_threshold
            if update.similarity_threshold is not None
            else current.similarity_threshold
        ),
        "auto_post_threshold": (
            update.auto_post_threshold
            if update.auto_post_threshold is not None
            else current.auto_post_threshold
        ),
        "human_review_threshold": (
            update.human_review_threshold
            if update.human_review_threshold is not None
            else current.human_review_threshold
        ),
        "max_debate_rounds": (
            update.max_debate_rounds
            if update.max_debate_rounds is not None
            else current.max_debate_rounds
        ),
        "convergence_confidence_delta": current.convergence_confidence_delta,
        "borderline_margin": current.borderline_margin,
        "specialization_boost": current.specialization_boost,
        "agent_weights": merged_weights,
    }

    try:
        validated = ConsensusConfig.model_validate(candidate_data)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=exc.errors(include_context=False),
        ) from exc

    request.app.state.consensus_config = validated
    if update.llm_model is not None:
        settings.llm_model = update.llm_model
    if update.llm_provider is not None:
        settings.llm_provider = update.llm_provider

    # Propagate updated consensus config to live orchestrator engines if wired.
    orchestrator = getattr(request.app.state, "orchestrator", None)
    if orchestrator is not None:
        consensus_engine = getattr(orchestrator, "_consensus_engine", None)
        if consensus_engine is not None:
            consensus_engine.config = validated
        debate_engine = getattr(orchestrator, "_debate_engine", None)
        if debate_engine is not None:
            orchestrator._debate_engine = DebateEngine(
                max_rounds=validated.max_debate_rounds,
                confidence_shift_threshold=validated.convergence_confidence_delta,
                token_budget=settings.token_budget,
            )

    return _serialize_sanitized_config(settings, validated)
