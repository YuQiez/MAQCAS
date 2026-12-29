"""Consensus, clustering, weighted voting, persona, and routing configuration."""

from __future__ import annotations

from pydantic import BaseModel, Field, model_validator

from src.agents.clean_code_agent import CLEAN_CODE_AGENT_SYSTEM_PROMPT
from src.agents.performance_agent import PERFORMANCE_AGENT_SYSTEM_PROMPT
from src.agents.schemas import AgentRole
from src.agents.security_agent import SECURITY_AGENT_SYSTEM_PROMPT
from src.config.settings import MACQASSettings


def default_agent_personas() -> dict[AgentRole, str]:
    """Return static default system persona prompts adapted for each specialized agent."""
    return {
        AgentRole.SECURITY: SECURITY_AGENT_SYSTEM_PROMPT,
        AgentRole.PERFORMANCE: PERFORMANCE_AGENT_SYSTEM_PROMPT,
        AgentRole.CLEAN_CODE: CLEAN_CODE_AGENT_SYSTEM_PROMPT,
    }


class ConsensusConfig(BaseModel):
    """Runtime-configurable consensus, persona, and debate thresholds (no secrets — CR_06)."""

    consensus_threshold: float = Field(
        default=0.7,
        ge=0.0,
        le=1.0,
        description="Minimum weighted vote score required to accept a claim without arbitration.",
    )
    similarity_threshold: float = Field(
        default=0.8,
        ge=0.0,
        le=1.0,
        description="Minimum normalized description similarity required to cluster claims.",
    )
    auto_post_threshold: float = Field(
        default=0.8,
        ge=0.0,
        le=1.0,
        description="Consensus confidence threshold (>=) for auto-posting inline PR comments.",
    )
    human_review_threshold: float = Field(
        default=0.5,
        ge=0.0,
        le=1.0,
        description="Consensus confidence threshold (>=) for flagging human review (< is discarded).",
    )
    max_debate_rounds: int = Field(
        default=3,
        ge=1,
        le=3,
        description="Hard upper cap on debate rounds (max 3 to protect CR_07).",
    )
    convergence_confidence_delta: float = Field(
        default=0.1,
        ge=0.0,
        le=1.0,
        description="Maximum confidence shift below which cross-examination converges.",
    )
    borderline_margin: float = Field(
        default=0.3,
        ge=0.0,
        le=0.7,
        description="Band below consensus_threshold where split/borderline votes trigger MetaAgent.",
    )
    specialization_boost: float = Field(
        default=1.5,
        ge=1.0,
        le=5.0,
        description="Multiplier applied when a voter's specialty matches the claim's domain.",
    )
    agent_weights: dict[AgentRole, float] = Field(
        default_factory=lambda: {
            AgentRole.SECURITY: 1.2,
            AgentRole.PERFORMANCE: 1.0,
            AgentRole.CLEAN_CODE: 1.0,
        },
        description="Base voting weight per specialized agent role.",
    )
    agent_personas: dict[AgentRole, str] = Field(
        default_factory=default_agent_personas,
        description="Editable static system prompt personas per specialized agent.",
    )

    @model_validator(mode="after")
    def _validate_thresholds(self) -> ConsensusConfig:
        if self.human_review_threshold >= self.auto_post_threshold:
            raise ValueError(
                "human_review_threshold must be strictly less than auto_post_threshold."
            )
        for role, weight in self.agent_weights.items():
            if weight <= 0.0:
                raise ValueError(f"Agent weight for {role.value} must be positive.")
        for role, prompt in self.agent_personas.items():
            if not prompt or len(prompt.strip()) < 10:
                raise ValueError(
                    f"Agent persona prompt for {role.value} must be at least 10 characters."
                )
        return self

    @classmethod
    def from_settings(cls, settings: MACQASSettings) -> ConsensusConfig:
        """Build a `ConsensusConfig` initialized from application settings."""
        return cls(
            consensus_threshold=settings.consensus_threshold,
            similarity_threshold=settings.similarity_threshold,
            auto_post_threshold=settings.auto_post_threshold,
            human_review_threshold=settings.human_review_threshold,
            max_debate_rounds=settings.max_debate_rounds,
        )
