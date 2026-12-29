"""Deterministic Markdown formatter for MACQAS GitHub PR review comments."""

from __future__ import annotations

from collections import Counter

from src.agents.schemas import SecurityReviewResult, Severity
from src.parser.models import TokenBudgetReport

SEVERITY_DISPLAY: list[tuple[Severity, str]] = [
    (Severity.CRITICAL, "Critical"),
    (Severity.HIGH, "High"),
    (Severity.MEDIUM, "Medium"),
    (Severity.LOW, "Low"),
    (Severity.INFO, "Info"),
]


def format_pr_review_comment(
    result: SecurityReviewResult,
    head_sha: str,
    budget_report: TokenBudgetReport | None = None,
) -> str:
    """Render a deterministic GitHub-flavored Markdown security review comment."""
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
        line_span = (
            f"L{item.line_range.start}"
            if item.line_range.start == item.line_range.end
            else f"L{item.line_range.start}-L{item.line_range.end}"
        )
        tags = [t for t in (item.owasp_category, item.cwe_id) if t]
        tag_str = f" ({', '.join(tags)})" if tags else ""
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
