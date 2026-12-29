"""Consensus engine coordinating clustering, weighted voting, Meta-Agent arbitration, and routing."""

from __future__ import annotations

from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field

from src.agents.schemas import (
    AGENT_ROLE_ORDER,
    SEVERITY_ORDER,
    AgentFinding,
    AgentRole,
    CrossExamResponseItem,
    CrossExamStance,
)
from src.consensus.clustering import SimilarityScorer, cluster_claims
from src.consensus.config import ConsensusConfig
from src.consensus.meta_agent import ArbitrationVerdict, MetaAgent
from src.consensus.voting import VoteOutcome, VotingDecision, evaluate_cluster_votes


class RoutingAction(str, Enum):
    """Confidence-based final routing tier for each consensus decision."""

    AUTO_POST_INLINE = "auto_post_inline"  # >= 0.8
    HUMAN_REVIEW = "human_review"          # 0.5 to < 0.8
    DISCARD = "discard"                    # < 0.5 or rejected


class ConsensusFinding(BaseModel):
    """Final adjudicated finding combining clustering, weighted voting, arbitration, and routing."""

    cluster_id: str
    finding: AgentFinding
    supporting_roles: list[AgentRole] = Field(default_factory=list)
    voting: VotingDecision
    arbitration: ArbitrationVerdict | None = None
    final_verdict: Literal["accept", "reject"]
    consensus_confidence: float = Field(..., ge=0.0, le=1.0)
    routing: RoutingAction
    rationale: str = Field(default="")


class ConsensusOutcome(BaseModel):
    """Aggregated consensus decisions partitioned by routing tier."""

    decisions: list[ConsensusFinding] = Field(default_factory=list)
    auto_post_findings: list[ConsensusFinding] = Field(default_factory=list)
    human_review_findings: list[ConsensusFinding] = Field(default_factory=list)
    discarded_findings: list[ConsensusFinding] = Field(default_factory=list)
    meta_arbitrations_triggered: int = Field(default=0, ge=0)
    total_arbitration_tokens: int = Field(default=0, ge=0)


def route_confidence(
    verdict: Literal["accept", "reject"],
    consensus_confidence: float,
    config: ConsensusConfig,
) -> RoutingAction:
    """Route a finding based on verdict and confidence cutoffs (>= 0.8, 0.5–<0.8, < 0.5)."""
    if verdict == "reject" or consensus_confidence < config.human_review_threshold:
        return RoutingAction.DISCARD
    if consensus_confidence >= config.auto_post_threshold:
        return RoutingAction.AUTO_POST_INLINE
    return RoutingAction.HUMAN_REVIEW


class ConsensusEngine:
    """Runs Claim Clustering -> Weighted Voting -> Conditional MetaAgent -> Confidence Routing."""

    def __init__(
        self,
        config: ConsensusConfig | None = None,
        meta_agent: MetaAgent | None = None,
        similarity_scorer: SimilarityScorer | None = None,
    ) -> None:
        self._config = config or ConsensusConfig()
        self._meta_agent = meta_agent
        self._similarity_scorer = similarity_scorer

    @property
    def config(self) -> ConsensusConfig:
        return self._config

    @config.setter
    def config(self, value: ConsensusConfig) -> None:
        self._config = value

    async def evaluate(
        self,
        claims: list[AgentFinding],
        responses: list[CrossExamResponseItem],
        remaining_token_budget: int | None = None,
    ) -> ConsensusOutcome:
        """Cluster claims, tally weighted votes, arbitrate splits, and route by confidence."""
        clusters = cluster_claims(
            claims=claims,
            similarity_threshold=self._config.similarity_threshold,
            scorer=self._similarity_scorer,
        )

        decisions: list[ConsensusFinding] = []
        auto_post: list[ConsensusFinding] = []
        human_review: list[ConsensusFinding] = []
        discarded: list[ConsensusFinding] = []
        meta_count = 0
        arbitration_tokens = 0
        budget_left = remaining_token_budget

        for cluster in clusters:
            voting = evaluate_cluster_votes(
                cluster=cluster,
                responses=responses,
                config=self._config,
            )

            arbitration: ArbitrationVerdict | None = None
            if voting.outcome == VoteOutcome.SPLIT and self._meta_agent is not None:
                arbitration = await self._meta_agent.arbitrate(
                    cluster=cluster,
                    voting=voting,
                    responses=responses,
                    remaining_token_budget=budget_left,
                )
                meta_count += 1
                arbitration_tokens += arbitration.tokens_estimated
                if budget_left is not None:
                    budget_left = max(0, budget_left - arbitration.tokens_estimated)

                final_verdict: Literal["accept", "reject"] = arbitration.verdict
                consensus_confidence = round(arbitration.final_confidence, 4)
                rationale = f"Meta-Agent arbitration ({arbitration.verdict}): {arbitration.rationale}"
            elif voting.outcome == VoteOutcome.ACCEPT:
                final_verdict = "accept"
                consensus_confidence = voting.consensus_confidence
                rationale = voting.rationale
            elif voting.outcome == VoteOutcome.SPLIT:
                # No Meta-Agent configured; conservatively treat split as human review if >= 0.5 else discard.
                final_verdict = (
                    "accept"
                    if voting.consensus_confidence >= self._config.human_review_threshold
                    else "reject"
                )
                consensus_confidence = voting.consensus_confidence
                rationale = voting.rationale
            else:
                final_verdict = "reject"
                consensus_confidence = voting.consensus_confidence
                rationale = voting.rationale

            routing = route_confidence(
                verdict=final_verdict,
                consensus_confidence=consensus_confidence,
                config=self._config,
            )
            supporting_roles = sorted(
                {
                    v.voter_role
                    for v in voting.votes
                    if v.stance == CrossExamStance.CORROBORATE
                },
                key=lambda r: AGENT_ROLE_ORDER[r],
            )

            decision = ConsensusFinding(
                cluster_id=cluster.cluster_id,
                finding=cluster.canonical_claim.model_copy(deep=True),
                supporting_roles=supporting_roles,
                voting=voting,
                arbitration=arbitration,
                final_verdict=final_verdict,
                consensus_confidence=consensus_confidence,
                routing=routing,
                rationale=rationale,
            )
            decisions.append(decision)

            if routing == RoutingAction.AUTO_POST_INLINE:
                auto_post.append(decision)
            elif routing == RoutingAction.HUMAN_REVIEW:
                human_review.append(decision)
            else:
                discarded.append(decision)

        sort_key = lambda item: (
            SEVERITY_ORDER[item.finding.severity],
            -item.consensus_confidence,
            item.finding.file_path,
            item.finding.line_start,
            item.cluster_id,
        )
        decisions.sort(key=sort_key)
        auto_post.sort(key=sort_key)
        human_review.sort(key=sort_key)
        discarded.sort(key=sort_key)

        return ConsensusOutcome(
            decisions=decisions,
            auto_post_findings=auto_post,
            human_review_findings=human_review,
            discarded_findings=discarded,
            meta_arbitrations_triggered=meta_count,
            total_arbitration_tokens=arbitration_tokens,
        )
