"""Deterministic Meta-Agent tie-breaker for split or borderline consensus votes."""

from __future__ import annotations

import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from src.agents.base import extract_json_text
from src.agents.llm_client import DeterministicLLMClient, DeterministicLLMRequest
from src.agents.schemas import CrossExamResponseItem
from src.config.settings import MACQASSettings
from src.consensus.clustering import ClaimCluster
from src.consensus.voting import VotingDecision
from src.parser.diff_parser import estimate_tokens

META_AGENT_SYSTEM_PROMPT = """\
You are the MACQAS Meta-Agent Arbitrator, a deterministic final adjudicator resolving split or borderline multi-agent code review votes.

Rules:
1. Carefully weigh the clustered claim(s), supporting arguments, peer rebuttals, counter-evidence, and weighted confidence scores.
2. Prefer concrete diff evidence over speculation; reject false positives when counter-evidence disproves the claim.
3. Issue a binding `verdict` of either `"accept"` or `"reject"`, a calibrated `final_confidence` in `[0.0, 1.0]`, and a concise, non-PII `rationale` (1-2 sentences).
4. Output ONLY a single valid JSON object matching:
{
  "verdict": "accept|reject",
  "final_confidence": 0.85,
  "rationale": "Concise technical justification for the binding verdict."
}
"""


class ArbitrationVerdict(BaseModel):
    """Binding tie-breaking decision issued by the deterministic Meta-Agent."""

    model_config = ConfigDict(extra="ignore")

    cluster_id: str
    verdict: Literal["accept", "reject"]
    final_confidence: float = Field(..., ge=0.0, le=1.0)
    rationale: str = Field(..., min_length=3)
    tokens_estimated: int = Field(default=0, ge=0)


class MetaAgent:
    """Deterministic tie-breaking arbitrator invoked only on split/borderline votes."""

    def __init__(
        self,
        llm_client: DeterministicLLMClient,
        settings: MACQASSettings,
    ) -> None:
        self._llm_client = llm_client
        self._settings = settings

    @property
    def system_prompt(self) -> str:
        return META_AGENT_SYSTEM_PROMPT

    def build_arbitration_prompt(
        self,
        cluster: ClaimCluster,
        voting: VotingDecision,
        responses: list[CrossExamResponseItem],
    ) -> str:
        """Build a concise, deterministic arbitration dossier for a split claim cluster."""
        cluster_ids = set(cluster.claim_ids)
        relevant_responses = [
            {
                "claim_id": r.claim_id,
                "reviewer_role": r.reviewer_role.value,
                "stance": r.stance.value,
                "adjusted_confidence": r.adjusted_confidence,
                "rationale": r.rationale,
                "counter_evidence": r.counter_evidence,
            }
            for r in responses
            if r.claim_id in cluster_ids
        ]
        claims_summary = [
            {
                "claim_id": c.claim_id,
                "agent_role": c.agent_role.value,
                "file_path": c.file_path,
                "line_start": c.line_start,
                "line_end": c.line_end,
                "severity": c.severity.value,
                "confidence": c.confidence,
                "claim": c.claim,
                "evidence": c.evidence,
            }
            for c in cluster.claims
        ]
        vote_summary = {
            "support_weight": voting.support_weight,
            "oppose_weight": voting.oppose_weight,
            "weighted_score": voting.weighted_score,
            "votes": [v.model_dump(mode="json") for v in voting.votes],
        }
        return (
            f"Cluster ID: {cluster.cluster_id}\n"
            f"Location: {cluster.file_path}:L{cluster.line_start}-L{cluster.line_end}\n\n"
            f"Clustered Claims:\n{json.dumps(claims_summary, indent=2)}\n\n"
            f"Peer Cross-Examination Responses:\n{json.dumps(relevant_responses, indent=2)}\n\n"
            f"Weighted Vote Breakdown:\n{json.dumps(vote_summary, indent=2)}"
        )

    async def arbitrate(
        self,
        cluster: ClaimCluster,
        voting: VotingDecision,
        responses: list[CrossExamResponseItem],
        remaining_token_budget: int | None = None,
    ) -> ArbitrationVerdict:
        """Invoke the deterministic LLM to issue a binding accept/reject verdict."""
        user_prompt = self.build_arbitration_prompt(
            cluster=cluster,
            voting=voting,
            responses=responses,
        )
        max_out = min(1024, self._settings.llm_max_output_tokens)
        estimated_tokens = (
            estimate_tokens(self.system_prompt) + estimate_tokens(user_prompt) + max_out
        )
        cap = (
            min(remaining_token_budget, self._settings.token_budget)
            if remaining_token_budget is not None
            else self._settings.token_budget
        )
        if estimated_tokens > cap:
            raise ValueError(
                f"MetaAgent arbitration tokens ({estimated_tokens}) exceed remaining "
                f"token budget ({cap})."
            )

        request = DeterministicLLMRequest(
            system_prompt=self.system_prompt,
            user_prompt=user_prompt,
            model=self._settings.llm_model,
            temperature=self._settings.llm_temperature,
            top_p=self._settings.llm_top_p,
            do_sample=self._settings.llm_do_sample,
            seed=self._settings.llm_seed,
            max_output_tokens=max_out,
        )
        response = await self._llm_client.complete_json(request)

        try:
            parsed = json.loads(extract_json_text(response.content))
        except json.JSONDecodeError as exc:
            raise ValueError("MetaAgent received non-JSON output from LLM.") from exc

        if not isinstance(parsed, dict):
            raise ValueError("MetaAgent expected a JSON object from LLM.")

        tokens_used = response.total_tokens if response.total_tokens > 0 else estimated_tokens
        return ArbitrationVerdict(
            cluster_id=cluster.cluster_id,
            verdict=parsed.get("verdict"),
            final_confidence=parsed.get("final_confidence"),
            rationale=str(parsed.get("rationale") or "").strip(),
            tokens_estimated=tokens_used,
        )
