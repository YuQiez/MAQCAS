"""Structured Pydantic v2 output schemas for the MACQAS Security Agent."""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Severity(str, Enum):
    """Normalized vulnerability severity scale."""

    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    INFO = "info"


SEVERITY_ORDER: dict[Severity, int] = {
    Severity.CRITICAL: 0,
    Severity.HIGH: 1,
    Severity.MEDIUM: 2,
    Severity.LOW: 3,
    Severity.INFO: 4,
}


class LineRange(BaseModel):
    """Inclusive 1-based line range within a PR file."""

    model_config = ConfigDict(extra="forbid")

    start: int = Field(..., ge=1)
    end: int = Field(..., ge=1)

    @model_validator(mode="after")
    def _validate_order(self) -> LineRange:
        if self.end < self.start:
            raise ValueError("line_range.end must be greater than or equal to line_range.start.")
        return self


class SecurityFinding(BaseModel):
    """Single OWASP/CWE-grounded security finding produced by the Security Agent."""

    model_config = ConfigDict(extra="ignore")

    finding: str = Field(..., min_length=3, description="Concise vulnerability title/description.")
    file: str = Field(..., min_length=1, description="Repository-relative path of the affected file.")
    line_range: LineRange
    severity: Severity
    confidence: float = Field(..., ge=0.0, le=1.0, description="Model confidence in [0.0, 1.0].")
    cwe_id: str | None = Field(default=None, description="CWE identifier, e.g. CWE-89.")
    owasp_category: str | None = Field(
        default=None,
        description="OWASP Top 10 category, e.g. A03:2021-Injection.",
    )
    evidence: str = Field(..., min_length=3, description="Concrete diff evidence justifying the finding.")
    remediation: str = Field(default="", description="Recommended minimal secure fix.")


class SecurityReviewResult(BaseModel):
    """Validated structured output returned by the Security Agent."""

    model_config = ConfigDict(extra="ignore")

    summary: str = Field(..., min_length=1)
    findings: list[SecurityFinding] = Field(default_factory=list)
    model_used: str = Field(default="")
    deterministic_seed: int = Field(default=42)
    tokens_estimated: int = Field(default=0, ge=0)
    truncated: bool = Field(default=False)

    def sorted_findings(self) -> list[SecurityFinding]:
        """Return findings in deterministic severity/file/line order."""
        return sorted(
            self.findings,
            key=lambda item: (
                SEVERITY_ORDER[item.severity],
                item.file,
                item.line_range.start,
                item.line_range.end,
                item.finding,
            ),
        )
