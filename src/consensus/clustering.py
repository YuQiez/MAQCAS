"""Claim clustering by file/line location and injectable description similarity (>= 0.8)."""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Protocol, runtime_checkable

from pydantic import BaseModel, Field

from src.agents.schemas import AGENT_ROLE_ORDER, SEVERITY_ORDER, AgentFinding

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


@runtime_checkable
class SimilarityScorer(Protocol):
    """Injectable similarity scorer returning normalized similarity in [0.0, 1.0]."""

    def score(self, text_a: str, text_b: str) -> float:
        """Compute normalized semantic/lexical similarity between two claim descriptions."""
        ...


class TokenSimilarityScorer:
    """Fast, deterministic offline similarity scorer using normalized token Jaccard + SequenceMatcher."""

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
    """Deterministically choose the canonical representative claim for a cluster."""
    return min(
        claims,
        key=lambda item: (
            SEVERITY_ORDER[item.severity],
            -item.confidence,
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
        clusters.append(
            ClaimCluster(
                cluster_id=f"cluster-{idx}",
                canonical_claim=canonical,
                claims=bucket,
                file_path=canonical.file_path.lstrip("./"),
                line_start=min(c.line_start for c in bucket),
                line_end=max(c.line_end for c in bucket),
                claim_ids=[c.claim_id for c in bucket if c.claim_id],
            )
        )

    return clusters
