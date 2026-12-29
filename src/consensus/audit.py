"""Non-PII, diff-scrubbed consensus audit trail and in-memory observability store (CR_09)."""

from __future__ import annotations

import re
import statistics
from collections import deque
from datetime import datetime, timezone
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, Field

from src.agents.schemas import AgentRole, CrossExamStance, DebateTranscript, Severity
from src.consensus.engine import ConsensusOutcome, RoutingAction

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
SECRET_TOKEN_RE = re.compile(
    r"\b(?:ghp_[A-Za-z0-9]{10,}|github_pat_[A-Za-z0-9_]{10,}|sk-[A-Za-z0-9_-]{10,}|Bearer\s+[A-Za-z0-9._-]{10,})\b"
)
DIFF_LINE_RE = re.compile(r"(?m)^(?:L\d+:\s*[+-].*|@@\s+-\d+.*?@@.*)$")
CODE_FENCE_BLOCK_RE = re.compile(r"```.*?```", re.DOTALL)


def scrub_diff_and_pii(text: str, max_length: int = 280) -> str:
    """Remove raw diff lines, code blocks, email PII, and secret tokens from audit prose (CR_09)."""
    if not text:
        return ""
    cleaned = CODE_FENCE_BLOCK_RE.sub("[code-scrubbed]", text)
    cleaned = DIFF_LINE_RE.sub("[diff-line-scrubbed]", cleaned)
    cleaned = EMAIL_RE.sub("[email-redacted]", cleaned)
    cleaned = SECRET_TOKEN_RE.sub("[secret-redacted]", cleaned)
    cleaned = " ".join(cleaned.split())
    if len(cleaned) > max_length:
        cleaned = cleaned[: max_length - 3].rstrip() + "..."
    return cleaned


class AuditVoteSummary(BaseModel):
    """Scrubbed vote entry persisted in the audit trail."""

    voter_role: AgentRole
    stance: CrossExamStance
    confidence: float
    specialization_weight: float
    effective_weight: float
    rationale: str


class AuditArbitrationSummary(BaseModel):
    """Scrubbed Meta-Agent arbitration verdict recorded when tie-breaking runs."""

    verdict: Literal["accept", "reject"]
    final_confidence: float
    rationale: str
    tokens_estimated: int = 0


class AuditRebuttalSummary(BaseModel):
    """Scrubbed cross-examination rebuttal or corroboration entry."""

    claim_id: str
    reviewer_role: AgentRole
    stance: CrossExamStance
    adjusted_confidence: float
    rationale: str


class AuditDebateRound(BaseModel):
    """Scrubbed summary of a single debate round for the PR Audit Trail UI."""

    round_number: int
    new_claims_count: int
    rebuttals_count: int
    corroborations_count: int
    max_confidence_shift: float
    tokens_estimated: int
    converged: bool
    convergence_reason: str
    responses: list[AuditRebuttalSummary] = Field(default_factory=list)


class AuditClusterDecision(BaseModel):
    """Scrubbed per-cluster verdict, votes, optional arbitration, and final routing tier."""

    cluster_id: str
    file_path: str
    line_start: int
    line_end: int
    severity: Severity
    claim: str
    supporting_roles: list[AgentRole] = Field(default_factory=list)
    votes: list[AuditVoteSummary] = Field(default_factory=list)
    weighted_score: float
    arbitration: AuditArbitrationSummary | None = None
    final_verdict: Literal["accept", "reject"]
    consensus_confidence: float
    routing: RoutingAction
    rationale: str


class ConsensusAuditRecord(BaseModel):
    """Non-PII, diff-scrubbed audit record emitted for every reviewed PR."""

    audit_id: str = Field(default_factory=lambda: uuid4().hex[:12])
    job_id: str
    repo_full_name: str
    pr_number: int
    head_sha: str
    pr_title: str = ""
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    latency_seconds: float = Field(default=0.0, ge=0.0)
    total_tokens_used: int = Field(default=0, ge=0)
    token_budget_limit: int = Field(default=100_000, ge=1)
    debate_rounds_executed: int = Field(default=0, ge=0)
    converged: bool = True
    convergence_reason: str = ""
    debate_transcript: list[AuditDebateRound] = Field(default_factory=list)
    decisions: list[AuditClusterDecision] = Field(default_factory=list)
    auto_posted_count: int = Field(default=0, ge=0)
    human_review_count: int = Field(default=0, ge=0)
    discarded_count: int = Field(default=0, ge=0)
    meta_arbitrations_triggered: int = Field(default=0, ge=0)
    inline_comments_posted: int = Field(default=0, ge=0)
    used_inline_fallback: bool = False
    final_routing_outcome: Literal[
        "auto_posted", "human_review_flagged", "clean_or_discarded"
    ] = "clean_or_discarded"


class WebhookActivityEvent(BaseModel):
    """Sanitized webhook ingestion event displayed in the Dashboard live activity feed."""

    event_id: str = Field(default_factory=lambda: uuid4().hex[:10])
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    delivery_id: str = ""
    event_type: str = "pull_request"
    action: str = ""
    repo_full_name: str = ""
    pr_number: int | None = None
    status: Literal["enqueued", "ignored", "rejected"] = "enqueued"
    reason: str = ""


class ObservabilityMetrics(BaseModel):
    """Aggregated system observability metrics for Dashboard Hub & Observability View."""

    total_reviews: int = 0
    median_latency_seconds: float = 0.0
    latency_sla_seconds: float = 120.0
    latency_within_sla: bool = True
    avg_tokens_used: float = 0.0
    max_tokens_used: int = 0
    token_budget_limit: int = 100_000
    token_utilization_pct: float = 0.0
    active_concurrent_reviews: int = 0
    max_concurrent_reviews: int = 50
    total_auto_posted: int = 0
    total_human_review: int = 0
    total_discarded: int = 0
    total_meta_arbitrations: int = 0


def build_consensus_audit_record(
    job_id: str,
    repo_full_name: str,
    pr_number: int,
    head_sha: str,
    pr_title: str,
    latency_seconds: float,
    token_budget_limit: int,
    transcript: DebateTranscript,
    outcome: ConsensusOutcome,
    inline_comments_posted: int = 0,
    used_inline_fallback: bool = False,
) -> ConsensusAuditRecord:
    """Create a diff-scrubbed, non-PII `ConsensusAuditRecord` from debate & consensus results."""
    audit_rounds: list[AuditDebateRound] = []
    for rd in transcript.rounds:
        rebuttals = [r for r in rd.responses if r.stance == CrossExamStance.REBUT]
        corroborations = [r for r in rd.responses if r.stance == CrossExamStance.CORROBORATE]
        audit_rounds.append(
            AuditDebateRound(
                round_number=rd.round_number,
                new_claims_count=len(rd.new_claims),
                rebuttals_count=len(rebuttals),
                corroborations_count=len(corroborations),
                max_confidence_shift=rd.max_confidence_shift,
                tokens_estimated=rd.tokens_estimated,
                converged=rd.converged,
                convergence_reason=scrub_diff_and_pii(rd.convergence_reason),
                responses=[
                    AuditRebuttalSummary(
                        claim_id=r.claim_id,
                        reviewer_role=r.reviewer_role,
                        stance=r.stance,
                        adjusted_confidence=r.adjusted_confidence,
                        rationale=scrub_diff_and_pii(r.rationale),
                    )
                    for r in rd.responses
                ],
            )
        )

    audit_decisions: list[AuditClusterDecision] = []
    for dec in outcome.decisions:
        arb_summary = (
            AuditArbitrationSummary(
                verdict=dec.arbitration.verdict,
                final_confidence=dec.arbitration.final_confidence,
                rationale=scrub_diff_and_pii(dec.arbitration.rationale),
                tokens_estimated=dec.arbitration.tokens_estimated,
            )
            if dec.arbitration is not None
            else None
        )
        audit_decisions.append(
            AuditClusterDecision(
                cluster_id=dec.cluster_id,
                file_path=dec.finding.file_path,
                line_start=dec.finding.line_start,
                line_end=dec.finding.line_end,
                severity=dec.finding.severity,
                claim=scrub_diff_and_pii(dec.finding.claim),
                supporting_roles=list(dec.supporting_roles),
                votes=[
                    AuditVoteSummary(
                        voter_role=v.voter_role,
                        stance=v.stance,
                        confidence=v.confidence,
                        specialization_weight=v.specialization_weight,
                        effective_weight=v.effective_weight,
                        rationale=scrub_diff_and_pii(v.rationale),
                    )
                    for v in dec.voting.votes
                ],
                weighted_score=dec.voting.weighted_score,
                arbitration=arb_summary,
                final_verdict=dec.final_verdict,
                consensus_confidence=dec.consensus_confidence,
                routing=dec.routing,
                rationale=scrub_diff_and_pii(dec.rationale),
            )
        )

    if outcome.auto_post_findings:
        final_routing: Literal["auto_posted", "human_review_flagged", "clean_or_discarded"] = (
            "auto_posted"
        )
    elif outcome.human_review_findings:
        final_routing = "human_review_flagged"
    else:
        final_routing = "clean_or_discarded"

    total_tokens = transcript.total_tokens_estimated + outcome.total_arbitration_tokens
    return ConsensusAuditRecord(
        job_id=job_id,
        repo_full_name=repo_full_name,
        pr_number=pr_number,
        head_sha=head_sha,
        pr_title=scrub_diff_and_pii(pr_title, max_length=140),
        latency_seconds=round(max(0.0, latency_seconds), 3),
        total_tokens_used=total_tokens,
        token_budget_limit=token_budget_limit,
        debate_rounds_executed=transcript.rounds_executed,
        converged=transcript.converged,
        convergence_reason=scrub_diff_and_pii(transcript.convergence_reason),
        debate_transcript=audit_rounds,
        decisions=audit_decisions,
        auto_posted_count=len(outcome.auto_post_findings),
        human_review_count=len(outcome.human_review_findings),
        discarded_count=len(outcome.discarded_findings),
        meta_arbitrations_triggered=outcome.meta_arbitrations_triggered,
        inline_comments_posted=inline_comments_posted,
        used_inline_fallback=used_inline_fallback,
        final_routing_outcome=final_routing,
    )


class AuditStore:
    """Bounded in-memory store for scrubbed PR audit records and live webhook events."""

    def __init__(self, max_records: int = 200, max_events: int = 200) -> None:
        self._records: deque[ConsensusAuditRecord] = deque(maxlen=max_records)
        self._by_id: dict[str, ConsensusAuditRecord] = {}
        self._events: deque[WebhookActivityEvent] = deque(maxlen=max_events)

    def record_audit(self, audit: ConsensusAuditRecord) -> None:
        if len(self._records) == self._records.maxlen and self._records:
            oldest = self._records[0]
            self._by_id.pop(oldest.audit_id, None)
        self._records.append(audit)
        self._by_id[audit.audit_id] = audit

    def get_audit(self, audit_id: str) -> ConsensusAuditRecord | None:
        return self._by_id.get(audit_id)

    def list_audits(self, limit: int = 50) -> list[ConsensusAuditRecord]:
        return list(reversed(self._records))[:limit]

    def record_webhook_event(self, event: WebhookActivityEvent) -> None:
        self._events.append(event)

    def list_webhook_events(self, limit: int = 50) -> list[WebhookActivityEvent]:
        return list(reversed(self._events))[:limit]

    def compute_metrics(
        self,
        active_concurrent_reviews: int = 0,
        max_concurrent_reviews: int = 50,
        token_budget_limit: int = 100_000,
    ) -> ObservabilityMetrics:
        records = list(self._records)
        if not records:
            return ObservabilityMetrics(
                active_concurrent_reviews=active_concurrent_reviews,
                max_concurrent_reviews=max_concurrent_reviews,
                token_budget_limit=token_budget_limit,
            )

        latencies = [r.latency_seconds for r in records]
        tokens = [r.total_tokens_used for r in records]
        median_lat = round(float(statistics.median(latencies)), 3)
        avg_tok = round(sum(tokens) / len(tokens), 1)
        max_tok = max(tokens)
        utilization = round((avg_tok / token_budget_limit) * 100.0, 2) if token_budget_limit else 0.0

        return ObservabilityMetrics(
            total_reviews=len(records),
            median_latency_seconds=median_lat,
            latency_sla_seconds=120.0,
            latency_within_sla=median_lat <= 120.0,
            avg_tokens_used=avg_tok,
            max_tokens_used=max_tok,
            token_budget_limit=token_budget_limit,
            token_utilization_pct=utilization,
            active_concurrent_reviews=active_concurrent_reviews,
            max_concurrent_reviews=max_concurrent_reviews,
            total_auto_posted=sum(r.auto_posted_count for r in records),
            total_human_review=sum(r.human_review_count for r in records),
            total_discarded=sum(r.discarded_count for r in records),
            total_meta_arbitrations=sum(r.meta_arbitrations_triggered for r in records),
        )
