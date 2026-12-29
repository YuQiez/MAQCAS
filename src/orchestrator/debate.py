"""Multi-agent debate engine implementing Round 1 independent analysis and Round 2+ cross-examination."""

from __future__ import annotations

import asyncio
from typing import Any

from src.agents.base import BaseAgent
from src.agents.schemas import (
    AGENT_ROLE_ORDER,
    SEVERITY_ORDER,
    AgentFinding,
    AgentReviewResult,
    AgentRole,
    CrossExamResponseItem,
    CrossExamStance,
    DebateRoundRecord,
    DebateTranscript,
)
from src.config.settings import MAX_TOKEN_BUDGET_CAP
from src.parser.diff_parser import estimate_tokens
from src.parser.models import ParsedPRContext

HARD_MAX_DEBATE_ROUNDS = 3


class DebateEngine:
    """Orchestrates bounded multi-round debate with convergence checks and CR_07 budget enforcement."""

    def __init__(
        self,
        max_rounds: int = HARD_MAX_DEBATE_ROUNDS,
        confidence_shift_threshold: float = 0.1,
        token_budget: int = MAX_TOKEN_BUDGET_CAP,
        meta_agent_reserve_tokens: int = 6_000,
    ) -> None:
        if max_rounds < 1 or max_rounds > HARD_MAX_DEBATE_ROUNDS:
            raise ValueError(f"max_rounds must be between 1 and {HARD_MAX_DEBATE_ROUNDS}.")
        self._max_rounds = max_rounds
        self._confidence_shift_threshold = confidence_shift_threshold
        self._token_budget = min(token_budget, MAX_TOKEN_BUDGET_CAP)
        self._meta_agent_reserve_tokens = max(0, meta_agent_reserve_tokens)

    @property
    def max_rounds(self) -> int:
        return self._max_rounds

    @property
    def confidence_shift_threshold(self) -> float:
        return self._confidence_shift_threshold

    async def run_debate(
        self,
        agents: list[BaseAgent[Any]],
        context: ParsedPRContext,
    ) -> tuple[dict[AgentRole, AgentReviewResult], DebateTranscript]:
        """Execute Round 1 independent analysis followed by Round 2+ cross-examination."""
        if not agents:
            empty_transcript = DebateTranscript(
                rounds=[],
                final_claims=[],
                all_responses=[],
                total_tokens_estimated=0,
                converged=True,
                convergence_reason="No active agents configured.",
                rounds_executed=0,
            )
            return {}, empty_transcript

        usable_budget = max(1_000, self._token_budget - self._meta_agent_reserve_tokens)
        per_agent_round1_cap = max(1_000, usable_budget // max(1, len(agents)))

        # --- Round 1: Independent Analysis ---
        round1_results = await asyncio.gather(
            *(
                agent.analyze_as_agent_result(
                    context=context,
                    token_budget_override=min(per_agent_round1_cap, self._token_budget),
                )
                for agent in agents
            )
        )

        agent_results_map: dict[AgentRole, AgentReviewResult] = {}
        all_claims: list[AgentFinding] = []
        round1_tokens = 0
        for res in round1_results:
            agent_results_map[res.agent_role] = res
            round1_tokens += res.tokens_estimated
            all_claims.extend(res.findings)

        # Deterministically sort and assign canonical claim IDs.
        all_claims = self._sort_claims(all_claims)
        next_claim_seq = 1
        for claim in all_claims:
            claim.claim_id = f"claim-{next_claim_seq}"
            next_claim_seq += 1

        # Keep agent_results_map findings synchronized with assigned claim_ids.
        for role, res in agent_results_map.items():
            res.findings = [c for c in all_claims if c.agent_role == role]

        total_tokens_used = round1_tokens
        rounds: list[DebateRoundRecord] = []

        if not all_claims:
            rounds.append(
                DebateRoundRecord(
                    round_number=1,
                    new_claims=[],
                    responses=[],
                    max_confidence_shift=0.0,
                    tokens_estimated=round1_tokens,
                    converged=True,
                    convergence_reason="No claims raised in Round 1.",
                )
            )
            transcript = DebateTranscript(
                rounds=rounds,
                final_claims=[],
                all_responses=[],
                total_tokens_estimated=total_tokens_used,
                converged=True,
                convergence_reason="No claims raised in Round 1.",
                rounds_executed=1,
            )
            return agent_results_map, transcript

        if self._max_rounds == 1 or len(agents) < 2:
            reason = (
                "Single-round debate configured."
                if self._max_rounds == 1
                else "Single agent active; cross-examination skipped."
            )
            rounds.append(
                DebateRoundRecord(
                    round_number=1,
                    new_claims=[c.model_copy(deep=True) for c in all_claims],
                    responses=[],
                    max_confidence_shift=0.0,
                    tokens_estimated=round1_tokens,
                    converged=True,
                    convergence_reason=reason,
                )
            )
            transcript = DebateTranscript(
                rounds=rounds,
                final_claims=all_claims,
                all_responses=[],
                total_tokens_estimated=total_tokens_used,
                converged=True,
                convergence_reason=reason,
                rounds_executed=1,
            )
            return agent_results_map, transcript

        rounds.append(
            DebateRoundRecord(
                round_number=1,
                new_claims=[c.model_copy(deep=True) for c in all_claims],
                responses=[],
                max_confidence_shift=0.0,
                tokens_estimated=round1_tokens,
                converged=False,
                convergence_reason="",
            )
        )

        # Track per-(claim_id, reviewer_role) baseline confidence for shift computation.
        baseline_confidence: dict[str, float] = {
            c.claim_id: c.confidence for c in all_claims
        }
        prior_reviewer_confidence: dict[tuple[str, AgentRole], float] = {}
        all_responses: list[CrossExamResponseItem] = []
        converged = False
        convergence_reason = ""

        # --- Round 2..max_rounds: Cross-Examination ---
        for round_num in range(2, self._max_rounds + 1):
            remaining_tokens = usable_budget - total_tokens_used
            active_cross_examiners: list[tuple[BaseAgent[Any], list[AgentFinding]]] = []
            for agent in agents:
                peer_claims = [c for c in all_claims if c.agent_role != agent.agent_role]
                if peer_claims:
                    active_cross_examiners.append((agent, peer_claims))

            if not active_cross_examiners:
                converged = True
                convergence_reason = "No peer claims available for cross-examination."
                break

            # Protect CR_07: ensure estimated tokens across all agents for this round fit remaining budget.
            estimated_round_need = 0
            for agent, peer_claims in active_cross_examiners:
                sys_p = agent.build_cross_exam_system_prompt()
                usr_p = agent.build_cross_exam_user_prompt(context, peer_claims, round_num)
                estimated_round_need += (
                    estimate_tokens(sys_p)
                    + estimate_tokens(usr_p)
                    + agent._settings.llm_max_output_tokens
                )

            if estimated_round_need > remaining_tokens:
                converged = True
                convergence_reason = (
                    f"Stopped before Round {round_num} to enforce CR_07 token budget "
                    f"({total_tokens_used}/{self._token_budget} tokens used)."
                )
                break

            per_agent_cap = max(1_000, remaining_tokens // len(active_cross_examiners))
            cross_results = await asyncio.gather(
                *(
                    agent.cross_examine(
                        context=context,
                        peer_claims=peer_claims,
                        round_number=round_num,
                        token_budget_override=min(per_agent_cap, self._token_budget),
                    )
                    for agent, peer_claims in active_cross_examiners
                )
            )

            round_responses: list[CrossExamResponseItem] = []
            round_new_claims: list[AgentFinding] = []
            round_tokens = 0
            max_shift = 0.0

            for responses_batch, new_claims_batch, tokens_batch in cross_results:
                round_tokens += tokens_batch
                for resp in responses_batch:
                    prev_conf = prior_reviewer_confidence.get(
                        (resp.claim_id, resp.reviewer_role),
                        baseline_confidence.get(resp.claim_id, resp.adjusted_confidence),
                    )
                    shift = abs(resp.adjusted_confidence - prev_conf)
                    max_shift = max(max_shift, shift)
                    prior_reviewer_confidence[(resp.claim_id, resp.reviewer_role)] = (
                        resp.adjusted_confidence
                    )
                    round_responses.append(resp)

                for new_claim in new_claims_batch:
                    new_claim.claim_id = f"claim-{next_claim_seq}"
                    next_claim_seq += 1
                    baseline_confidence[new_claim.claim_id] = new_claim.confidence
                    round_new_claims.append(new_claim)
                    all_claims.append(new_claim)
                    if new_claim.agent_role in agent_results_map:
                        agent_results_map[new_claim.agent_role].findings.append(new_claim)

            total_tokens_used += round_tokens
            all_responses.extend(round_responses)

            rebuttals_this_round = [
                r for r in round_responses if r.stance == CrossExamStance.REBUT
            ]
            no_new_claims_or_rebuttals = (
                len(round_new_claims) == 0 and len(rebuttals_this_round) == 0
            )
            small_confidence_shift = max_shift <= self._confidence_shift_threshold

            if no_new_claims_or_rebuttals:
                converged = True
                convergence_reason = (
                    f"Converged at Round {round_num}: no new claims or rebuttals raised."
                )
            elif small_confidence_shift:
                converged = True
                convergence_reason = (
                    f"Converged at Round {round_num}: max confidence shift "
                    f"({max_shift:.3f}) <= {self._confidence_shift_threshold}."
                )
            elif round_num >= self._max_rounds:
                converged = False
                convergence_reason = (
                    f"Reached max debate rounds cap ({self._max_rounds}) to protect CR_07 budget."
                )

            rounds.append(
                DebateRoundRecord(
                    round_number=round_num,
                    new_claims=[c.model_copy(deep=True) for c in round_new_claims],
                    responses=round_responses,
                    max_confidence_shift=round(max_shift, 4),
                    tokens_estimated=round_tokens,
                    converged=converged,
                    convergence_reason=convergence_reason,
                )
            )

            if converged:
                break

        transcript = DebateTranscript(
            rounds=rounds,
            final_claims=self._sort_claims(all_claims),
            all_responses=all_responses,
            total_tokens_estimated=total_tokens_used,
            converged=converged,
            convergence_reason=convergence_reason,
            rounds_executed=len(rounds),
        )
        return agent_results_map, transcript

    @staticmethod
    def _sort_claims(claims: list[AgentFinding]) -> list[AgentFinding]:
        return sorted(
            claims,
            key=lambda item: (
                SEVERITY_ORDER[item.severity],
                AGENT_ROLE_ORDER[item.agent_role],
                item.file_path,
                item.line_start,
                item.line_end,
                item.claim,
            ),
        )
