"""FastAPI GitHub webhook endpoint with HMAC-SHA256 verification and filtering."""

from __future__ import annotations

from collections import deque
import hashlib
import hmac
import json
from typing import Literal, cast

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from pydantic import ValidationError

from src.config.settings import MACQASSettings, get_settings
from src.consensus.audit import AuditStore, WebhookActivityEvent
from src.ingestion.models import (
    SUPPORTED_PR_ACTIONS,
    GitHubPullRequestWebhookPayload,
    ReviewJob,
    WebhookResponse,
)
from src.ingestion.queue import ReviewQueue

router = APIRouter(prefix="/webhooks", tags=["webhooks"])


def verify_github_signature(
    payload: bytes,
    signature_header: str | None,
    secret: str,
) -> bool:
    """Verify GitHub `X-Hub-Signature-256` HMAC-SHA256 header in constant time."""
    if not secret or not signature_header:
        return False
    prefix = "sha256="
    if not signature_header.startswith(prefix):
        return False
    provided_digest = signature_header[len(prefix) :].strip()
    if not provided_digest:
        return False
    expected_digest = hmac.new(
        key=secret.encode("utf-8"),
        msg=payload,
        digestmod=hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected_digest, provided_digest)


def get_review_queue(request: Request) -> ReviewQueue:
    """Resolve the active ReviewQueue from FastAPI application state."""
    queue: ReviewQueue | None = getattr(request.app.state, "review_queue", None)
    if queue is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Review queue is not initialized.",
        )
    return queue


def _record_webhook_activity(
    request: Request,
    *,
    delivery_id: str | None,
    event_type: str,
    action: str,
    status_label: Literal["enqueued", "ignored", "rejected"],
    reason: str,
    repo_full_name: str = "",
    pr_number: int | None = None,
) -> None:
    """Publish a sanitized webhook event into the Dashboard live activity feed if initialized."""
    store: AuditStore | None = getattr(request.app.state, "audit_store", None)
    if store is not None:
        store.record_webhook_event(
            WebhookActivityEvent(
                delivery_id=delivery_id or "",
                event_type=event_type or "unknown",
                action=action,
                repo_full_name=repo_full_name,
                pr_number=pr_number,
                status=status_label,
                reason=reason,
            )
        )


def _check_and_record_delivery_id(request: Request, delivery_id: str | None) -> bool:
    """Return True if `delivery_id` was already processed (Ch. 3.2 webhook idempotency)."""
    if not delivery_id:
        return False
    seen_queue: deque[str] | None = getattr(request.app.state, "seen_delivery_ids_queue", None)
    seen_set: set[str] | None = getattr(request.app.state, "seen_delivery_ids_set", None)
    if seen_queue is None or seen_set is None:
        seen_queue = deque(maxlen=2000)
        seen_set = set()
        request.app.state.seen_delivery_ids_queue = seen_queue
        request.app.state.seen_delivery_ids_set = seen_set

    if delivery_id in seen_set:
        return True

    if len(seen_queue) == seen_queue.maxlen and seen_queue:
        evicted = seen_queue.popleft()
        seen_set.discard(evicted)
    seen_queue.append(delivery_id)
    seen_set.add(delivery_id)
    return False


@router.post("/github", response_model=WebhookResponse)
async def github_webhook(
    request: Request,
    response: Response,
    x_github_event: str | None = Header(default=None, alias="X-GitHub-Event"),
    x_hub_signature_256: str | None = Header(default=None, alias="X-Hub-Signature-256"),
    x_github_delivery: str | None = Header(default=None, alias="X-GitHub-Delivery"),
    settings: MACQASSettings = Depends(get_settings),
    queue: ReviewQueue = Depends(get_review_queue),
) -> WebhookResponse:
    """Receive, verify, filter, and enqueue GitHub Pull Request webhook events."""
    raw_body = await request.body()
    secret = settings.github_webhook_secret.get_secret_value()
    if not secret:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="GitHub webhook secret is not configured.",
        )

    if not verify_github_signature(raw_body, x_hub_signature_256, secret):
        _record_webhook_activity(
            request,
            delivery_id=x_github_delivery,
            event_type=x_github_event or "unknown",
            action="",
            status_label="rejected",
            reason="Invalid or missing HMAC-SHA256 signature.",
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing GitHub webhook signature.",
        )

    if _check_and_record_delivery_id(request, x_github_delivery):
        reason = f"Duplicate GitHub webhook delivery ignored: {x_github_delivery}"
        _record_webhook_activity(
            request,
            delivery_id=x_github_delivery,
            event_type=x_github_event or "pull_request",
            action="",
            status_label="ignored",
            reason=reason,
        )
        response.status_code = status.HTTP_200_OK
        return WebhookResponse(
            status="ignored",
            reason=reason,
            delivery_id=x_github_delivery,
        )

    if x_github_event != "pull_request":
        reason = f"Unsupported GitHub event: {x_github_event or 'missing'}"
        _record_webhook_activity(
            request,
            delivery_id=x_github_delivery,
            event_type=x_github_event or "missing",
            action="",
            status_label="ignored",
            reason=reason,
        )
        response.status_code = status.HTTP_200_OK
        return WebhookResponse(
            status="ignored",
            reason=reason,
            delivery_id=x_github_delivery,
        )

    try:
        raw_json = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Malformed JSON webhook payload.",
        ) from exc

    action = raw_json.get("action")
    if action not in SUPPORTED_PR_ACTIONS:
        reason = f"Ignored pull_request action: {action}"
        _record_webhook_activity(
            request,
            delivery_id=x_github_delivery,
            event_type="pull_request",
            action=str(action or ""),
            status_label="ignored",
            reason=reason,
        )
        response.status_code = status.HTTP_200_OK
        return WebhookResponse(
            status="ignored",
            reason=reason,
            delivery_id=x_github_delivery,
        )

    try:
        payload = GitHubPullRequestWebhookPayload.model_validate(raw_json)
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Invalid pull_request webhook payload structure.",
        ) from exc

    valid_action = cast(Literal["opened", "synchronize", "reopened"], payload.action)
    job = ReviewJob(
        delivery_id=x_github_delivery or "",
        repo_full_name=payload.repository.full_name,
        pr_number=payload.pull_request.number,
        action=valid_action,
        head_sha=payload.pull_request.head.sha,
        base_sha=payload.pull_request.base.sha,
        pr_title=payload.pull_request.title,
        pr_url=payload.pull_request.html_url,
    )
    await queue.enqueue(job)
    _record_webhook_activity(
        request,
        delivery_id=x_github_delivery,
        event_type="pull_request",
        action=valid_action,
        status_label="enqueued",
        reason="Pull request queued for MACQAS review.",
        repo_full_name=job.repo_full_name,
        pr_number=job.pr_number,
    )

    response.status_code = status.HTTP_202_ACCEPTED
    return WebhookResponse(
        status="enqueued",
        reason="Pull request queued for MACQAS security review.",
        job_id=job.job_id,
        delivery_id=x_github_delivery,
    )
