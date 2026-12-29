"""Consensus, clustering, weighted voting, Meta-Agent arbitration, and audit trail package."""

from src.consensus.audit import (
    AuditArbitrationSummary,
    AuditClusterDecision,
    AuditDebateRound,
    AuditRebuttalSummary,
    AuditStore,
    AuditVoteSummary,
    ConsensusAuditRecord,
    ObservabilityMetrics,
    WebhookActivityEvent,
    build_consensus_audit_record,
    scrub_diff_and_pii,
)
from src.consensus.clustering import (
    ClaimCluster,
    SimilarityScorer,
    TokenSimilarityScorer,
    cluster_claims,
)
from src.consensus.config import ConsensusConfig
from src.consensus.engine import (
    ConsensusEngine,
    ConsensusFinding,
    ConsensusOutcome,
    RoutingAction,
    route_confidence,
)
from src.consensus.meta_agent import (
    META_AGENT_SYSTEM_PROMPT,
    ArbitrationVerdict,
    MetaAgent,
)
from src.consensus.voting import (
    VoteOutcome,
    VoteRecord,
    VotingDecision,
    compute_specialization_weight,
    evaluate_cluster_votes,
)

__all__ = [
    "ArbitrationVerdict",
    "AuditArbitrationSummary",
    "AuditClusterDecision",
    "AuditDebateRound",
    "AuditRebuttalSummary",
    "AuditStore",
    "AuditVoteSummary",
    "ClaimCluster",
    "ConsensusAuditRecord",
    "ConsensusConfig",
    "ConsensusEngine",
    "ConsensusFinding",
    "ConsensusOutcome",
    "META_AGENT_SYSTEM_PROMPT",
    "MetaAgent",
    "ObservabilityMetrics",
    "RoutingAction",
    "SimilarityScorer",
    "TokenSimilarityScorer",
    "VoteOutcome",
    "VoteRecord",
    "VotingDecision",
    "WebhookActivityEvent",
    "build_consensus_audit_record",
    "cluster_claims",
    "compute_specialization_weight",
    "evaluate_cluster_votes",
    "route_confidence",
    "scrub_diff_and_pii",
]
