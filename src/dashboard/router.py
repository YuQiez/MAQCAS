"""Versioned internal JSON REST API (/api/v1) for the decoupled Laravel System Dashboard."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from src.agents.schemas import AgentRole
from src.config.settings import MACQASSettings, get_settings
from src.consensus.audit import AuditStore, ConsensusAuditRecord, ObservabilityMetrics
from src.consensus.config import ConsensusConfig
from src.dashboard.auth import verify_internal_bearer_token
from src.orchestrator.debate import DebateEngine

dashboard_router = APIRouter(
    prefix="/api/v1",
    tags=["internal-api-v1"],
    dependencies=[Depends(verify_internal_bearer_token)],
)


class ConsensusConfigUpdate(BaseModel):
    """Validated payload for updating non-secret AI & consensus configuration (CR_06)."""

    # Reject unknown fields (such as raw api_key / github_token attempts) strictly.
    model_config = ConfigDict(extra="forbid")

    consensus_threshold: float | None = Field(default=None, ge=0.0, le=1.0)
    similarity_threshold: float | None = Field(default=None, ge=0.0, le=1.0)
    auto_post_threshold: float | None = Field(default=None, ge=0.0, le=1.0)
    human_review_threshold: float | None = Field(default=None, ge=0.0, le=1.0)
    max_debate_rounds: int | None = Field(default=None, ge=1, le=3)
    agent_weights: dict[AgentRole, float] | None = None
    agent_personas: dict[AgentRole, str] | None = None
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
    """Return AI & Consensus config strictly omitting all secret credentials (CR_06)."""
    return {
        "consensus_threshold": config.consensus_threshold,
        "similarity_threshold": config.similarity_threshold,
        "auto_post_threshold": config.auto_post_threshold,
        "human_review_threshold": config.human_review_threshold,
        "max_debate_rounds": config.max_debate_rounds,
        "convergence_confidence_delta": config.convergence_confidence_delta,
        "agent_weights": {role.value: weight for role, weight in config.agent_weights.items()},
        "agent_personas": {role.value: prompt for role, prompt in config.agent_personas.items()},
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


@dashboard_router.get("/dashboard/hub")
async def api_v1_dashboard_hub(
    request: Request,
    settings: MACQASSettings = Depends(get_settings),
) -> dict[str, Any]:
    """Main Dashboard Hub payload: webhook status, concurrency (/50), latency, recent PRs."""
    store = _get_audit_store(request)
    active = _get_active_concurrency(request)
    metrics = store.compute_metrics(
        active_concurrent_reviews=active,
        max_concurrent_reviews=settings.max_concurrent_reviews,
        token_budget_limit=settings.token_budget,
    )
    events = store.list_webhook_events(limit=25)
    audits = store.list_audits(limit=25)

    return {
        "webhook_listener": {
            "status": "online" if getattr(request.app.state, "review_queue", None) is not None else "degraded",
            "events_received": len(events),
            "last_event_at": events[0].timestamp.isoformat() if events else None,
        },
        "concurrency": {
            "active": active,
            "max": settings.max_concurrent_reviews,
        },
        "latency": {
            "median_seconds": metrics.median_latency_seconds,
            "median_sla_seconds": metrics.latency_sla_seconds,
            "median_within_sla": metrics.latency_within_sla,
            "p95_seconds": metrics.p95_latency_seconds,
            "p95_sla_seconds": metrics.p95_latency_sla_seconds,
            "p95_within_sla": metrics.p95_latency_within_sla,
        },
        "prs_analyzed_today": metrics.prs_analyzed_today,
        "total_reviews": metrics.total_reviews,
        "webhook_feed": [e.model_dump(mode="json") for e in events],
        "recent_prs": [
            {
                "review_id": a.audit_id,
                "repo_full_name": a.repo_full_name,
                "pr_number": a.pr_number,
                "pr_title": a.pr_title,
                "head_sha": a.head_sha,
                "debate_rounds_executed": a.debate_rounds_executed,
                "auto_posted_count": a.auto_posted_count,
                "human_review_count": a.human_review_count,
                "discarded_count": a.discarded_count,
                "meta_arbitrations_triggered": a.meta_arbitrations_triggered,
                "total_tokens_used": a.total_tokens_used,
                "latency_seconds": a.latency_seconds,
                "final_routing_outcome": a.final_routing_outcome,
                "created_at": a.created_at.isoformat(),
            }
            for a in audits
        ],
    }


@dashboard_router.get("/reviews/{review_id}/audit", response_model=ConsensusAuditRecord)
async def api_v1_review_audit(
    review_id: str,
    request: Request,
) -> ConsensusAuditRecord:
    """Return a non-PII, diff-scrubbed PR Audit Trail record (CR_09)."""
    audit = _get_audit_store(request).get_audit(review_id)
    if audit is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Review audit '{review_id}' not found.",
        )
    return audit


@dashboard_router.get("/observability", response_model=ObservabilityMetrics)
async def api_v1_observability(
    request: Request,
    settings: MACQASSettings = Depends(get_settings),
) -> ObservabilityMetrics:
    """Return latency SLAs (<=2m median / <=5m p95), token usage vs 100k, and Agent Agreement Matrix + Cohen's kappa."""
    store = _get_audit_store(request)
    return store.compute_metrics(
        active_concurrent_reviews=_get_active_concurrency(request),
        max_concurrent_reviews=settings.max_concurrent_reviews,
        token_budget_limit=settings.token_budget,
    )


@dashboard_router.get("/config/consensus")
async def api_v1_get_consensus_config(
    request: Request,
    settings: MACQASSettings = Depends(get_settings),
) -> dict[str, Any]:
    """Read non-secret AI & consensus configuration (CR_06)."""
    config = _get_consensus_config(request, settings)
    return _serialize_sanitized_config(settings, config)


@dashboard_router.put("/config/consensus")
async def api_v1_update_consensus_config(
    update: ConsensusConfigUpdate,
    request: Request,
    settings: MACQASSettings = Depends(get_settings),
) -> dict[str, Any]:
    """Validate and apply non-secret AI & consensus configuration updates (CR_03, CR_06, CR_07)."""
    current = _get_consensus_config(request, settings)
    merged_weights = dict(current.agent_weights)
    if update.agent_weights is not None:
        merged_weights.update(update.agent_weights)

    merged_personas = dict(current.agent_personas)
    if update.agent_personas is not None:
        merged_personas.update(update.agent_personas)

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
        "agent_personas": merged_personas,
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

    # Propagate updated thresholds, personas, and debate limits to live orchestrator components.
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
        for agent in getattr(orchestrator, "active_agents", []):
            persona_text = validated.agent_personas.get(agent.agent_role)
            if persona_text and hasattr(agent, "set_persona"):
                agent.set_persona(persona_text)

    return _serialize_sanitized_config(settings, validated)
