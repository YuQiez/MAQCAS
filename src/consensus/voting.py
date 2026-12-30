"""Confidence- and specialization-weighted voting over clustered claims."""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field

from src.agents.schemas import (
    AGENT_ROLE_ORDER,
    AgentRole,
    CrossExamResponseItem,
    CrossExamStance,
)
from src.consensus.clustering import ClaimCluster
from src.consensus.config import ConsensusConfig


class VoteOutcome(str, Enum):
    """Outcome of weighted peer voting before optional Meta-Agent arbitration."""

    ACCEPT = "accept"
    REJECT = "reject"
    SPLIT = "split"


class VoteRecord(BaseModel):
    """Single agent's weighted vote on a claim cluster."""

    voter_role: AgentRole
    stance: CrossExamStance
    confidence: float = Field(..., ge=0.0, le=1.0)
    specialization_weight: float = Field(..., gt=0.0)
    effective_weight: float = Field(..., ge=0.0)
    rationale: str = Field(default="")


class VotingDecision(BaseModel):
    """Aggregated weighted voting decision for a single claim cluster."""

    cluster_id: str
    votes: list[VoteRecord] = Field(default_factory=list)
    support_weight: float = Field(..., ge=0.0)
    oppose_weight: float = Field(..., ge=0.0)
    total_weight: float = Field(..., ge=0.0)
    weighted_score: float = Field(..., ge=0.0, le=1.0)
    mean_support_confidence: float = Field(..., ge=0.0, le=1.0)
    consensus_confidence: float = Field(..., ge=0.0, le=1.0)
    outcome: VoteOutcome
    needs_arbitration: bool = Field(default=False)
    rationale: str = Field(default="")


def compute_specialization_weight(
    voter_role: AgentRole,
    cluster: ClaimCluster,
    config: ConsensusConfig,
) -> float:
    """Compute base role weight × domain specialization relevance for a cluster."""
    base_weight = config.agent_weights.get(voter_role, 1.0)
    domain_role = cluster.canonical_claim.agent_role
    is_security_claim = bool(
        domain_role == AgentRole.SECURITY
        or cluster.canonical_claim.cwe_id
        or cluster.canonical_claim.owasp_category
    )
    if is_security_claim and voter_role == AgentRole.SECURITY:
        return round(base_weight * config.specialization_boost, 4)
    if voter_role == domain_role:
        return round(base_weight * config.specialization_boost, 4)
    return round(base_weight, 4)


def evaluate_cluster_votes(
    cluster: ClaimCluster,
    responses: list[CrossExamResponseItem],
    config: ConsensusConfig,
) -> VotingDecision:
    """Evaluate weighted votes across original claim authors and cross-examining peers."""
    cluster_claim_ids = set(cluster.claim_ids)

    # Track the latest stance per voter role (authors start with CORROBORATE).
    role_votes: dict[AgentRole, tuple[CrossExamStance, float, str]] = {}

    for claim in cluster.claims:
        existing = role_votes.get(claim.agent_role)
        if existing is None or claim.confidence > existing[1]:
            role_votes[claim.agent_role] = (
                CrossExamStance.CORROBORATE,
                claim.confidence,
                f"Originated claim ({claim.claim_id or 'primary'}): {claim.claim}",
            )

    # Apply cross-examination responses in chronological order so later rounds refine earlier ones.
    for resp in responses:
        if resp.claim_id not in cluster_claim_ids:
            continue
        role_votes[resp.reviewer_role] = (
            resp.stance,
            resp.adjusted_confidence,
            resp.rationale,
        )

    vote_records: list[VoteRecord] = []
    support_weight = 0.0
    oppose_weight = 0.0
    support_spec_sum = 0.0
    support_conf_weighted = 0.0

    for role in sorted(role_votes.keys(), key=lambda r: AGENT_ROLE_ORDER[r]):
        stance, confidence, rationale = role_votes[role]
        spec_weight = compute_specialization_weight(role, cluster, config)
        effective = 0.0 if stance == CrossExamStance.ABSTAIN else round(confidence * spec_weight, 4)

        vote_records.append(
            VoteRecord(
                voter_role=role,
                stance=stance,
                confidence=round(confidence, 4),
                specialization_weight=spec_weight,
                effective_weight=effective,
                rationale=rationale,
            )
        )

        if stance in (CrossExamStance.CORROBORATE, CrossExamStance.REFINE):
            support_weight += effective
            support_spec_sum += spec_weight
            support_conf_weighted += confidence * spec_weight
        elif stance == CrossExamStance.REBUT:
            oppose_weight += effective

    support_weight = round(support_weight, 4)
    oppose_weight = round(oppose_weight, 4)
    total_weight = round(support_weight + oppose_weight, 4)

    if total_weight <= 0.0:
        return VotingDecision(
            cluster_id=cluster.cluster_id,
            votes=vote_records,
            support_weight=0.0,
            oppose_weight=0.0,
            total_weight=0.0,
            weighted_score=0.0,
            mean_support_confidence=0.0,
            consensus_confidence=0.0,
            outcome=VoteOutcome.REJECT,
            needs_arbitration=False,
            rationale="All participating agents abstained; rejected.",
        )

    weighted_score = round(support_weight / total_weight, 4)
    mean_support_conf = (
        round(support_conf_weighted / support_spec_sum, 4) if support_spec_sum > 0.0 else 0.0
    )
    consensus_confidence = round(weighted_score * mean_support_conf, 4)

    reject_cutoff = max(0.0, round(config.consensus_threshold - config.borderline_margin, 4))
    has_opposition = oppose_weight > 0.0

    if weighted_score >= config.consensus_threshold:
        outcome = VoteOutcome.ACCEPT
        needs_arbitration = False
        summary_rationale = (
            f"Accepted via weighted vote ({weighted_score:.2f} >= {config.consensus_threshold:.2f}; "
            f"consensus confidence {consensus_confidence:.2f})."
        )
    elif has_opposition and weighted_score >= reject_cutoff:
        outcome = VoteOutcome.SPLIT
        needs_arbitration = True
        summary_rationale = (
            f"Split/borderline weighted vote ({weighted_score:.2f} in "
            f"[{reject_cutoff:.2f}, {config.consensus_threshold:.2f})); "
            "escalated to Meta-Agent arbitration."
        )
    else:
        outcome = VoteOutcome.REJECT
        needs_arbitration = False
        summary_rationale = (
            f"Rejected via weighted vote ({weighted_score:.2f} < {reject_cutoff:.2f})."
        )

    return VotingDecision(
        cluster_id=cluster.cluster_id,
        votes=vote_records,
        support_weight=support_weight,
        oppose_weight=oppose_weight,
        total_weight=total_weight,
        weighted_score=weighted_score,
        mean_support_confidence=mean_support_conf,
        consensus_confidence=consensus_confidence,
        outcome=outcome,
        needs_arbitration=needs_arbitration,
        rationale=summary_rationale,
    )
