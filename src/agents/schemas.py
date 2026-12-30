"""Structured Pydantic v2 output schemas for all MACQAS agents."""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class Severity(str, Enum):
    """Normalized vulnerability and quality issue severity scale."""

    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    INFO = "info"


class AgentRole(str, Enum):
    """Specialized MACQAS reviewer roles."""

    SECURITY = "security"
    PERFORMANCE = "performance"
    CLEAN_CODE = "clean_code"


SEVERITY_ORDER: dict[Severity, int] = {
    Severity.CRITICAL: 0,
    Severity.HIGH: 1,
    Severity.MEDIUM: 2,
    Severity.LOW: 3,
    Severity.INFO: 4,
}

AGENT_ROLE_ORDER: dict[AgentRole, int] = {
    AgentRole.SECURITY: 0,
    AgentRole.PERFORMANCE: 1,
    AgentRole.CLEAN_CODE: 2,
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


class AgentFinding(BaseModel):
    """Unified structured finding schema shared across all MACQAS specialized agents."""

    model_config = ConfigDict(extra="ignore")

    claim_id: str = Field(default="", description="Deterministic claim identifier assigned during debate.")
    claim: str = Field(..., min_length=3, description="Concise claim/title of the detected issue.")
    file_path: str = Field(..., min_length=1, description="Repository-relative file path.")
    line_start: int = Field(..., ge=1, description="Inclusive 1-based starting line number.")
    line_end: int = Field(..., ge=1, description="Inclusive 1-based ending line number.")
    severity: Severity
    confidence: float = Field(..., ge=0.0, le=1.0, description="Model confidence in [0.0, 1.0].")
    evidence: str = Field(..., min_length=3, description="Verbatim diff evidence justifying the claim.")
    agent_role: AgentRole
    remediation: str = Field(default="", description="Minimal concrete fix recommendation.")
    cwe_id: str | None = Field(default=None, description="Optional CWE identifier (Security).")
    owasp_category: str | None = Field(
        default=None,
        description="Optional OWASP Top 10 category (Security).",
    )
    rule_id: str | None = Field(
        default=None,
        description="Optional rule/pattern tag (e.g. PEP8-E722, PERF-NPLUS1).",
    )

    @field_validator("severity", mode="before")
    @classmethod
    def _normalize_severity(cls, value: object) -> object:
        return value.strip().lower() if isinstance(value, str) else value

    @model_validator(mode="after")
    def _validate_line_bounds(self) -> AgentFinding:
        if self.line_end < self.line_start:
            raise ValueError("line_end must be greater than or equal to line_start.")
        return self

    @property
    def line_range(self) -> LineRange:
        """Return a `LineRange` view of `(line_start, line_end)`."""
        return LineRange(start=self.line_start, end=self.line_end)


class AgentReviewResult(BaseModel):
    """Validated structured output returned by an individual specialized agent."""

    model_config = ConfigDict(extra="ignore")

    agent_role: AgentRole
    summary: str = Field(..., min_length=1)
    findings: list[AgentFinding] = Field(default_factory=list)
    model_used: str = Field(default="")
    deterministic_seed: int = Field(default=42)
    tokens_estimated: int = Field(default=0, ge=0)
    truncated: bool = Field(default=False)

    def sorted_findings(self) -> list[AgentFinding]:
        """Return findings in deterministic severity/file/line order."""
        return sorted(
            self.findings,
            key=lambda item: (
                SEVERITY_ORDER[item.severity],
                item.file_path,
                item.line_start,
                item.line_end,
                item.claim,
            ),
        )


class MultiAgentReviewResult(BaseModel):
    """Combined multi-agent review output aggregated across all active MACQAS agents."""

    model_config = ConfigDict(extra="ignore")

    summary: str = Field(..., min_length=1)
    agent_results: dict[AgentRole, AgentReviewResult] = Field(default_factory=dict)
    findings: list[AgentFinding] = Field(default_factory=list)
    model_used: str = Field(default="")
    deterministic_seed: int = Field(default=42)
    total_tokens_estimated: int = Field(default=0, ge=0)
    truncated: bool = Field(default=False)

    def sorted_findings(self) -> list[AgentFinding]:
        """Return combined findings in deterministic role/severity/file/line order."""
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

    def findings_by_role(self, role: AgentRole) -> list[AgentFinding]:
        """Return findings produced by a specific agent role in deterministic order."""
        return [item for item in self.sorted_findings() if item.agent_role == role]


class CrossExamStance(str, Enum):
    """Peer agent stance on another agent's claim during Round 2+ cross-examination."""

    CORROBORATE = "corroborate"
    REBUT = "rebut"
    ABSTAIN = "abstain"


class CrossExamResponseItem(BaseModel):
    """Structured cross-examination rebuttal, corroboration, or abstention referencing a claim_id."""

    model_config = ConfigDict(extra="ignore")

    claim_id: str = Field(..., min_length=1)
    stance: CrossExamStance
    adjusted_confidence: float = Field(..., ge=0.0, le=1.0)
    rationale: str = Field(..., min_length=3)
    counter_evidence: str = Field(default="")
    reviewer_role: AgentRole

    @field_validator("stance", mode="before")
    @classmethod
    def _normalize_stance(cls, value: object) -> object:
        return value.strip().lower() if isinstance(value, str) else value


class DebateRoundRecord(BaseModel):
    """Summary of one debate round (Round 1 independent analysis or Round 2+ cross-examination)."""

    round_number: int = Field(..., ge=1, le=3)
    new_claims: list[AgentFinding] = Field(default_factory=list)
    responses: list[CrossExamResponseItem] = Field(default_factory=list)
    max_confidence_shift: float = Field(default=0.0, ge=0.0)
    tokens_estimated: int = Field(default=0, ge=0)
    converged: bool = Field(default=False)
    convergence_reason: str = Field(default="")


class DebateTranscript(BaseModel):
    """Complete multi-round debate transcript capped at max 3 rounds (CR_07)."""

    rounds: list[DebateRoundRecord] = Field(default_factory=list)
    final_claims: list[AgentFinding] = Field(default_factory=list)
    all_responses: list[CrossExamResponseItem] = Field(default_factory=list)
    total_tokens_estimated: int = Field(default=0, ge=0)
    converged: bool = Field(default=False)
    convergence_reason: str = Field(default="")
    rounds_executed: int = Field(default=0, ge=0, le=3)


class SecurityFinding(BaseModel):
    """Single OWASP/CWE-grounded security finding (Iteration 1 compatible schema)."""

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

    @field_validator("severity", mode="before")
    @classmethod
    def _normalize_severity(cls, value: object) -> object:
        return value.strip().lower() if isinstance(value, str) else value

    def to_agent_finding(self) -> AgentFinding:
        """Convert to the unified Iteration 2 `AgentFinding` schema."""
        return AgentFinding(
            claim=self.finding,
            file_path=self.file,
            line_start=self.line_range.start,
            line_end=self.line_range.end,
            severity=self.severity,
            confidence=self.confidence,
            evidence=self.evidence,
            agent_role=AgentRole.SECURITY,
            remediation=self.remediation,
            cwe_id=self.cwe_id,
            owasp_category=self.owasp_category,
        )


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

    def to_agent_review_result(self) -> AgentReviewResult:
        """Convert to the unified Iteration 2 `AgentReviewResult` schema."""
        return AgentReviewResult(
            agent_role=AgentRole.SECURITY,
            summary=self.summary,
            findings=[item.to_agent_finding() for item in self.sorted_findings()],
            model_used=self.model_used,
            deterministic_seed=self.deterministic_seed,
            tokens_estimated=self.tokens_estimated,
            truncated=self.truncated,
        )
