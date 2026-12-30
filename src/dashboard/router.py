"""Versioned internal JSON REST API (/api/v1) for the decoupled Laravel System Dashboard."""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Literal
from uuid import uuid4

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from src.agents.schemas import AgentRole
from src.config.settings import MACQASSettings, get_settings
from src.consensus.audit import (
    AuditClusterDecision,
    AuditStore,
    ConsensusAuditRecord,
    ObservabilityMetrics,
)
from src.consensus.config import ConsensusConfig
from src.dashboard.auth import verify_internal_bearer_token
from src.ingestion.models import ReviewJob
from src.orchestrator.debate import DebateEngine
from src.orchestrator.progress import ReviewProgressSnapshot, ReviewProgressStore, ReviewStage
from src.parser.github_client import GitHubClientProtocol, GitHubRestClient
from src.parser.repo_context import (
    RepositoryContextProfile,
    RepositoryContextStore,
    initialize_repository_profile,
)

logger = logging.getLogger(__name__)

dashboard_router = APIRouter(
    prefix="/api/v1",
    tags=["internal-api-v1"],
    dependencies=[Depends(verify_internal_bearer_token)],
)


class ConsensusConfigUpdate(BaseModel):
    """Validated payload for updating non-secret AI & consensus configuration (CR_06)."""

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


class RepositoryInitializeRequest(BaseModel):
    """Payload for initializing a GitHub repository/branch into MACQAS (token never persisted)."""

    model_config = ConfigDict(extra="forbid")

    repo_full_name: str = Field(..., pattern=r"^[^/]+/[^/]+$")
    branch: str | None = Field(default=None, min_length=1)
    default_branch: str = Field(default="main", min_length=1)
    access_mode: Literal["writable", "read_only_public"] = "writable"
    is_external: bool = False
    github_access_token: SecretStr | None = Field(
        default=None,
        description="Optional ephemeral user OAuth token; used only for this request and never stored.",
    )


class OnDemandReviewRequest(BaseModel):
    """Optional ephemeral OAuth token, branch hint, and publish mode when triggering a PR review."""

    model_config = ConfigDict(extra="forbid")

    github_access_token: SecretStr | None = None
    branch: str | None = None
    publish_to_github: bool | None = None


class FindingPostRequest(BaseModel):
    """Optional ephemeral OAuth token and custom note when approving & posting a human-review finding."""

    model_config = ConfigDict(extra="forbid")

    github_access_token: SecretStr | None = None
    note: str = Field(default="")


class FindingDismissRequest(BaseModel):
    """Optional rationale when dismissing a human-review finding in the audit trail."""

    model_config = ConfigDict(extra="forbid")

    reason: str = Field(default="Dismissed by human reviewer.")


def _get_audit_store(request: Request) -> AuditStore:
    store: AuditStore | None = getattr(request.app.state, "audit_store", None)
    if store is None:
        store = AuditStore()
        request.app.state.audit_store = store
    return store


def _get_repo_store(request: Request) -> RepositoryContextStore:
    store: RepositoryContextStore | None = getattr(request.app.state, "repo_store", None)
    if store is None:
        store = RepositoryContextStore()
        request.app.state.repo_store = store
    return store


def _get_progress_store(request: Request) -> ReviewProgressStore:
    store: ReviewProgressStore | None = getattr(request.app.state, "progress_store", None)
    if store is None:
        store = ReviewProgressStore()
        request.app.state.progress_store = store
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


def _resolve_github_client(
    request: Request,
    settings: MACQASSettings,
    ephemeral_token: SecretStr | None,
) -> tuple[GitHubClientProtocol, bool]:
    """Return `(github_client, should_close)` using ephemeral OAuth token when supplied."""
    injected_client: GitHubClientProtocol | None = getattr(request.app.state, "github_client", None)
    if ephemeral_token is not None and ephemeral_token.get_secret_value().strip():
        # If tests injected a mock github_client explicitly on app.state, prefer it; otherwise create ephemeral REST client.
        if injected_client is not None and not isinstance(injected_client, GitHubRestClient):
            return injected_client, False
        return (
            GitHubRestClient(
                token=ephemeral_token.get_secret_value().strip(),
                api_base_url=settings.github_api_base_url,
                timeout_seconds=settings.github_timeout_seconds,
            ),
            True,
        )

    if injected_client is not None:
        return injected_client, False

    orchestrator = getattr(request.app.state, "orchestrator", None)
    orch_github = getattr(orchestrator, "_github_client", None)
    if orch_github is not None:
        return orch_github, False

    return (
        GitHubRestClient(
            token=settings.github_token.get_secret_value(),
            api_base_url=settings.github_api_base_url,
            timeout_seconds=settings.github_timeout_seconds,
        ),
        True,
    )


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


@dashboard_router.post("/repos/initialize", response_model=RepositoryContextProfile)
async def api_v1_initialize_repo(
    body: RepositoryInitializeRequest,
    request: Request,
    settings: MACQASSettings = Depends(get_settings),
) -> RepositoryContextProfile:
    """Initialize a GitHub (repo, branch) into MACQAS via REST API only (CR_09: zero raw source persisted)."""
    repo_store = _get_repo_store(request)
    target_branch = (body.branch or body.default_branch or "main").strip()
    github_client, should_close = _resolve_github_client(
        request=request,
        settings=settings,
        ephemeral_token=body.github_access_token,
    )
    try:
        profile = await initialize_repository_profile(
            repo_full_name=body.repo_full_name,
            default_branch=target_branch,
            github_client=github_client,
            webhook_ready=bool(settings.github_webhook_secret.get_secret_value()),
            access_mode=body.access_mode,
            is_external=body.is_external,
        )
    except httpx.HTTPStatusError as exc:
        raise HTTPException(
            status_code=exc.response.status_code,
            detail=f"GitHub API error initializing repository '{body.repo_full_name}@{target_branch}': {exc.response.text[:200]}",
        ) from exc
    finally:
        if should_close:
            await github_client.close()

    return repo_store.upsert(profile)


@dashboard_router.get("/repos", response_model=list[RepositoryContextProfile])
async def api_v1_list_repos(
    request: Request,
    repo: str | None = Query(default=None, description="Optional owner/repo filter."),
) -> list[RepositoryContextProfile]:
    """List all sanitized Repository Context Profiles initialized in MACQAS."""
    return _get_repo_store(request).list_all(repo_full_name=repo)


@dashboard_router.get("/repos/{owner}/{repo}", response_model=RepositoryContextProfile)
async def api_v1_get_repo(
    owner: str,
    repo: str,
    request: Request,
    branch: str | None = Query(default=None, description="Optional branch name."),
) -> RepositoryContextProfile:
    """Retrieve a single sanitized Repository Context Profile (optionally scoped by branch)."""
    profile = _get_repo_store(request).get(f"{owner}/{repo}", branch=branch)
    if profile is None:
        suffix = f"@{branch}" if branch else ""
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Repository '{owner}/{repo}{suffix}' is not initialized in MACQAS.",
        )
    return profile


@dashboard_router.delete("/repos/{owner}/{repo}")
async def api_v1_delete_repo(
    owner: str,
    repo: str,
    request: Request,
    branch: str | None = Query(default=None, description="Optional branch name to untrack."),
) -> dict[str, Any]:
    """Remove/untrack an initialized repository (e.g., external public repo) from local SQLite state."""
    repo_full_name = f"{owner}/{repo}"
    deleted = _get_repo_store(request).delete(repo_full_name, branch=branch)
    if deleted == 0:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Repository '{repo_full_name}' is not tracked in MACQAS.",
        )
    return {
        "status": "removed",
        "repo_full_name": repo_full_name,
        "branch": branch,
        "deleted_count": deleted,
    }


@dashboard_router.get("/dashboard/hub")
async def api_v1_dashboard_hub(
    request: Request,
    repo: str | None = Query(default=None, description="Optional owner/repo filter."),
    settings: MACQASSettings = Depends(get_settings),
) -> dict[str, Any]:
    """Main Dashboard Hub payload (optionally scoped by ?repo=owner/repo)."""
    store = _get_audit_store(request)
    active = _get_active_concurrency(request)
    metrics = store.compute_metrics(
        active_concurrent_reviews=active,
        max_concurrent_reviews=settings.max_concurrent_reviews,
        token_budget_limit=settings.token_budget,
        repo_full_name=repo,
    )
    events = store.list_webhook_events(limit=25, repo_full_name=repo)
    audits = store.list_audits(limit=25, repo_full_name=repo)

    return {
        "repo_filter": repo,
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
                "pr_overview": a.pr_overview.model_dump(mode="json"),
                "agent_final_comments": [c.model_dump(mode="json") for c in a.agent_final_comments],
                "created_at": a.created_at.isoformat(),
            }
            for a in audits
        ],
    }


@dashboard_router.post(
    "/repos/{owner}/{repo}/prs/{pr_number}/review",
    status_code=status.HTTP_202_ACCEPTED,
)
async def api_v1_trigger_pr_review(
    owner: str,
    repo: str,
    pr_number: int,
    request: Request,
    body: OnDemandReviewRequest | None = None,
    settings: MACQASSettings = Depends(get_settings),
) -> dict[str, Any]:
    """Launch a full MACQAS multi-agent consensus review asynchronously and return review_id."""
    orchestrator = getattr(request.app.state, "orchestrator", None)
    if orchestrator is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Review orchestrator is not initialized.",
        )

    repo_full_name = f"{owner}/{repo}"
    review_id = uuid4().hex[:12]
    progress_store = _get_progress_store(request)
    if getattr(orchestrator, "_progress_store", None) is None:
        orchestrator._progress_store = progress_store

    progress_store.create(
        review_id=review_id,
        repo_full_name=repo_full_name,
        pr_number=pr_number,
        message=f"Queued multi-agent review for {repo_full_name}#{pr_number}.",
    )

    ephemeral_token = body.github_access_token if body is not None else None
    branch_hint = body.branch if body is not None else None
    stored_profile = _get_repo_store(request).get(repo_full_name, branch=branch_hint)
    if stored_profile is None and branch_hint:
        stored_profile = _get_repo_store(request).get(repo_full_name)

    if body is not None and body.publish_to_github is not None:
        effective_publish = bool(body.publish_to_github)
    elif stored_profile is not None and stored_profile.access_mode == "read_only_public":
        effective_publish = False
    else:
        effective_publish = True

    github_client, should_close = _resolve_github_client(
        request=request,
        settings=settings,
        ephemeral_token=ephemeral_token,
    )

    async def _run_background_review() -> None:
        try:
            pr_meta = await github_client.get_pr_details(repo_full_name, pr_number)
            head_sha = str((pr_meta.get("head") or {}).get("sha") or "0000000")
            base_sha = str((pr_meta.get("base") or {}).get("sha") or "0000000")
            base_ref = str((pr_meta.get("base") or {}).get("ref") or branch_hint or "")
            pr_title = str(pr_meta.get("title") or f"PR #{pr_number}")
            pr_url = str(
                pr_meta.get("html_url")
                or f"https://github.com/{repo_full_name}/pull/{pr_number}"
            )

            job = ReviewJob(
                delivery_id=f"manual-{owner}-{repo}-{pr_number}-{review_id}",
                repo_full_name=repo_full_name,
                pr_number=pr_number,
                action="synchronize",
                head_sha=head_sha,
                base_sha=base_sha,
                pr_title=pr_title,
                pr_url=pr_url,
            )
            await orchestrator.process_job(
                job,
                github_client_override=github_client if should_close else None,
                review_id=review_id,
                base_branch=base_ref or None,
                publish_to_github=effective_publish,
            )
        except httpx.HTTPStatusError as exc:
            req_url = str(exc.request.url) if exc.request is not None else ""
            source = (
                "GitHub API"
                if "github.com" in req_url
                else f"LLM / Upstream API (model={settings.llm_model!r})"
            )
            detail = f"{source} error ({exc.response.status_code} at {req_url}): {exc.response.text[:200]}"
            logger.warning("Background review %s failed: %s", review_id, detail)
            progress_store.set_stage(
                review_id,
                ReviewStage.FAILED,
                detail,
                active_agents=[],
                error=detail,
            )
        except httpx.TimeoutException as exc:
            req_url = str(exc.request.url) if exc.request is not None else ""
            detail = (
                f"Upstream request timed out after {settings.llm_timeout_seconds}s at {req_url} "
                f"(model={settings.llm_model!r})."
            )
            logger.warning("Background review %s timed out: %s", review_id, detail)
            progress_store.set_stage(
                review_id,
                ReviewStage.FAILED,
                detail,
                active_agents=[],
                error=detail,
            )
        except Exception as exc:
            detail = f"{type(exc).__name__}: {exc}"
            logger.exception("Background review %s crashed", review_id)
            snap = progress_store.get(review_id)
            if snap is None or snap.stage != ReviewStage.FAILED:
                progress_store.set_stage(
                    review_id,
                    ReviewStage.FAILED,
                    detail,
                    active_agents=[],
                    error=detail,
                )
        finally:
            if should_close:
                await github_client.close()

    bg_tasks: set[asyncio.Task[Any]] = getattr(request.app.state, "background_review_tasks", None)
    if bg_tasks is None:
        bg_tasks = set()
        request.app.state.background_review_tasks = bg_tasks

    task = asyncio.create_task(_run_background_review())
    bg_tasks.add(task)
    task.add_done_callback(bg_tasks.discard)

    return {
        "review_id": review_id,
        "status": "queued",
        "repo_full_name": repo_full_name,
        "pr_number": pr_number,
        "publish_to_github": effective_publish,
    }


@dashboard_router.get("/reviews/{review_id}/progress", response_model=ReviewProgressSnapshot)
async def api_v1_review_progress(
    review_id: str,
    request: Request,
) -> ReviewProgressSnapshot:
    """Return live stage, percentage, active agents, elapsed seconds, and debate events."""
    snapshot = _get_progress_store(request).get(review_id)
    if snapshot is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Review progress '{review_id}' not found.",
        )
    return snapshot


@dashboard_router.get("/repos/{owner}/{repo}/prs/{pr_number}/progress")
async def api_v1_pr_progress(
    owner: str,
    repo: str,
    pr_number: int,
    request: Request,
) -> dict[str, Any]:
    """Return the latest active or recently completed review progress for a PR."""
    repo_full_name = f"{owner}/{repo}"
    snapshot = _get_progress_store(request).get_latest_for_pr(repo_full_name, pr_number)
    if snapshot is None:
        return {
            "review_id": None,
            "repo_full_name": repo_full_name,
            "pr_number": pr_number,
            "stage": "idle",
            "step_index": 0,
            "percentage": 0,
            "active_agents": [],
            "elapsed_seconds": 0.0,
            "events": [],
            "audit_id": None,
            "error": None,
        }
    return snapshot.model_dump(mode="json")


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


@dashboard_router.post("/reviews/{review_id}/findings/{finding_id}/post")
async def api_v1_approve_and_post_finding(
    review_id: str,
    finding_id: str,
    request: Request,
    body: FindingPostRequest | None = None,
    settings: MACQASSettings = Depends(get_settings),
) -> dict[str, Any]:
    """Approve a human-review finding (0.5–0.8) and post it to GitHub (inline with fallback)."""
    store = _get_audit_store(request)
    audit = store.get_audit(review_id)
    if audit is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Review audit '{review_id}' not found.",
        )

    target: AuditClusterDecision | None = next(
        (d for d in audit.decisions if d.finding_id == finding_id or d.cluster_id == finding_id),
        None,
    )
    if target is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Finding '{finding_id}' not found in review '{review_id}'.",
        )

    audit_url = f"{settings.dashboard_base_url}/reviews/{audit.audit_id}/audit"
    conf_pct = f"{target.consensus_confidence * 100:.0f}%"
    comment_lines = [
        f"**[{target.severity.value.upper()}][HUMAN-APPROVED MACQAS FINDING]** {target.claim}",
        "",
        f"- **Location:** `{target.file_path}:L{target.line_start}-L{target.line_end}`",
        f"- **Consensus Confidence:** `{conf_pct}` | **Verdict:** `{target.final_verdict.upper()}`",
        f"- **Rationale:** {target.rationale}",
    ]
    if target.remediation:
        comment_lines.append(f"- **Remediation:** {target.remediation}")
    if body and body.note.strip():
        comment_lines.append(f"- **Reviewer Note:** {body.note.strip()}")
    comment_lines.append(f"- **Audit Trail:** [Inspect Consensus Audit]({audit_url})")
    comment_body = "\n".join(comment_lines)

    ephemeral_token = body.github_access_token if body is not None else None
    github_client, should_close = _resolve_github_client(
        request=request,
        settings=settings,
        ephemeral_token=ephemeral_token,
    )
    used_fallback = False
    try:
        inline_comment: dict[str, Any] = {
            "path": target.file_path.lstrip("./"),
            "side": "RIGHT",
            "line": target.line_end,
            "body": comment_body,
        }
        if target.line_start < target.line_end:
            inline_comment["start_line"] = target.line_start
            inline_comment["start_side"] = "RIGHT"

        try:
            gh_response = await github_client.post_pr_review(
                repo_full_name=audit.repo_full_name,
                pr_number=audit.pr_number,
                commit_id=audit.head_sha,
                body=f"Human-approved MACQAS finding for `{target.file_path}:L{target.line_start}-L{target.line_end}`.",
                comments=[inline_comment],
                event="COMMENT",
            )
        except Exception:
            used_fallback = True
            gh_response = await github_client.post_pr_comment(
                repo_full_name=audit.repo_full_name,
                pr_number=audit.pr_number,
                body=comment_body,
            )
    except httpx.HTTPStatusError as exc:
        raise HTTPException(
            status_code=exc.response.status_code,
            detail=f"GitHub API error posting finding: {exc.response.text[:200]}",
        ) from exc
    finally:
        if should_close:
            await github_client.close()

    updated = store.update_finding_action(
        audit_id=review_id,
        finding_id=finding_id,
        action_status="approved_posted",
        note=body.note if body else "Approved and posted via Dashboard.",
    )
    return {
        "status": "approved_posted",
        "used_fallback": used_fallback,
        "finding": updated.model_dump(mode="json") if updated else target.model_dump(mode="json"),
        "github_response": gh_response,
    }


@dashboard_router.post("/reviews/{review_id}/findings/{finding_id}/dismiss")
async def api_v1_dismiss_finding(
    review_id: str,
    finding_id: str,
    request: Request,
    body: FindingDismissRequest | None = None,
) -> dict[str, Any]:
    """Dismiss a human-review finding in the consensus audit trail without posting to GitHub."""
    store = _get_audit_store(request)
    reason = body.reason if body is not None else "Dismissed by human reviewer."
    updated = store.update_finding_action(
        audit_id=review_id,
        finding_id=finding_id,
        action_status="dismissed",
        note=reason,
    )
    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Finding '{finding_id}' not found in review '{review_id}'.",
        )
    return {
        "status": "dismissed",
        "finding": updated.model_dump(mode="json"),
    }


@dashboard_router.get("/observability", response_model=ObservabilityMetrics)
async def api_v1_observability(
    request: Request,
    repo: str | None = Query(default=None, description="Optional owner/repo filter."),
    settings: MACQASSettings = Depends(get_settings),
) -> ObservabilityMetrics:
    """Return latency SLAs (<=2m median / <=5m p95), token usage vs 100k, and Agent Agreement Matrix + Cohen's kappa."""
    store = _get_audit_store(request)
    return store.compute_metrics(
        active_concurrent_reviews=_get_active_concurrency(request),
        max_concurrent_reviews=settings.max_concurrent_reviews,
        token_budget_limit=settings.token_budget,
        repo_full_name=repo,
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
