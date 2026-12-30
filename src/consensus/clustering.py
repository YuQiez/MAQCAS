"""Claim clustering by file/line location and injectable description similarity (>= 0.8)."""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Protocol, runtime_checkable

from pydantic import BaseModel, Field

from src.agents.schemas import AGENT_ROLE_ORDER, SEVERITY_ORDER, AgentFinding, AgentRole

TOKEN_RE = re.compile(r"[a-z0-9_]+")
STOP_WORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "at",
        "by",
        "for",
        "from",
        "in",
        "is",
        "of",
        "on",
        "or",
        "the",
        "to",
        "via",
        "with",
    }
)

# Canonical defect concept families for cross-agent semantic deduplication (offline, deterministic).
_CONCEPT_PATTERNS: list[tuple[str, AgentRole, re.Pattern[str]]] = [
    ("sql_injection", AgentRole.SECURITY, re.compile(r"sql\s+inject|cwe-89|interpolat\w*.*(?:sql|query)|f-string.*(?:sql|query)", re.I)),
    ("command_injection", AgentRole.SECURITY, re.compile(r"command\s+inject|cwe-78|shell\s*=\s*true|os\.system|subprocess.*shell", re.I)),
    ("path_traversal", AgentRole.SECURITY, re.compile(r"path\s+travers|directory\s+travers|cwe-22|os\.path\.basename|arbitrary\s+file", re.I)),
    ("unsafe_deserialization", AgentRole.SECURITY, re.compile(r"pickle\.load|deserializ|cwe-502|yaml\.load", re.I)),
    ("hardcoded_secret", AgentRole.SECURITY, re.compile(r"hardcoded.*(?:secret|token|key|cred|password)|cwe-798", re.I)),
    ("weak_crypto_hash", AgentRole.SECURITY, re.compile(r"\bmd5\b|\bsha1\b|weak\s+(?:crypto|hash)|cwe-328|without\s+salt", re.I)),
    ("unbounded_fetchall", AgentRole.PERFORMANCE, re.compile(r"fetchall|limit\s+\d+|limit\s+clause|unbounded.*(?:rows|memory|query)|loads?\s+all\s+rows", re.I)),
    ("quadratic_string_concat", AgentRole.PERFORMANCE, re.compile(r"string\s+concat|output\s*\+=|concat\w*.*loop", re.I)),
    ("quadratic_lookup", AgentRole.PERFORMANCE, re.compile(r"o\(n\^?2\)|o\(n\*m\)|linear\s+(?:search|scan|membership)|existing_set|membership\s+check", re.I)),
    ("n_plus_one_query", AgentRole.PERFORMANCE, re.compile(r"n\+1|select\s+count.*loop|quer(?:y|ies)\s+(?:executed\s+)?(?:per|inside)\s+.*loop", re.I)),
    ("blocking_async_io", AgentRole.PERFORMANCE, re.compile(r"time\.sleep|blocking\s+(?:i/o|call|sleep).*async|event\s+loop", re.I)),
    ("bare_except", AgentRole.CLEAN_CODE, re.compile(r"bare\s+except|e722|swallow\w*\s+all\s+exception|catches?\s+all\s+exception", re.I)),
    ("mutable_default", AgentRole.CLEAN_CODE, re.compile(r"mutable\s+(?:default|list)|default\s+(?:argument|parameter).*\[\]", re.I)),
    ("string_identity_is", AgentRole.CLEAN_CODE, re.compile(r"identity\s+comparison|'is'\s+instead\s+of\s+'=='|\bis\b.*string\s+literal", re.I)),
    ("deep_nesting", AgentRole.CLEAN_CODE, re.compile(r"deep(?:ly)?\s+nest|nesting\s+depth|guard\s+clause", re.I)),
]


def _detect_defect_concept(text: str) -> tuple[str, AgentRole] | None:
    """Map a claim description to a canonical defect family and its owning specialist role."""
    for concept_id, specialist_role, pattern in _CONCEPT_PATTERNS:
        if pattern.search(text):
            return concept_id, specialist_role
    return None


@runtime_checkable
class SimilarityScorer(Protocol):
    """Injectable similarity scorer returning normalized similarity in [0.0, 1.0]."""

    def score(self, text_a: str, text_b: str) -> float:
        """Compute normalized semantic/lexical similarity between two claim descriptions."""
        ...


class TokenSimilarityScorer:
    """Fast, deterministic offline similarity scorer combining concept alignment, Jaccard & SequenceMatcher."""

    @staticmethod
    def _normalize(text: str) -> tuple[str, set[str]]:
        tokens = [tok for tok in TOKEN_RE.findall(text.lower()) if tok not in STOP_WORDS]
        if not tokens:
            tokens = TOKEN_RE.findall(text.lower())
        return " ".join(tokens), set(tokens)

    def score(self, text_a: str, text_b: str) -> float:
        norm_a, set_a = self._normalize(text_a)
        norm_b, set_b = self._normalize(text_b)
        if not norm_a and not norm_b:
            return 1.0
        if not norm_a or not norm_b:
            return 0.0
        if norm_a == norm_b:
            return 1.0

        concept_a = _detect_defect_concept(text_a)
        concept_b = _detect_defect_concept(text_b)
        if concept_a is not None and concept_b is not None and concept_a[0] == concept_b[0]:
            return 0.92

        union = set_a | set_b
        jaccard = len(set_a & set_b) / len(union) if union else 0.0
        seq_ratio = SequenceMatcher(None, norm_a, norm_b).ratio()
        return round(max(jaccard, seq_ratio), 4)


class ClaimCluster(BaseModel):
    """Group of duplicate/overlapping peer claims referring to the same defect."""

    cluster_id: str
    canonical_claim: AgentFinding
    claims: list[AgentFinding] = Field(default_factory=list)
    file_path: str
    line_start: int = Field(..., ge=1)
    line_end: int = Field(..., ge=1)
    claim_ids: list[str] = Field(default_factory=list)


def _same_location(
    claim_a: AgentFinding,
    claim_b: AgentFinding,
    line_proximity: int = 2,
) -> bool:
    """Check whether two claims target the same file and overlapping/nearby line range."""
    if claim_a.file_path.lstrip("./") != claim_b.file_path.lstrip("./"):
        return False
    return not (
        claim_a.line_end + line_proximity < claim_b.line_start
        or claim_b.line_end + line_proximity < claim_a.line_start
    )


def _select_canonical_claim(claims: list[AgentFinding]) -> AgentFinding:
    """Choose the tightest, highest-confidence domain-specialist claim for a cluster."""
    preferred_role: AgentRole | None = None
    for c in claims:
        if c.cwe_id or c.owasp_category:
            preferred_role = AgentRole.SECURITY
            break
    if preferred_role is None:
        for c in claims:
            detected = _detect_defect_concept(c.claim)
            if detected is not None:
                preferred_role = detected[1]
                break

    return min(
        claims,
        key=lambda item: (
            0 if (preferred_role is not None and item.agent_role == preferred_role) else 1,
            -round(item.confidence, 3),
            item.line_end - item.line_start,
            SEVERITY_ORDER[item.severity],
            AGENT_ROLE_ORDER[item.agent_role],
            item.line_start,
            item.claim_id,
            item.claim,
        ),
    )


def cluster_claims(
    claims: list[AgentFinding],
    similarity_threshold: float = 0.8,
    line_proximity: int = 2,
    scorer: SimilarityScorer | None = None,
) -> list[ClaimCluster]:
    """Group claims sharing the same file/line region and similarity >= `similarity_threshold`."""
    active_scorer = scorer or TokenSimilarityScorer()
    ordered_claims = sorted(
        claims,
        key=lambda item: (
            item.file_path.lstrip("./"),
            item.line_start,
            item.line_end,
            SEVERITY_ORDER[item.severity],
            AGENT_ROLE_ORDER[item.agent_role],
            item.claim_id,
            item.claim,
        ),
    )

    grouped: list[list[AgentFinding]] = []
    for candidate in ordered_claims:
        placed = False
        for bucket in grouped:
            if any(
                _same_location(candidate, existing, line_proximity=line_proximity)
                and active_scorer.score(candidate.claim, existing.claim) >= similarity_threshold
                for existing in bucket
            ):
                bucket.append(candidate)
                placed = True
                break
        if not placed:
            grouped.append([candidate])

    clusters: list[ClaimCluster] = []
    for idx, bucket in enumerate(grouped, start=1):
        canonical = _select_canonical_claim(bucket)
        # Preserve the specialist's exact tightest line span instead of blindly widening [min, max].
        clusters.append(
            ClaimCluster(
                cluster_id=f"cluster-{idx}",
                canonical_claim=canonical,
                claims=bucket,
                file_path=canonical.file_path.lstrip("./"),
                line_start=canonical.line_start,
                line_end=canonical.line_end,
                claim_ids=[c.claim_id for c in bucket if c.claim_id],
            )
        )

    return clusters
