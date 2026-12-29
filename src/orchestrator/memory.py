"""Ephemeral stateful per-PR session memory with strict CR_09 cleanup guarantees."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from src.agents.schemas import (
    AGENT_ROLE_ORDER,
    SEVERITY_ORDER,
    AgentFinding,
    AgentReviewResult,
    AgentRole,
    DebateTranscript,
    MultiAgentReviewResult,
)
from src.consensus.engine import ConsensusOutcome
from src.parser.models import ParsedPRContext


@dataclass
class SessionMemory:
    """In-memory per-PR review state storing normalized diffs and multi-agent findings.

    Strictly ephemeral: `wipe()` / `cleanup()` MUST run inside a `finally` block so no
    transient PR source code, unified patches, or intermediate findings persist (CR_09).
    """

    job_id: str
    repo_full_name: str = ""
    pr_number: int = 0
    head_sha: str = ""
    raw_files: list[dict[str, Any]] = field(default_factory=list)
    file_contents: dict[str, str] = field(default_factory=dict)
    parsed_context: ParsedPRContext | None = None
    agent_results: dict[AgentRole, AgentReviewResult] = field(default_factory=dict)
    findings: list[AgentFinding] = field(default_factory=list)
    debate_transcript: DebateTranscript | None = None
    consensus_outcome: ConsensusOutcome | None = None
    comment_body: str | None = None
    inline_comments_posted: int = 0
    cleaned: bool = False

    def set_parsed_context(self, context: ParsedPRContext) -> None:
        """Store the normalized, token-budgeted PR diff context."""
        self.parsed_context = context

    def record_agent_result(self, result: AgentReviewResult) -> None:
        """Record a specialized agent's structured output in session memory."""
        self.agent_results[result.agent_role] = result
        self.findings.extend(result.findings)

    def get_sorted_findings(self) -> list[AgentFinding]:
        """Return all recorded findings deterministically sorted by severity/role/location."""
        return sorted(
            self.findings,
            key=lambda item: (
                SEVERITY_ORDER[item.severity],
                AGENT_ROLE_ORDER[item.agent_role],
                item.file_path,
                item.line_start,
                item.line_end,
                item.claim,
            ),
        )

    def build_multi_agent_result(
        self,
        model_used: str = "",
        deterministic_seed: int = 42,
    ) -> MultiAgentReviewResult:
        """Produce a detached `MultiAgentReviewResult` snapshot safe to return after `wipe()`."""
        ordered_roles = sorted(
            self.agent_results.keys(),
            key=lambda role: AGENT_ROLE_ORDER[role],
        )
        copied_results: dict[AgentRole, AgentReviewResult] = {
            role: self.agent_results[role].model_copy(deep=True) for role in ordered_roles
        }
        sorted_findings = [item.model_copy(deep=True) for item in self.get_sorted_findings()]
        total_tokens = sum(res.tokens_estimated for res in copied_results.values())
        truncated = any(res.truncated for res in copied_results.values()) or bool(
            self.parsed_context and self.parsed_context.budget_report.truncated
        )

        role_counts = [
            f"{role.value}: {len(copied_results[role].findings)}" for role in ordered_roles
        ]
        summary = (
            f"Completed multi-agent review across {len(ordered_roles)} agent(s) "
            f"({', '.join(role_counts)}); {len(sorted_findings)} total finding(s)."
            if ordered_roles
            else "No agents executed."
        )

        resolved_model = model_used or next(
            (res.model_used for res in copied_results.values() if res.model_used),
            "",
        )

        return MultiAgentReviewResult(
            summary=summary,
            agent_results=copied_results,
            findings=sorted_findings,
            model_used=resolved_model,
            deterministic_seed=deterministic_seed,
            total_tokens_estimated=total_tokens,
            truncated=truncated,
        )

    def wipe(self) -> None:
        """Explicitly clear all transient PR diffs, source contents, and findings (CR_09)."""
        for item in self.raw_files:
            if isinstance(item, dict):
                item.clear()
        self.raw_files.clear()
        self.file_contents.clear()
        if self.parsed_context is not None:
            self.parsed_context.wipe()
            self.parsed_context = None
        for res in self.agent_results.values():
            res.findings.clear()
        self.agent_results.clear()
        self.findings.clear()
        if self.debate_transcript is not None:
            self.debate_transcript.rounds.clear()
            self.debate_transcript.final_claims.clear()
            self.debate_transcript.all_responses.clear()
            self.debate_transcript = None
        if self.consensus_outcome is not None:
            self.consensus_outcome.decisions.clear()
            self.consensus_outcome.auto_post_findings.clear()
            self.consensus_outcome.human_review_findings.clear()
            self.consensus_outcome.discarded_findings.clear()
            self.consensus_outcome = None
        self.comment_body = None
        self.inline_comments_posted = 0
        self.cleaned = True

    def cleanup(self) -> None:
        """Alias for `wipe()` preserved for backward compatibility."""
        self.wipe()
