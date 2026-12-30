"""Structured Pydantic v2 output schemas for all MACQAS agents."""

from __future__ import annotations

import json
import re
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

_FENCED_JSON_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)
_TRAILING_COMMA_RE = re.compile(r",\s*([}\]])")
_JSON_KEY_PREFIX_RE = re.compile(r'"[A-Za-z_][A-Za-z0-9_-]*"\s*:\s*')

_PREFERRED_TEXT_KEYS = (
    "final_comment",
    "summary",
    "comment",
    "message",
    "rationale",
    "overview",
    "description",
    "text",
    "takeaway",
)
_PREFERRED_POINTS_KEYS = (
    "key_points",
    "points",
    "key_highlights",
    "highlights",
    "bullets",
    "notes",
    "issues",
    "findings",
)


def _try_decode_json_value(text: str) -> object | None:
    """Try decoding a JSON object/array from a string (including ```json fenced blocks)."""
    stripped = text.strip()
    if not stripped:
        return None

    fenced = _FENCED_JSON_RE.search(stripped)
    candidate = fenced.group(1).strip() if fenced else stripped

    if not candidate or candidate[0] not in "{[":
        # Check if prose wraps an inline JSON object/array with JSON keys.
        if _JSON_KEY_PREFIX_RE.search(candidate):
            brace = candidate.find("{")
            bracket = candidate.find("[")
            starts = [idx for idx in (brace, bracket) if idx != -1]
            if starts:
                candidate = candidate[min(starts) :].strip()
            else:
                return None
        else:
            return None

    decoder = json.JSONDecoder(strict=False)
    for variant in (candidate, _TRAILING_COMMA_RE.sub(r"\1", candidate)):
        try:
            return json.loads(variant, strict=False)
        except json.JSONDecodeError:
            try:
                obj, _ = decoder.raw_decode(variant, 0)
                if isinstance(obj, (dict, list)):
                    return obj
            except json.JSONDecodeError:
                pass
    return None


def _strip_json_syntax(text: str) -> str:
    """Remove leftover JSON punctuation, key labels, and markdown code fences from prose."""
    cleaned = _FENCED_JSON_RE.sub(r"\1", text)
    cleaned = cleaned.replace("```json", "").replace("```", "")
    cleaned = _JSON_KEY_PREFIX_RE.sub("", cleaned)
    cleaned = re.sub(r"[{}\[\]]+", " ", cleaned)
    cleaned = re.sub(r'(?:^|\s)"([^"]+)"(?=\s|[,;.]|$)', r" \1", cleaned)
    cleaned = cleaned.replace('\\"', '"').replace("\\n", " ")
    cleaned = re.sub(r"\s*,\s*", "; ", cleaned) if '",' in text else cleaned
    cleaned = " ".join(cleaned.split()).strip(" \"'`,;:")
    return cleaned


def extract_human_points(value: object, max_points: int = 4) -> list[str]:
    """Extract 0..max_points clean, plain-text bullet points from dicts, lists, or JSON strings."""
    if value is None:
        return []

    if isinstance(value, str):
        decoded = _try_decode_json_value(value)
        if decoded is not None:
            return extract_human_points(decoded, max_points=max_points)
        stripped = value.strip()
        if not stripped:
            return []
        if stripped[0] in "{[" or "```" in stripped or _JSON_KEY_PREFIX_RE.search(stripped):
            cleaned = _strip_json_syntax(stripped)
            raw_parts = [p.strip(" -•*\"';,") for p in re.split(r"[;\n]+", cleaned) if p.strip(" -•*\"';,")]
            return _dedupe_points(raw_parts, max_points)
        lines = [ln.strip(" -•*\t") for ln in stripped.splitlines() if ln.strip(" -•*\t")]
        if len(lines) > 1:
            return _dedupe_points(lines, max_points)
        return _dedupe_points([stripped], max_points)

    if isinstance(value, dict):
        collected: list[str] = []
        for key in _PREFERRED_POINTS_KEYS:
            if key in value and value[key]:
                collected.extend(extract_human_points(value[key], max_points=max_points))
        if collected:
            return _dedupe_points(collected, max_points)
        # Fallback: extract readable text from preferred keys or non-empty scalar/list values.
        for key in _PREFERRED_TEXT_KEYS:
            if key in value and value[key]:
                txt = extract_human_text(value[key])
                if txt:
                    collected.append(txt)
        if not collected:
            for k, v in value.items():
                if k in ("agent", "stance", "confidence", "issues_raised", "severity", "line_start", "line_end"):
                    continue
                txt = extract_human_text(v)
                if txt:
                    label = k.replace("_", " ").strip().capitalize()
                    collected.append(f"{label}: {txt}" if k == "files_modified" else txt)
        return _dedupe_points(collected, max_points)

    if isinstance(value, (list, tuple)):
        collected = []
        for item in value:
            if isinstance(item, (dict, list, tuple)):
                txt = extract_human_text(item)
                if txt:
                    collected.append(txt)
            else:
                txt = extract_human_text(item)
                if txt:
                    collected.append(txt)
        return _dedupe_points(collected, max_points)

    txt = extract_human_text(str(value))
    return [txt] if txt else []


def _dedupe_points(items: list[str], max_points: int) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for raw in items:
        clean = _strip_json_syntax(raw) if (raw and (raw[0] in "{[" or "```" in raw or _JSON_KEY_PREFIX_RE.search(raw))) else " ".join(raw.split()).strip(" \"'`,;")
        if not clean:
            continue
        key = clean.lower()
        if key in seen:
            continue
        seen.add(key)
        result.append(clean)
        if len(result) >= max_points:
            break
    return result


def extract_human_text(
    value: object,
    default: str = "",
    strip_braces: bool = True,
) -> str:
    """Extract clean human-readable prose from strings, dicts, lists, or JSON/fenced blocks."""
    if value is None:
        return default

    if isinstance(value, str):
        decoded = _try_decode_json_value(value)
        if decoded is not None:
            extracted = extract_human_text(decoded, default=default, strip_braces=strip_braces)
            return extracted or default
        stripped = value.strip()
        if not stripped:
            return default
        if stripped[0] in "{[" or "```" in stripped or _JSON_KEY_PREFIX_RE.search(stripped):
            cleaned = _strip_json_syntax(stripped)
            return cleaned if cleaned else default
        if strip_braces:
            stripped = stripped.replace("```json", "").replace("```", "").replace("{", "").replace("}", "")
            stripped = " ".join(stripped.split()).strip()
        return stripped if stripped else default

    if isinstance(value, dict):
        for key in _PREFERRED_TEXT_KEYS:
            candidate = value.get(key)
            if candidate:
                extracted = extract_human_text(candidate, strip_braces=strip_braces)
                if extracted:
                    return extracted
        parts: list[str] = []
        for k, v in value.items():
            if k in ("agent", "stance", "confidence", "issues_raised"):
                continue
            if k in _PREFERRED_POINTS_KEYS:
                pts = extract_human_points(v, max_points=3)
                if pts:
                    parts.append("; ".join(pts))
                continue
            txt = extract_human_text(v, strip_braces=strip_braces)
            if txt:
                parts.append(f"{k.replace('_', ' ')}: {txt}" if k == "files_modified" else txt)
        joined = "; ".join(parts).strip()
        return joined if joined else default

    if isinstance(value, (list, tuple)):
        parts = [extract_human_text(item, strip_braces=strip_braces) for item in value]
        joined = "; ".join(p for p in parts if p).strip()
        return joined if joined else default

    text = str(value).strip()
    return text if text else default


def coerce_text_field(value: object, default: str = "") -> str:
    """Safely coerce LLM text fields (even if a local model nests a dict/list/JSON) into a clean string."""
    return extract_human_text(value, default=default, strip_braces=False)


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

    @field_validator("claim", "evidence", "remediation", mode="before")
    @classmethod
    def _coerce_strings(cls, value: object) -> str:
        return coerce_text_field(value)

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

    @field_validator("summary", mode="before")
    @classmethod
    def _coerce_summary(cls, value: object) -> str:
        return coerce_text_field(value, default="Review completed.")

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

    @field_validator("summary", mode="before")
    @classmethod
    def _coerce_summary(cls, value: object) -> str:
        return coerce_text_field(value, default="Review completed.")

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
    REFINE = "refine"
    ABSTAIN = "abstain"


class CrossExamResponseItem(BaseModel):
    """Structured cross-examination rebuttal, corroboration, refinement, or abstention."""

    model_config = ConfigDict(extra="ignore")

    claim_id: str = Field(..., min_length=1)
    stance: CrossExamStance
    adjusted_confidence: float = Field(..., ge=0.0, le=1.0)
    confidence_delta: float = Field(default=0.0)
    rationale: str = Field(..., min_length=3)
    counter_evidence: str = Field(default="")
    reviewer_role: AgentRole
    target_agent: AgentRole | None = None

    @field_validator("stance", mode="before")
    @classmethod
    def _normalize_stance(cls, value: object) -> object:
        return value.strip().lower() if isinstance(value, str) else value

    @field_validator("rationale", "counter_evidence", mode="before")
    @classmethod
    def _coerce_strings(cls, value: object) -> str:
        return coerce_text_field(value)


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

    @field_validator("finding", "evidence", "remediation", mode="before")
    @classmethod
    def _coerce_strings(cls, value: object) -> str:
        return coerce_text_field(value)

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

    @field_validator("summary", mode="before")
    @classmethod
    def _coerce_summary(cls, value: object) -> str:
        return coerce_text_field(value, default="Security review completed.")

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
