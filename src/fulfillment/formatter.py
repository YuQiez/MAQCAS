"""Deterministic Markdown formatters and inline review mappers for GitHub PR comments."""

from __future__ import annotations

from collections import Counter
from typing import Any

from src.agents.schemas import (
    AgentFinding,
    AgentRole,
    MultiAgentReviewResult,
    SecurityReviewResult,
    Severity,
)
from src.consensus.audit import ConsensusAuditRecord
from src.consensus.engine import ConsensusFinding, ConsensusOutcome
from src.parser.models import ParsedPRContext, TokenBudgetReport

SEVERITY_DISPLAY: list[tuple[Severity, str]] = [
    (Severity.CRITICAL, "Critical"),
    (Severity.HIGH, "High"),
    (Severity.MEDIUM, "Medium"),
    (Severity.LOW, "Low"),
    (Severity.INFO, "Info"),
]

AGENT_ROLE_DISPLAY: list[tuple[AgentRole, str]] = [
    (AgentRole.SECURITY, "Security"),
    (AgentRole.PERFORMANCE, "Performance"),
    (AgentRole.CLEAN_CODE, "Clean Code"),
]


def _format_line_span(start: int, end: int) -> str:
    return f"L{start}" if start == end else f"L{start}-L{end}"


def _format_tags(
    owasp_category: str | None = None,
    cwe_id: str | None = None,
    rule_id: str | None = None,
) -> str:
    tags = [t for t in (owasp_category, cwe_id, rule_id) if t]
    return f" ({', '.join(tags)})" if tags else ""


def format_pr_review_comment(
    result: SecurityReviewResult,
    head_sha: str,
    budget_report: TokenBudgetReport | None = None,
) -> str:
    """Render a deterministic GitHub-flavored Markdown security review comment (Iteration 1)."""
    ordered_findings = result.sorted_findings()
    counts = Counter(item.severity for item in ordered_findings)
    short_sha = head_sha[:7]

    lines: list[str] = [
        "## MACQAS Security Review",
        "",
        f"**Commit:** `{short_sha}` | **Findings:** `{len(ordered_findings)}` | "
        f"**Model:** `{result.model_used or 'deterministic'}` (`temp=0`, `seed={result.deterministic_seed}`)",
        "",
        f"**Summary:** {result.summary}",
        "",
    ]

    if budget_report and budget_report.truncated:
        lines.append(
            f"> **Token Budget Notice (`CR_07`):** Diff context was deterministically truncated to "
            f"stay within the `{budget_report.budget_limit:,}`-token budget "
            f"({len(budget_report.included_files)} file(s) included, "
            f"{len(budget_report.omitted_files)} file(s) omitted)."
        )
        lines.append("")

    if not ordered_findings:
        lines.append("No OWASP Top 10 / CWE security issues were detected in the reviewed diff.")
        return "\n".join(lines)

    counts_summary = " | ".join(
        f"{label}: `{counts.get(sev, 0)}`" for sev, label in SEVERITY_DISPLAY if counts.get(sev, 0)
    )
    lines.append(f"**Severity Breakdown:** {counts_summary}")
    lines.append("")
    lines.append("### Findings")
    lines.append("")

    for idx, item in enumerate(ordered_findings, start=1):
        line_span = _format_line_span(item.line_range.start, item.line_range.end)
        tag_str = _format_tags(owasp_category=item.owasp_category, cwe_id=item.cwe_id)
        confidence_pct = f"{item.confidence * 100:.0f}%"

        lines.extend(
            [
                f"#### {idx}. [{item.severity.value.upper()}] {item.finding}{tag_str}",
                f"- **Location:** `{item.file}:{line_span}`",
                f"- **Confidence:** `{confidence_pct}`",
                f"- **Evidence:** {item.evidence}",
            ]
        )
        if item.remediation:
            lines.append(f"- **Remediation:** {item.remediation}")
        lines.append("")

    return "\n".join(lines).rstrip()


def format_inline_finding_comment(finding: AgentFinding) -> str:
    """Format a single `AgentFinding` as a concise GitHub inline PR review comment."""
    role_label = finding.agent_role.value.replace("_", " ").upper()
    tag_str = _format_tags(
        owasp_category=finding.owasp_category,
        cwe_id=finding.cwe_id,
        rule_id=finding.rule_id,
    )
    confidence_pct = f"{finding.confidence * 100:.0f}%"
    lines = [
        f"**[{finding.severity.value.upper()}][{role_label}]** {finding.claim}{tag_str}",
        "",
        f"- **Confidence:** `{confidence_pct}`",
        f"- **Evidence:** {finding.evidence}",
    ]
    if finding.remediation:
        lines.append(f"- **Remediation:** {finding.remediation}")
    return "\n".join(lines)


def build_inline_review_comments(
    findings: list[AgentFinding],
    parsed_context: ParsedPRContext | None,
) -> tuple[list[dict[str, Any]], list[AgentFinding]]:
    """Map multi-agent findings onto valid right-side diff lines for GitHub inline comments.

    Returns `(inline_comments, unmapped_findings)`.
    """
    if parsed_context is None:
        return [], list(findings)

    inline_comments: list[dict[str, Any]] = []
    unmapped: list[AgentFinding] = []

    for finding in findings:
        resolved = parsed_context.resolve_inline_line_range(
            file_path=finding.file_path,
            line_start=finding.line_start,
            line_end=finding.line_end,
        )
        if resolved is None:
            unmapped.append(finding)
            continue

        resolved_start, resolved_end = resolved
        comment_payload: dict[str, Any] = {
            "path": finding.file_path.lstrip("./"),
            "side": "RIGHT",
            "line": resolved_end,
            "body": format_inline_finding_comment(finding),
        }
        if resolved_start < resolved_end:
            comment_payload["start_line"] = resolved_start
            comment_payload["start_side"] = "RIGHT"
        inline_comments.append(comment_payload)

    return inline_comments, unmapped


def format_multi_agent_summary_comment(
    result: MultiAgentReviewResult,
    head_sha: str,
    budget_report: TokenBudgetReport | None = None,
    inline_fallback_notice: bool = False,
) -> str:
    """Render a categorized multi-agent Markdown summary comment (Security, Performance, Clean Code)."""
    ordered_findings = result.sorted_findings()
    counts = Counter(item.severity for item in ordered_findings)
    short_sha = head_sha[:7]

    lines: list[str] = [
        "## MACQAS Multi-Agent Code Review",
        "",
        f"**Commit:** `{short_sha}` | **Total Findings:** `{len(ordered_findings)}` | "
        f"**Agents:** `{len(result.agent_results)}` | "
        f"**Model:** `{result.model_used or 'deterministic'}` (`temp=0`, `seed={result.deterministic_seed}`)",
        "",
        f"**Overview:** {result.summary}",
        "",
    ]

    if budget_report and budget_report.truncated:
        lines.append(
            f"> **Token Budget Notice (`CR_07`):** Diff context was deterministically truncated to "
            f"stay within the `{budget_report.budget_limit:,}`-token multi-agent budget "
            f"({len(budget_report.included_files)} file(s) included, "
            f"{len(budget_report.omitted_files)} file(s) omitted)."
        )
        lines.append("")

    if inline_fallback_notice:
        lines.append(
            "> **Inline Comment Fallback:** GitHub rejected one or more inline line positions; "
            "all findings are preserved in this summary comment."
        )
        lines.append("")

    if not ordered_findings:
        lines.append(
            "No security, performance, or clean-code issues were detected in the reviewed diff."
        )
        return "\n".join(lines)

    counts_summary = " | ".join(
        f"{label}: `{counts.get(sev, 0)}`" for sev, label in SEVERITY_DISPLAY if counts.get(sev, 0)
    )
    lines.append(f"**Severity Breakdown:** {counts_summary}")
    lines.append("")

    for role, section_title in AGENT_ROLE_DISPLAY:
        role_result = result.agent_results.get(role)
        role_findings = result.findings_by_role(role)
        if role_result is None and not role_findings:
            continue

        lines.append(f"### {section_title} ({len(role_findings)})")
        if role_result is not None:
            lines.append(f"_{role_result.summary}_")
        lines.append("")

        if not role_findings:
            lines.append(f"No {section_title.lower()} issues detected.")
            lines.append("")
            continue

        for idx, item in enumerate(role_findings, start=1):
            line_span = _format_line_span(item.line_start, item.line_end)
            tag_str = _format_tags(
                owasp_category=item.owasp_category,
                cwe_id=item.cwe_id,
                rule_id=item.rule_id,
            )
            confidence_pct = f"{item.confidence * 100:.0f}%"
            lines.extend(
                [
                    f"#### {idx}. [{item.severity.value.upper()}] {item.claim}{tag_str}",
                    f"- **Location:** `{item.file_path}:{line_span}`",
                    f"- **Confidence:** `{confidence_pct}`",
                    f"- **Evidence:** {item.evidence}",
                ]
            )
            if item.remediation:
                lines.append(f"- **Remediation:** {item.remediation}")
            lines.append("")

    return "\n".join(lines).rstrip()


def format_consensus_inline_comment(
    decision: ConsensusFinding,
    audit_url: str | None = None,
) -> str:
    """Format a consensus-approved finding (>= 0.8) for inline GitHub PR commenting."""
    finding = decision.finding
    role_label = finding.agent_role.value.replace("_", " ").upper()
    tag_str = _format_tags(
        owasp_category=finding.owasp_category,
        cwe_id=finding.cwe_id,
        rule_id=finding.rule_id,
    )
    confidence_pct = f"{decision.consensus_confidence * 100:.0f}%"
    supporters = ", ".join(r.value.replace("_", " ").title() for r in decision.supporting_roles) or role_label
    verdict_badge = decision.final_verdict.upper()

    lines = [
        f"**[{finding.severity.value.upper()}][{role_label}]** {finding.claim}{tag_str}",
        "",
        f"- **Consensus Verdict:** `{verdict_badge}` | **Consensus Confidence:** `{confidence_pct}` | **Supporters:** {supporters}",
        f"- **Rationale:** {decision.rationale}",
        f"- **Evidence:** {finding.evidence}",
    ]
    if decision.arbitration is not None:
        lines.append(
            f"- **Meta-Agent Arbitration:** `{decision.arbitration.verdict.upper()}` — "
            f"{decision.arbitration.rationale}"
        )
    if finding.remediation:
        lines.append(f"- **Remediation:** {finding.remediation}")
    if audit_url:
        lines.append(f"- **Audit Trail:** [View Consensus Audit]({audit_url})")
    return "\n".join(lines)


def build_consensus_inline_comments(
    decisions: list[ConsensusFinding],
    parsed_context: ParsedPRContext | None,
    audit_url: str | None = None,
) -> tuple[list[dict[str, Any]], list[ConsensusFinding]]:
    """Map auto-postable consensus decisions (>= 0.8) onto valid right-side diff lines."""
    if parsed_context is None:
        return [], list(decisions)

    inline_comments: list[dict[str, Any]] = []
    unmapped: list[ConsensusFinding] = []

    for decision in decisions:
        finding = decision.finding
        resolved = parsed_context.resolve_inline_line_range(
            file_path=finding.file_path,
            line_start=finding.line_start,
            line_end=finding.line_end,
        )
        if resolved is None:
            unmapped.append(decision)
            continue

        resolved_start, resolved_end = resolved
        payload: dict[str, Any] = {
            "path": finding.file_path.lstrip("./"),
            "side": "RIGHT",
            "line": resolved_end,
            "body": format_consensus_inline_comment(decision, audit_url=audit_url),
        }
        if resolved_start < resolved_end:
            payload["start_line"] = resolved_start
            payload["start_side"] = "RIGHT"
        inline_comments.append(payload)

    return inline_comments, unmapped


def format_consensus_summary_comment(
    outcome: ConsensusOutcome,
    audit: ConsensusAuditRecord,
    model_used: str = "",
    deterministic_seed: int = 42,
    budget_report: TokenBudgetReport | None = None,
    inline_fallback_notice: bool = False,
    audit_url: str | None = None,
) -> str:
    """Render a consensus-backed GitHub PR summary with verdict, confidence, rationale, and audit link."""
    short_sha = audit.head_sha[:7]
    lines: list[str] = [
        "## MACQAS Consensus Code Review",
        "",
        f"**Commit:** `{short_sha}` | **Debate Rounds:** `{audit.debate_rounds_executed}` | "
        f"**Auto-Posted:** `{len(outcome.auto_post_findings)}` | "
        f"**Human Review:** `{len(outcome.human_review_findings)}` | "
        f"**Discarded:** `{len(outcome.discarded_findings)}` | "
        f"**Meta-Arbitrations:** `{outcome.meta_arbitrations_triggered}`",
        f"**Model:** `{model_used or 'deterministic'}` (`temp=0`, `seed={deterministic_seed}`) | "
        f"**Tokens:** `{audit.total_tokens_used:,} / {audit.token_budget_limit:,}`",
        "",
    ]

    if audit_url:
        lines.append(f"**Consensus Audit Trail:** [Inspect full debate & voting log]({audit_url})")
        lines.append("")

    if audit.convergence_reason:
        lines.append(f"**Debate Convergence:** {audit.convergence_reason}")
        lines.append("")

    if budget_report and budget_report.truncated:
        lines.append(
            f"> **Token Budget Notice (`CR_07`):** Diff context was deterministically truncated to "
            f"stay within the `{budget_report.budget_limit:,}`-token multi-round budget."
        )
        lines.append("")

    if inline_fallback_notice:
        lines.append(
            "> **Inline Comment Fallback:** GitHub rejected one or more inline line positions; "
            "all consensus findings are preserved in this summary comment."
        )
        lines.append("")

    if not outcome.auto_post_findings and not outcome.human_review_findings:
        lines.append(
            "Consensus review completed with no high- or medium-confidence defects requiring action."
        )
        return "\n".join(lines)

    if outcome.auto_post_findings:
        lines.append("### Agreed Consensus Findings (Auto-Posted, Confidence >= 80%)")
        lines.append("")
        for idx, dec in enumerate(outcome.auto_post_findings, start=1):
            f = dec.finding
            span = _format_line_span(f.line_start, f.line_end)
            tags = _format_tags(f.owasp_category, f.cwe_id, f.rule_id)
            conf_pct = f"{dec.consensus_confidence * 100:.0f}%"
            lines.extend(
                [
                    f"#### {idx}. [{f.severity.value.upper()}][{f.agent_role.value.upper()}] {f.claim}{tags}",
                    f"- **Location:** `{f.file_path}:{span}`",
                    f"- **Consensus Verdict:** `{dec.final_verdict.upper()}` | **Confidence:** `{conf_pct}`",
                    f"- **Rationale:** {dec.rationale}",
                    f"- **Evidence:** {f.evidence}",
                ]
            )
            if f.remediation:
                lines.append(f"- **Remediation:** {f.remediation}")
            lines.append("")

    if outcome.human_review_findings:
        lines.append("### Flagged for Human Review (Confidence 50%–79%)")
        lines.append("")
        for idx, dec in enumerate(outcome.human_review_findings, start=1):
            f = dec.finding
            span = _format_line_span(f.line_start, f.line_end)
            conf_pct = f"{dec.consensus_confidence * 100:.0f}%"
            lines.extend(
                [
                    f"#### {idx}. [{f.severity.value.upper()}][{f.agent_role.value.upper()}] {f.claim}",
                    f"- **Location:** `{f.file_path}:{span}`",
                    f"- **Consensus Verdict:** `{dec.final_verdict.upper()}` | **Confidence:** `{conf_pct}`",
                    f"- **Rationale:** {dec.rationale}",
                ]
            )
            if f.remediation:
                lines.append(f"- **Remediation:** {f.remediation}")
            lines.append("")

    return "\n".join(lines).rstrip()
