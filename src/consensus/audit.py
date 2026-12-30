"""Non-PII, diff-scrubbed consensus audit trail and in-memory observability store (CR_09)."""

from __future__ import annotations

import re
import statistics
from collections import deque
from datetime import datetime, timezone
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, Field, field_validator, model_validator

from src.agents.schemas import (
    AgentReviewResult,
    AgentRole,
    CrossExamStance,
    DebateTranscript,
    Severity,
    extract_human_points,
    extract_human_text,
)
from src.consensus.engine import ConsensusOutcome, RoutingAction
from src.storage.sqlite_store import SQLiteStateStore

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


def sanitize_human_prose(
    value: object,
    default: str = "",
    max_length: int = 340,
) -> str:
    """Extract clean human prose (stripping JSON/fences) and apply CR_09 PII/diff scrubbing."""
    extracted = extract_human_text(value, default="", strip_braces=True)
    scrubbed = scrub_diff_and_pii(extracted, max_length=max_length)
    scrubbed = scrubbed.replace("{", "").replace("}", "").replace("```", "").strip()
    return scrubbed if scrubbed else default


def sanitize_human_points(value: object, max_points: int = 4) -> list[str]:
    """Extract clean bullet points (stripping JSON/fences) and apply CR_09 scrubbing."""
    raw_points = extract_human_points(value, max_points=max_points)
    cleaned: list[str] = []
    seen: set[str] = set()
    for pt in raw_points:
        s = scrub_diff_and_pii(pt, max_length=220).replace("{", "").replace("}", "").replace("```", "").strip()
        if not s:
            continue
        key = s.lower()
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(s)
        if len(cleaned) >= max_points:
            break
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

    finding_id: str = Field(default="")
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
    remediation: str = Field(default="")
    human_action_status: Literal[
        "pending", "approved_posted", "dismissed", "ready_dashboard_only"
    ] = "pending"
    human_action_note: str = Field(default="")


class AuditRound1Claim(BaseModel):
    """Independent Round 1 claim emitted by Security, Performance, or Clean Code agent."""

    claim_id: str
    agent_role: AgentRole
    title: str
    rationale: str
    severity: Severity
    confidence: float
    file_path: str
    line_start: int
    line_end: int
    cwe_id: str | None = None
    owasp_category: str | None = None
    rule_id: str | None = None


class AuditCrossExamMessage(BaseModel):
    """Round 2+ cross-examination discussion turn between two agents."""

    round_number: int
    speaker_agent: AgentRole
    target_agent: AgentRole | None = None
    target_claim_id: str
    stance: CrossExamStance
    argument: str
    confidence_delta: float = 0.0
    adjusted_confidence: float = 0.0

    @field_validator("argument", mode="before")
    @classmethod
    def _clean_argument(cls, value: object) -> str:
        return sanitize_human_prose(value, default="Peer cross-examination completed.", max_length=320)


class AuditMetaArbitrationCase(BaseModel):
    """Conditional Meta-Agent tie-breaker verdict for split/borderline claim clusters."""

    cluster_id: str
    file_path: str
    line_start: int
    line_end: int
    claim: str
    verdict: Literal["accept", "reject"]
    final_confidence: float
    rationale: str
    tokens_estimated: int = 0

    @field_validator("claim", "rationale", mode="before")
    @classmethod
    def _clean_prose(cls, value: object) -> str:
        return sanitize_human_prose(value, max_length=320)


class AuditPROverview(BaseModel):
    """Sanitized executive overview of PR changes and overall quality posture (CR_09)."""

    summary: str
    overall_verdict: Literal["ready_to_merge", "needs_minor_fixes", "changes_requested"]
    key_highlights: list[str] = Field(default_factory=list)
    risk_level: Literal["low", "medium", "high"]

    @field_validator("summary", mode="before")
    @classmethod
    def _clean_summary(cls, value: object) -> str:
        return sanitize_human_prose(
            value,
            default="Pull request quality review completed.",
            max_length=360,
        )

    @field_validator("key_highlights", mode="before")
    @classmethod
    def _clean_highlights(cls, value: object) -> list[str]:
        return sanitize_human_points(value, max_points=5)


class AuditAgentFinalComment(BaseModel):
    """Closing statement and concise bullet points from a participating agent (always plain text)."""

    agent: Literal["security", "performance", "clean_code", "meta_agent"]
    stance: Literal["approve", "comment", "request_changes"]
    final_comment: str
    key_points: list[str] = Field(default_factory=list)
    issues_raised: int = Field(default=0, ge=0)
    confidence: float = Field(default=0.95, ge=0.0, le=1.0)

    @model_validator(mode="before")
    @classmethod
    def _extract_embedded_json_points(cls, data: object) -> object:
        if not isinstance(data, dict):
            return data
        updated = dict(data)
        raw_comment = updated.get("final_comment")
        raw_points = updated.get("key_points")

        # If final_comment itself is a JSON string/fenced block/dict with embedded points, extract both!
        embedded_points: list[str] = []
        if isinstance(raw_comment, dict) or (
            isinstance(raw_comment, str)
            and (
                raw_comment.lstrip().startswith(("{", "["))
                or "```" in raw_comment
                or '"final_comment"' in raw_comment
                or '"key_points"' in raw_comment
                or '"points"' in raw_comment
            )
        ):
            embedded_points = sanitize_human_points(raw_comment, max_points=4)

        clean_comment = sanitize_human_prose(
            raw_comment,
            default="Review completed with no additional remarks.",
            max_length=340,
        )
        updated["final_comment"] = clean_comment

        merged_points = sanitize_human_points(raw_points, max_points=4)
        for pt in embedded_points:
            if len(merged_points) >= 4:
                break
            if pt.lower() != clean_comment.lower() and pt.lower() not in {p.lower() for p in merged_points}:
                merged_points.append(pt)
        updated["key_points"] = merged_points
        return updated


class StructuredDebatePayload(BaseModel):
    """Full human-readable multi-agent discussion payload (Round 1 -> Cross-Exam -> Consensus -> Meta)."""

    round_1: list[AuditRound1Claim] = Field(default_factory=list)
    cross_examination: list[AuditCrossExamMessage] = Field(default_factory=list)
    consensus: list[AuditClusterDecision] = Field(default_factory=list)
    meta_arbitration: list[AuditMetaArbitrationCase] = Field(default_factory=list)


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
    pr_overview: AuditPROverview = Field(
        default_factory=lambda: AuditPROverview(
            summary="Pull request quality review completed.",
            overall_verdict="ready_to_merge",
            key_highlights=[],
            risk_level="low",
        )
    )
    agent_final_comments: list[AuditAgentFinalComment] = Field(default_factory=list)
    debate_transcript: list[AuditDebateRound] = Field(default_factory=list)
    decisions: list[AuditClusterDecision] = Field(default_factory=list)
    round_1: list[AuditRound1Claim] = Field(default_factory=list)
    cross_examination: list[AuditCrossExamMessage] = Field(default_factory=list)
    consensus: list[AuditClusterDecision] = Field(default_factory=list)
    meta_arbitration: list[AuditMetaArbitrationCase] = Field(default_factory=list)
    auto_posted_count: int = Field(default=0, ge=0)
    human_review_count: int = Field(default=0, ge=0)
    discarded_count: int = Field(default=0, ge=0)
    meta_arbitrations_triggered: int = Field(default=0, ge=0)
    inline_comments_posted: int = Field(default=0, ge=0)
    used_inline_fallback: bool = False
    publish_to_github: bool = True
    final_routing_outcome: Literal[
        "auto_posted", "human_review_flagged", "clean_or_discarded", "ready_dashboard_only"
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
    """Aggregated system observability metrics aligned with Chapter 1 & Chapter 3 SLAs."""

    total_reviews: int = 0
    prs_analyzed_today: int = 0
    median_latency_seconds: float = 0.0
    latency_sla_seconds: float = 120.0
    latency_within_sla: bool = True
    p95_latency_seconds: float = 0.0
    p95_latency_sla_seconds: float = 300.0
    p95_latency_within_sla: bool = True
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
    agent_agreement_matrix: dict[str, dict[str, float]] = Field(default_factory=dict)
    cohens_kappa: float = 0.0
    cohens_kappa_target: float = 0.6


_DEFAULT_CLEAN_COMMENTS: dict[AgentRole, str] = {
    AgentRole.SECURITY: "No OWASP Top 10 or CWE security vulnerabilities were detected in the reviewed diff.",
    AgentRole.PERFORMANCE: "No algorithmic bottlenecks, blocking I/O, or memory/concurrency hazards were detected in the reviewed diff.",
    AgentRole.CLEAN_CODE: "Code modularity, readability, naming, and PEP 8 structure look clean across the reviewed diff.",
}

_GENERIC_SUMMARIES: set[str] = {
    "security review completed.",
    "performance review completed.",
    "clean code review completed.",
    "review completed.",
}


def _build_pr_overview(
    pr_title: str,
    outcome: ConsensusOutcome,
    audit_decisions: list[AuditClusterDecision],
    transcript: DebateTranscript,
    total_tokens: int,
    token_budget_limit: int,
    included_files: list[str] | None = None,
) -> AuditPROverview:
    """Synthesize a deterministic, CR_09-scrubbed executive overview for the reviewed PR."""
    accepted = [
        d for d in audit_decisions if d.routing in (RoutingAction.AUTO_POST_INLINE, RoutingAction.HUMAN_REVIEW)
    ]
    auto_posted = [d for d in accepted if d.routing == RoutingAction.AUTO_POST_INLINE]
    human_review = [d for d in accepted if d.routing == RoutingAction.HUMAN_REVIEW]
    high_or_critical = [d for d in accepted if d.severity in (Severity.CRITICAL, Severity.HIGH)]

    if any(d.severity == Severity.CRITICAL for d in accepted) or any(
        d.severity in (Severity.CRITICAL, Severity.HIGH) for d in auto_posted
    ):
        overall_verdict: Literal["ready_to_merge", "needs_minor_fixes", "changes_requested"] = (
            "changes_requested"
        )
        risk_level: Literal["low", "medium", "high"] = "high"
    elif auto_posted or high_or_critical:
        overall_verdict = "needs_minor_fixes"
        risk_level = "medium"
    elif human_review:
        overall_verdict = "needs_minor_fixes"
        risk_level = "medium"
    else:
        overall_verdict = "ready_to_merge"
        risk_level = "low"

    clean_title = scrub_diff_and_pii(pr_title, max_length=120) or "Pull Request"
    file_count = len(included_files) if included_files else len({d.file_path for d in audit_decisions})
    file_phrase = f" across {file_count} reviewed file(s)" if file_count > 0 else ""

    if not accepted:
        summary_raw = (
            f"Multi-agent review of '{clean_title}'{file_phrase} found no actionable defects "
            f"after {transcript.rounds_executed} round(s). All participating agents cleared the changes."
        )
    else:
        summary_raw = (
            f"Multi-agent review of '{clean_title}'{file_phrase} identified {len(accepted)} "
            f"actionable finding(s) ({len(auto_posted)} auto-posted, {len(human_review)} flagged "
            f"for human review) across {transcript.rounds_executed} debate round(s)."
        )

    highlights: list[str] = []
    if included_files:
        preview = ", ".join(included_files[:4])
        extra = f" (+{len(included_files) - 4} more)" if len(included_files) > 4 else ""
        highlights.append(scrub_diff_and_pii(f"Scope reviewed: {len(included_files)} file(s) ({preview}{extra})."))

    if accepted:
        for dec in accepted[:3]:
            highlights.append(
                scrub_diff_and_pii(
                    f"[{dec.severity.value.upper()}] {dec.claim} "
                    f"({dec.file_path}:L{dec.line_start}-L{dec.line_end}, "
                    f"{round(dec.consensus_confidence * 100)}% consensus)"
                )
            )
    else:
        highlights.append(
            "Security, Performance, and Clean Code agents confirmed no blocking defects in the changed lines."
        )

    if outcome.meta_arbitrations_triggered > 0:
        highlights.append(
            f"Meta-Agent arbitrated {outcome.meta_arbitrations_triggered} split vote(s) to reach binding consensus."
        )
    else:
        highlights.append(
            f"Debate converged cleanly in {transcript.rounds_executed} round(s) without requiring tie-breaking."
        )

    highlights.append(
        f"Token usage: {total_tokens:,} / {token_budget_limit:,} cap (CR_07)."
    )

    return AuditPROverview(
        summary=scrub_diff_and_pii(summary_raw, max_length=360),
        overall_verdict=overall_verdict,
        key_highlights=highlights[:5],
        risk_level=risk_level,
    )


def _build_agent_final_comments(
    agent_results: dict[AgentRole, AgentReviewResult] | None,
    round_1_claims: list[AuditRound1Claim],
    audit_decisions: list[AuditClusterDecision],
    meta_cases: list[AuditMetaArbitrationCase],
    cross_exam_messages: list[AuditCrossExamMessage],
) -> list[AuditAgentFinalComment]:
    """Generate one scrubbed closing statement for every participating agent (including 0-issue passes)."""
    final_comments: list[AuditAgentFinalComment] = []

    for role in (AgentRole.SECURITY, AgentRole.PERFORMANCE, AgentRole.CLEAN_CODE):
        res = agent_results.get(role) if agent_results else None
        authored_r1 = [c for c in round_1_claims if c.agent_role == role]
        issues_raised = len(authored_r1)
        accepted_supported = [
            d
            for d in audit_decisions
            if d.routing in (RoutingAction.AUTO_POST_INLINE, RoutingAction.HUMAN_REVIEW)
            and role in d.supporting_roles
        ]
        role_votes = [
            v for d in audit_decisions for v in d.votes if v.voter_role == role
        ]
        role_cross = [m for m in cross_exam_messages if m.speaker_agent == role]

        if any(d.severity in (Severity.CRITICAL, Severity.HIGH) for d in accepted_supported):
            stance: Literal["approve", "comment", "request_changes"] = "request_changes"
        elif accepted_supported:
            stance = "comment"
        elif issues_raised > 0:
            # Raised claims were filtered/discarded during consensus; keep advisory comment stance.
            stance = "comment"
        else:
            stance = "approve"

        conf_samples = [c.confidence for c in authored_r1] + [v.confidence for v in role_votes]
        confidence = round(sum(conf_samples) / len(conf_samples), 2) if conf_samples else 0.95
        confidence = max(0.0, min(1.0, confidence))

        raw_summary = sanitize_human_prose(res.summary, max_length=320) if res and res.summary else ""
        has_informative_summary = bool(raw_summary) and raw_summary.lower() not in _GENERIC_SUMMARIES
        summary_points = sanitize_human_points(res.summary, max_points=3) if res and res.summary else []

        key_points: list[str] = []
        if issues_raised == 0 and not accepted_supported:
            if has_informative_summary:
                comment_text = raw_summary
            else:
                comment_text = _DEFAULT_CLEAN_COMMENTS[role]
            key_points.append(_DEFAULT_CLEAN_COMMENTS[role])
            if role_cross:
                cross_note = f"Participated in {len(role_cross)} cross-examination review(s) of peer claims."
                comment_text = f"{comment_text} {cross_note}"
                key_points.append(cross_note)
        elif accepted_supported:
            top = accepted_supported[0]
            if has_informative_summary:
                comment_text = raw_summary
            else:
                comment_text = (
                    f"Raised {issues_raised} claim(s) with {len(accepted_supported)} accepted in consensus, "
                    f"led by {top.severity.value.upper()} issue in {top.file_path}."
                )
            for dec in accepted_supported[:3]:
                key_points.append(
                    f"[{dec.severity.value.upper()}] {dec.claim} ({dec.file_path}:L{dec.line_start}-L{dec.line_end})"
                )
            if role_cross and len(key_points) < 4:
                key_points.append(f"Contributed {len(role_cross)} peer cross-examination response(s).")
        else:
            comment_text = (
                raw_summary
                if has_informative_summary
                else f"Raised {issues_raised} initial observation(s); none met the consensus threshold after peer review."
            )
            for c in authored_r1[:2]:
                key_points.append(
                    f"Observed {c.title} ({c.file_path}:L{c.line_start}-L{c.line_end}) — below consensus threshold."
                )

        # Include any distinct extracted points from the LLM's structured summary up to 4 total.
        for sp in summary_points:
            if len(key_points) >= 4:
                break
            if sp.lower() not in _GENERIC_SUMMARIES and sp.lower() != comment_text.lower():
                key_points.append(sp)

        final_comments.append(
            AuditAgentFinalComment(
                agent=role.value,
                stance=stance,
                final_comment=sanitize_human_prose(comment_text, max_length=340),
                key_points=sanitize_human_points(key_points, max_points=4),
                issues_raised=issues_raised,
                confidence=confidence,
            )
        )

    if meta_cases:
        accepted_meta = [m for m in meta_cases if m.verdict == "accept"]
        rejected_meta = [m for m in meta_cases if m.verdict == "reject"]
        meta_cluster_ids = {m.cluster_id for m in accepted_meta}
        meta_decisions = [d for d in audit_decisions if d.cluster_id in meta_cluster_ids]
        if any(d.severity in (Severity.CRITICAL, Severity.HIGH) for d in meta_decisions):
            meta_stance: Literal["approve", "comment", "request_changes"] = "request_changes"
        elif accepted_meta:
            meta_stance = "comment"
        else:
            meta_stance = "approve"

        meta_conf = round(
            sum(m.final_confidence for m in meta_cases) / len(meta_cases),
            2,
        )
        lead_rationale = sanitize_human_prose(meta_cases[0].rationale, max_length=220)
        meta_comment = (
            f"Arbitrated {len(meta_cases)} split vote(s) ({len(accepted_meta)} accepted, "
            f"{len(rejected_meta)} rejected). {lead_rationale}"
        )
        meta_points = [
            f"{m.verdict.upper()} ({round(m.final_confidence * 100)}%): {m.claim} ({m.file_path}:L{m.line_start}-L{m.line_end})"
            for m in meta_cases[:4]
        ]
        final_comments.append(
            AuditAgentFinalComment(
                agent="meta_agent",
                stance=meta_stance,
                final_comment=sanitize_human_prose(meta_comment, max_length=340),
                key_points=sanitize_human_points(meta_points, max_points=4),
                issues_raised=len(meta_cases),
                confidence=max(0.0, min(1.0, meta_conf)),
            )
        )

    return final_comments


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
    audit_id: str | None = None,
    agent_results: dict[AgentRole, AgentReviewResult] | None = None,
    included_files: list[str] | None = None,
    publish_to_github: bool = True,
) -> ConsensusAuditRecord:
    """Create a diff-scrubbed, non-PII `ConsensusAuditRecord` from debate & consensus results."""
    claim_author_map: dict[str, AgentRole] = {
        c.claim_id: c.agent_role for c in transcript.final_claims if c.claim_id
    }
    round_1_claims: list[AuditRound1Claim] = []
    cross_exam_messages: list[AuditCrossExamMessage] = []
    audit_rounds: list[AuditDebateRound] = []

    for rd in transcript.rounds:
        if rd.round_number == 1:
            for c in rd.new_claims:
                rationale_text = c.remediation or c.evidence or c.claim
                round_1_claims.append(
                    AuditRound1Claim(
                        claim_id=c.claim_id,
                        agent_role=c.agent_role,
                        title=scrub_diff_and_pii(c.claim),
                        rationale=scrub_diff_and_pii(rationale_text),
                        severity=c.severity,
                        confidence=c.confidence,
                        file_path=c.file_path,
                        line_start=c.line_start,
                        line_end=c.line_end,
                        cwe_id=c.cwe_id,
                        owasp_category=c.owasp_category,
                        rule_id=c.rule_id,
                    )
                )
        rebuttals = [r for r in rd.responses if r.stance == CrossExamStance.REBUT]
        corroborations = [
            r for r in rd.responses if r.stance in (CrossExamStance.CORROBORATE, CrossExamStance.REFINE)
        ]
        for r in rd.responses:
            cross_exam_messages.append(
                AuditCrossExamMessage(
                    round_number=rd.round_number,
                    speaker_agent=r.reviewer_role,
                    target_agent=r.target_agent or claim_author_map.get(r.claim_id),
                    target_claim_id=r.claim_id,
                    stance=r.stance,
                    argument=scrub_diff_and_pii(
                        f"{r.rationale} {r.counter_evidence}".strip() if r.counter_evidence else r.rationale
                    ),
                    confidence_delta=round(r.confidence_delta, 4),
                    adjusted_confidence=round(r.adjusted_confidence, 4),
                )
            )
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
    meta_cases: list[AuditMetaArbitrationCase] = []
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
        if dec.arbitration is not None:
            meta_cases.append(
                AuditMetaArbitrationCase(
                    cluster_id=dec.cluster_id,
                    file_path=dec.finding.file_path,
                    line_start=dec.finding.line_start,
                    line_end=dec.finding.line_end,
                    claim=scrub_diff_and_pii(dec.finding.claim),
                    verdict=dec.arbitration.verdict,
                    final_confidence=dec.arbitration.final_confidence,
                    rationale=scrub_diff_and_pii(dec.arbitration.rationale),
                    tokens_estimated=dec.arbitration.tokens_estimated,
                )
            )
        is_dashboard_only_auto = (
            not publish_to_github and dec.routing == RoutingAction.AUTO_POST_INLINE
        )
        audit_decisions.append(
            AuditClusterDecision(
                finding_id=dec.cluster_id,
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
                remediation=scrub_diff_and_pii(dec.finding.remediation),
                human_action_status="ready_dashboard_only" if is_dashboard_only_auto else "pending",
                human_action_note=(
                    "Dashboard-only review (not posted to GitHub)." if is_dashboard_only_auto else ""
                ),
            )
        )

    if outcome.auto_post_findings:
        final_routing: Literal[
            "auto_posted", "human_review_flagged", "clean_or_discarded", "ready_dashboard_only"
        ] = "auto_posted" if publish_to_github else "ready_dashboard_only"
    elif outcome.human_review_findings:
        final_routing = "human_review_flagged"
    else:
        final_routing = "clean_or_discarded"

    total_tokens = transcript.total_tokens_estimated + outcome.total_arbitration_tokens
    pr_overview = _build_pr_overview(
        pr_title=pr_title,
        outcome=outcome,
        audit_decisions=audit_decisions,
        transcript=transcript,
        total_tokens=total_tokens,
        token_budget_limit=token_budget_limit,
        included_files=included_files,
    )
    agent_final_comments = _build_agent_final_comments(
        agent_results=agent_results,
        round_1_claims=round_1_claims,
        audit_decisions=audit_decisions,
        meta_cases=meta_cases,
        cross_exam_messages=cross_exam_messages,
    )
    record_kwargs: dict[str, object] = {}
    if audit_id:
        record_kwargs["audit_id"] = audit_id
    return ConsensusAuditRecord(
        **record_kwargs,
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
        pr_overview=pr_overview,
        agent_final_comments=agent_final_comments,
        debate_transcript=audit_rounds,
        decisions=audit_decisions,
        round_1=round_1_claims,
        cross_examination=cross_exam_messages,
        consensus=audit_decisions,
        meta_arbitration=meta_cases,
        auto_posted_count=len(outcome.auto_post_findings),
        human_review_count=len(outcome.human_review_findings),
        discarded_count=len(outcome.discarded_findings),
        meta_arbitrations_triggered=outcome.meta_arbitrations_triggered,
        inline_comments_posted=inline_comments_posted,
        used_inline_fallback=used_inline_fallback,
        publish_to_github=publish_to_github,
        final_routing_outcome=final_routing,
    )


class AuditStore:
    """Persistent (SQLite) or in-memory store for scrubbed PR audit records and live webhook events."""

    def __init__(
        self,
        max_records: int = 200,
        max_events: int = 200,
        sqlite_store: SQLiteStateStore | None = None,
    ) -> None:
        self._sqlite = sqlite_store
        self._max_events = max_events
        self._records: deque[ConsensusAuditRecord] = deque(maxlen=max_records)
        self._by_id: dict[str, ConsensusAuditRecord] = {}
        self._events: deque[WebhookActivityEvent] = deque(maxlen=max_events)

    def record_audit(self, audit: ConsensusAuditRecord) -> None:
        if self._sqlite is not None:
            self._sqlite.upsert_audit(
                audit_id=audit.audit_id,
                repo_full_name=audit.repo_full_name,
                pr_number=audit.pr_number,
                created_at=audit.created_at.isoformat(),
                payload=audit.model_dump(mode="json"),
            )
            return
        if len(self._records) == self._records.maxlen and self._records:
            oldest = self._records[0]
            self._by_id.pop(oldest.audit_id, None)
        self._records.append(audit)
        self._by_id[audit.audit_id] = audit

    def get_audit(self, audit_id: str) -> ConsensusAuditRecord | None:
        if self._sqlite is not None:
            raw = self._sqlite.get_audit(audit_id)
            return ConsensusAuditRecord.model_validate(raw) if raw else None
        return self._by_id.get(audit_id)

    def list_audits(
        self,
        limit: int = 50,
        repo_full_name: str | None = None,
    ) -> list[ConsensusAuditRecord]:
        if self._sqlite is not None:
            return [
                ConsensusAuditRecord.model_validate(raw)
                for raw in self._sqlite.list_audits(limit=limit, repo_full_name=repo_full_name)
            ]
        items = list(reversed(self._records))
        if repo_full_name:
            target = repo_full_name.strip().lower()
            items = [r for r in items if r.repo_full_name.lower() == target]
        return items[:limit]

    def update_finding_action(
        self,
        audit_id: str,
        finding_id: str,
        action_status: Literal["approved_posted", "dismissed"],
        note: str = "",
    ) -> AuditClusterDecision | None:
        audit = self.get_audit(audit_id)
        if audit is None:
            return None
        updated_decision: AuditClusterDecision | None = None
        for decision in audit.decisions:
            if decision.finding_id == finding_id or decision.cluster_id == finding_id:
                decision.human_action_status = action_status
                decision.human_action_note = scrub_diff_and_pii(note)
                if action_status == "approved_posted":
                    audit.inline_comments_posted += 1
                updated_decision = decision
                break
        if updated_decision is None:
            return None
        # Keep `consensus` list synchronized with `decisions`.
        for consensus_item in audit.consensus:
            if consensus_item.finding_id == finding_id or consensus_item.cluster_id == finding_id:
                consensus_item.human_action_status = updated_decision.human_action_status
                consensus_item.human_action_note = updated_decision.human_action_note
        if self._sqlite is not None:
            self._sqlite.upsert_audit(
                audit_id=audit.audit_id,
                repo_full_name=audit.repo_full_name,
                pr_number=audit.pr_number,
                created_at=audit.created_at.isoformat(),
                payload=audit.model_dump(mode="json"),
            )
        return updated_decision

    def record_webhook_event(self, event: WebhookActivityEvent) -> None:
        if self._sqlite is not None:
            self._sqlite.insert_webhook_event(
                event_id=event.event_id,
                repo_full_name=event.repo_full_name,
                timestamp=event.timestamp.isoformat(),
                payload=event.model_dump(mode="json"),
                max_events=self._max_events,
            )
            return
        self._events.append(event)

    def list_webhook_events(
        self,
        limit: int = 50,
        repo_full_name: str | None = None,
    ) -> list[WebhookActivityEvent]:
        if self._sqlite is not None:
            return [
                WebhookActivityEvent.model_validate(raw)
                for raw in self._sqlite.list_webhook_events(
                    limit=limit,
                    repo_full_name=repo_full_name,
                )
            ]
        items = list(reversed(self._events))
        if repo_full_name:
            target = repo_full_name.strip().lower()
            items = [e for e in items if e.repo_full_name.lower() == target]
        return items[:limit]

    def compute_metrics(
        self,
        active_concurrent_reviews: int = 0,
        max_concurrent_reviews: int = 50,
        token_budget_limit: int = 100_000,
        repo_full_name: str | None = None,
    ) -> ObservabilityMetrics:
        records = self.list_audits(limit=500, repo_full_name=repo_full_name)
        roles = [AgentRole.SECURITY.value, AgentRole.PERFORMANCE.value, AgentRole.CLEAN_CODE.value]
        empty_matrix = {
            r1: {r2: (1.0 if r1 == r2 else 0.0) for r2 in roles}
            for r1 in roles
        }
        if not records:
            return ObservabilityMetrics(
                active_concurrent_reviews=active_concurrent_reviews,
                max_concurrent_reviews=max_concurrent_reviews,
                token_budget_limit=token_budget_limit,
                agent_agreement_matrix=empty_matrix,
            )

        today_utc = datetime.now(timezone.utc).date()
        prs_today = sum(1 for r in records if r.created_at.astimezone(timezone.utc).date() == today_utc)

        latencies = sorted(r.latency_seconds for r in records)
        tokens = [r.total_tokens_used for r in records]
        median_lat = round(float(statistics.median(latencies)), 3)
        p95_index = min(len(latencies) - 1, max(0, int(round(0.95 * (len(latencies) - 1)))))
        p95_lat = round(float(latencies[p95_index]), 3)
        avg_tok = round(sum(tokens) / len(tokens), 1)
        max_tok = max(tokens)
        utilization = round((avg_tok / token_budget_limit) * 100.0, 2) if token_budget_limit else 0.0

        matrix, kappa = _compute_agent_agreement_and_kappa(records, roles)

        return ObservabilityMetrics(
            total_reviews=len(records),
            prs_analyzed_today=prs_today,
            median_latency_seconds=median_lat,
            latency_sla_seconds=120.0,
            latency_within_sla=median_lat <= 120.0,
            p95_latency_seconds=p95_lat,
            p95_latency_sla_seconds=300.0,
            p95_latency_within_sla=p95_lat <= 300.0,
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
            agent_agreement_matrix=matrix,
            cohens_kappa=kappa,
            cohens_kappa_target=0.6,
        )


def _compute_agent_agreement_and_kappa(
    records: list[ConsensusAuditRecord],
    roles: list[str],
) -> tuple[dict[str, dict[str, float]], float]:
    """Compute pairwise Agent Agreement Matrix and binary Cohen's kappa across consensus votes."""
    pair_agree: dict[tuple[str, str], int] = {}
    pair_total: dict[tuple[str, str], int] = {}
    # Contingency counts for binary Cohen's kappa (corroborate=1 vs rebut=0) across all rater pairs.
    n11 = 0
    n10 = 0
    n01 = 0
    n00 = 0

    for rec in records:
        for decision in rec.decisions:
            binary_votes = {
                v.voter_role.value: (1 if v.stance == CrossExamStance.CORROBORATE else 0)
                for v in decision.votes
                if v.stance in (CrossExamStance.CORROBORATE, CrossExamStance.REBUT)
            }
            voted_roles = sorted(binary_votes.keys())
            for idx, r_a in enumerate(voted_roles):
                for r_b in voted_roles[idx + 1 :]:
                    va, vb = binary_votes[r_a], binary_votes[r_b]
                    pair_total[(r_a, r_b)] = pair_total.get((r_a, r_b), 0) + 1
                    pair_total[(r_b, r_a)] = pair_total.get((r_b, r_a), 0) + 1
                    if va == vb:
                        pair_agree[(r_a, r_b)] = pair_agree.get((r_a, r_b), 0) + 1
                        pair_agree[(r_b, r_a)] = pair_agree.get((r_b, r_a), 0) + 1
                    if va == 1 and vb == 1:
                        n11 += 1
                    elif va == 1 and vb == 0:
                        n10 += 1
                    elif va == 0 and vb == 1:
                        n01 += 1
                    else:
                        n00 += 1

    matrix: dict[str, dict[str, float]] = {}
    for r1 in roles:
        matrix[r1] = {}
        for r2 in roles:
            if r1 == r2:
                matrix[r1][r2] = 1.0
            else:
                tot = pair_total.get((r1, r2), 0)
                matrix[r1][r2] = round(pair_agree.get((r1, r2), 0) / tot, 4) if tot else 0.0

    total_pairs = n11 + n10 + n01 + n00
    if total_pairs == 0:
        return matrix, 0.0

    po = (n11 + n00) / total_pairs
    p_yes_a = (n11 + n10) / total_pairs
    p_yes_b = (n11 + n01) / total_pairs
    p_no_a = (n01 + n00) / total_pairs
    p_no_b = (n10 + n00) / total_pairs
    pe = (p_yes_a * p_yes_b) + (p_no_a * p_no_b)
    if pe >= 1.0:
        kappa = 1.0 if po >= 1.0 else 0.0
    else:
        kappa = (po - pe) / (1.0 - pe)
    return matrix, round(max(-1.0, min(1.0, kappa)), 4)
