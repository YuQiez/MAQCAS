"""Unit & integration tests for DebateEngine, Claim Clustering, Weighted Voting, MetaAgent, Routing, and Audit Trail."""

from __future__ import annotations

import json
from typing import Any

import pytest

from src.agents.clean_code_agent import CleanCodeAgent
from src.agents.llm_client import DeterministicLLMRequest, DeterministicLLMResponse
from src.agents.performance_agent import PerformanceAgent
from src.agents.schemas import (
    AgentFinding,
    AgentRole,
    CrossExamResponseItem,
    CrossExamStance,
    Severity,
)
from src.agents.security_agent import SecurityAgent
from src.config.settings import MACQASSettings
from src.consensus.audit import AuditStore, scrub_diff_and_pii
from src.consensus.clustering import ClaimCluster, TokenSimilarityScorer, cluster_claims
from src.consensus.config import ConsensusConfig
from src.consensus.engine import ConsensusEngine, RoutingAction, route_confidence
from src.consensus.meta_agent import MetaAgent
from src.consensus.voting import VoteOutcome, evaluate_cluster_votes
from src.fulfillment.commenter import GitHubCommenter
from src.ingestion.models import ReviewJob
from src.orchestrator.debate import DebateEngine
from src.orchestrator.memory import SessionMemory
from src.orchestrator.runner import ConsensusReviewResult, ReviewOrchestrator
from src.parser.diff_parser import estimate_tokens, normalize_and_budget_pr_files
from tests.conftest import (
    SAMPLE_VULNERABLE_PATCH,
    SAMPLE_VULNERABLE_PYTHON_SOURCE,
)
from tests.test_inline_fulfillment import InlineMockGitHubClient


class ScriptedDebateLLMClient:
    """Deterministic mock LLM supporting Round 1, Round 2+ Cross-Examination, and Meta-Agent Arbitration."""

    def __init__(
        self,
        *,
        cross_exam_mode: str = "converge_corroborate",
        meta_verdict: str = "accept",
        meta_confidence: float = 0.88,
        fail_on_cross_exam: bool = False,
    ) -> None:
        self._cross_exam_mode = cross_exam_mode
        self._meta_verdict = meta_verdict
        self._meta_confidence = meta_confidence
        self._fail_on_cross_exam = fail_on_cross_exam
        self.requests: list[DeterministicLLMRequest] = []
        self.meta_calls = 0

    async def complete_json(self, request: DeterministicLLMRequest) -> DeterministicLLMResponse:
        self.requests.append(request)
        sys_lower = request.system_prompt.lower()

        # Meta-Agent Arbitration
        if "meta-agent arbitrator" in sys_lower:
            self.meta_calls += 1
            payload: dict[str, Any] = {
                "verdict": self._meta_verdict,
                "final_confidence": self._meta_confidence,
                "rationale": "Verified SQL interpolation on user input overrides style objection.",
            }
            return self._wrap(request, payload)

        # Round 2+ Cross-Examination
        if "cross-examination" in sys_lower:
            if self._fail_on_cross_exam:
                raise RuntimeError("Simulated cross-examination failure")

            round_num = 2 if "Cross-Examination Round: 2" in request.user_prompt else 3
            if self._cross_exam_mode == "converge_corroborate":
                payload = {
                    "responses": [
                        {
                            "claim_id": "claim-1",
                            "stance": "corroborate",
                            "adjusted_confidence": 0.94,
                            "rationale": "Confirmed unsanitized f-string SQL query in diff.",
                            "counter_evidence": "",
                        }
                    ],
                    "new_claims": [],
                }
            elif self._cross_exam_mode == "converge_small_shift":
                # Rebuttal with <= 0.1 confidence shift triggers convergence at Round 2.
                payload = {
                    "responses": [
                        {
                            "claim_id": "claim-1",
                            "stance": "rebut",
                            "adjusted_confidence": 0.91,
                            "rationale": "Minor dispute over caller sanitization.",
                            "counter_evidence": "Username might be validated upstream.",
                        }
                    ],
                    "new_claims": [],
                }
            elif self._cross_exam_mode == "max_rounds_cap":
                # Large confidence shifts > 0.1 in every round -> must hard-cap at Round 3!
                shifted = 0.45 if round_num == 2 else 0.85
                payload = {
                    "responses": [
                        {
                            "claim_id": "claim-1",
                            "stance": "rebut",
                            "adjusted_confidence": shifted,
                            "rationale": f"Round {round_num} strong rebuttal shifting confidence.",
                            "counter_evidence": "Alternative query path claimed.",
                        }
                    ],
                    "new_claims": [],
                }
            elif self._cross_exam_mode == "split_for_meta_arbitration":
                # Split vote on claim-1 (Security 0.90 vs Performance/CleanCode rebutting) -> MetaAgent!
                if "performance" in sys_lower:
                    payload = {
                        "responses": [
                            {
                                "claim_id": "claim-1",
                                "stance": "rebut",
                                "adjusted_confidence": 0.85,
                                "rationale": "Disputing exploitability without public route evidence.",
                                "counter_evidence": "No HTTP handler visible in diff.",
                            }
                        ],
                        "new_claims": [],
                    }
                elif "clean code" in sys_lower:
                    payload = {
                        "responses": [
                            {
                                "claim_id": "claim-1",
                                "stance": "rebut",
                                "adjusted_confidence": 0.85,
                                "rationale": "Needs corroboration from caller layer.",
                                "counter_evidence": "Caller not in diff.",
                            }
                        ],
                        "new_claims": [],
                    }
                else:
                    payload = {"responses": [], "new_claims": []}
            else:
                payload = {"responses": [], "new_claims": []}
            return self._wrap(request, payload)

        # Round 1 Independent Analysis
        if "security agent" in sys_lower:
            payload = {
                "summary": "Detected SQL injection vulnerability.",
                "findings": [
                    {
                        "finding": "SQL Injection via f-string interpolation",
                        "file": "app/repositories/user_repo.py",
                        "line_range": {"start": 6, "end": 7},
                        "severity": "high",
                        "confidence": 0.92,
                        "cwe_id": "CWE-89",
                        "owasp_category": "A03:2021-Injection",
                        "evidence": 'L6: + query = f"SELECT ... {username}"',
                        "remediation": "Use parameterized SQL placeholders.",
                    }
                ],
            }
        elif "performance agent" in sys_lower:
            payload = {
                "summary": "Detected medium-confidence fetchall issue.",
                "findings": [
                    {
                        "claim": "Unbounded fetchall may load large user table",
                        "file_path": "app/repositories/user_repo.py",
                        "line_start": 7,
                        "line_end": 7,
                        "severity": "medium",
                        "confidence": 0.65,
                        "evidence": "L7: + return conn.execute(query).fetchall()",
                        "remediation": "Use fetchone() for unique username lookups.",
                        "rule_id": "PERF-MEMORY",
                        "agent_role": "performance",
                    }
                ],
            }
        else:
            payload = {
                "summary": "Detected low-confidence naming nit.",
                "findings": [
                    {
                        "claim": "Short variable name conn could be clearer",
                        "file_path": "app/repositories/user_repo.py",
                        "line_start": 5,
                        "line_end": 5,
                        "severity": "low",
                        "confidence": 0.35,
                        "evidence": "L5: def find_by_username(self, conn: sqlite3.Connection, username: str):",
                        "remediation": "Consider renaming conn to db_connection.",
                        "rule_id": "CLEAN-NAMING",
                        "agent_role": "clean_code",
                    }
                ],
            }
        return self._wrap(request, payload)

    @staticmethod
    def _wrap(request: DeterministicLLMRequest, payload: dict[str, Any]) -> DeterministicLLMResponse:
        content = json.dumps(payload)
        prompt_tok = estimate_tokens(request.system_prompt) + estimate_tokens(request.user_prompt)
        comp_tok = estimate_tokens(content)
        return DeterministicLLMResponse(
            content=content,
            model=request.model,
            prompt_tokens=prompt_tok,
            completion_tokens=comp_tok,
            total_tokens=prompt_tok + comp_tok,
        )

    async def close(self) -> None:
        return None


def _build_sample_context():
    return normalize_and_budget_pr_files(
        repo_full_name="acme/payments-api",
        pr_number=42,
        head_sha="abcdef1234567890",
        raw_files=[
            {
                "filename": "app/repositories/user_repo.py",
                "status": "modified",
                "patch": SAMPLE_VULNERABLE_PATCH,
            }
        ],
        file_contents={"app/repositories/user_repo.py": SAMPLE_VULNERABLE_PYTHON_SOURCE},
    )


def test_debate_engine_rejects_more_than_3_rounds() -> None:
    with pytest.raises(ValueError, match="between 1 and 3"):
        DebateEngine(max_rounds=4)


async def test_debate_converges_at_round_2_when_no_rebuttals_or_new_claims(
    test_settings: MACQASSettings,
) -> None:
    llm = ScriptedDebateLLMClient(cross_exam_mode="converge_corroborate")
    agents = [
        SecurityAgent(llm_client=llm, settings=test_settings),
        PerformanceAgent(llm_client=llm, settings=test_settings),
        CleanCodeAgent(llm_client=llm, settings=test_settings),
    ]
    engine = DebateEngine(max_rounds=3, confidence_shift_threshold=0.1, token_budget=100_000)

    _, transcript = await engine.run_debate(agents=agents, context=_build_sample_context())

    assert transcript.rounds_executed == 2
    assert transcript.converged is True
    assert "no new claims or rebuttals" in transcript.convergence_reason.lower()
    assert transcript.total_tokens_estimated <= 100_000
    assert all(req.temperature == 0.0 and req.seed == 42 for req in llm.requests)


async def test_debate_converges_at_round_2_when_confidence_shift_within_0_1(
    test_settings: MACQASSettings,
) -> None:
    llm = ScriptedDebateLLMClient(cross_exam_mode="converge_small_shift")
    agents = [
        SecurityAgent(llm_client=llm, settings=test_settings),
        PerformanceAgent(llm_client=llm, settings=test_settings),
    ]
    engine = DebateEngine(max_rounds=3, confidence_shift_threshold=0.1, token_budget=100_000)

    _, transcript = await engine.run_debate(agents=agents, context=_build_sample_context())

    assert transcript.rounds_executed == 2
    assert transcript.converged is True
    assert transcript.rounds[-1].max_confidence_shift <= 0.1
    assert "confidence shift" in transcript.convergence_reason.lower()


async def test_debate_caps_at_max_3_rounds_even_with_large_shifts(
    test_settings: MACQASSettings,
) -> None:
    llm = ScriptedDebateLLMClient(cross_exam_mode="max_rounds_cap")
    agents = [
        SecurityAgent(llm_client=llm, settings=test_settings),
        PerformanceAgent(llm_client=llm, settings=test_settings),
    ]
    engine = DebateEngine(max_rounds=3, confidence_shift_threshold=0.1, token_budget=100_000)

    _, transcript = await engine.run_debate(agents=agents, context=_build_sample_context())

    assert transcript.rounds_executed == 3
    assert transcript.converged is False
    assert "max debate rounds cap (3)" in transcript.convergence_reason.lower()
    assert transcript.total_tokens_estimated <= 100_000


def test_claim_clustering_groups_similar_claims_at_0_8_threshold() -> None:
    claim_sec = AgentFinding(
        claim_id="claim-1",
        claim="SQL injection via f-string interpolation in query",
        file_path="app/repositories/user_repo.py",
        line_start=6,
        line_end=7,
        severity=Severity.HIGH,
        confidence=0.95,
        evidence="L6: query = f'SELECT ...'",
        agent_role=AgentRole.SECURITY,
        cwe_id="CWE-89",
    )
    claim_clean_dup = AgentFinding(
        claim_id="claim-2",
        claim="SQL injection via f-string interpolation in SQL query",
        file_path="app/repositories/user_repo.py",
        line_start=6,
        line_end=6,
        severity=Severity.MEDIUM,
        confidence=0.82,
        evidence="L6: query = f'SELECT ...'",
        agent_role=AgentRole.CLEAN_CODE,
    )
    claim_distinct = AgentFinding(
        claim_id="claim-3",
        claim="Unbounded fetchall loads all rows into memory",
        file_path="app/repositories/user_repo.py",
        line_start=7,
        line_end=7,
        severity=Severity.MEDIUM,
        confidence=0.80,
        evidence="L7: fetchall()",
        agent_role=AgentRole.PERFORMANCE,
    )

    scorer = TokenSimilarityScorer()
    assert scorer.score(claim_sec.claim, claim_clean_dup.claim) >= 0.8
    assert scorer.score(claim_sec.claim, claim_distinct.claim) < 0.8

    clusters = cluster_claims(
        [claim_sec, claim_clean_dup, claim_distinct],
        similarity_threshold=0.8,
        scorer=scorer,
    )

    assert len(clusters) == 2
    merged = next(c for c in clusters if len(c.claims) == 2)
    assert set(merged.claim_ids) == {"claim-1", "claim-2"}
    assert merged.canonical_claim.agent_role == AgentRole.SECURITY


def test_weighted_voting_accept_reject_and_split_with_specialization_weights() -> None:
    config = ConsensusConfig()
    sec_claim = AgentFinding(
        claim_id="claim-1",
        claim="SQL Injection via f-string",
        file_path="app/repo.py",
        line_start=6,
        line_end=7,
        severity=Severity.HIGH,
        confidence=0.90,
        evidence="L6: query = f'...'",
        agent_role=AgentRole.SECURITY,
        cwe_id="CWE-89",
    )
    cluster = ClaimCluster(
        cluster_id="cluster-1",
        canonical_claim=sec_claim,
        claims=[sec_claim],
        file_path="app/repo.py",
        line_start=6,
        line_end=7,
        claim_ids=["claim-1"],
    )

    # 1. Accepted (>= 0.7): Security (0.9 * 1.2 * 1.5 = 1.62) vs CleanCode weak rebuttal (0.5 * 1.0 = 0.5)
    #    weighted_score = 1.62 / 2.12 = 0.764 >= 0.7 -> ACCEPT
    accepted = evaluate_cluster_votes(
        cluster=cluster,
        responses=[
            CrossExamResponseItem(
                claim_id="claim-1",
                stance=CrossExamStance.REBUT,
                adjusted_confidence=0.50,
                rationale="Low-confidence doubt.",
                reviewer_role=AgentRole.CLEAN_CODE,
            )
        ],
        config=config,
    )
    assert accepted.outcome == VoteOutcome.ACCEPT
    assert accepted.weighted_score >= 0.7
    assert accepted.needs_arbitration is False

    # 2. Split (borderline): Security (1.62) vs Performance (0.85) + CleanCode (0.85) = 1.70
    #    weighted_score = 1.62 / 3.32 = 0.488 -> SPLIT (triggers MetaAgent!)
    split_vote = evaluate_cluster_votes(
        cluster=cluster,
        responses=[
            CrossExamResponseItem(
                claim_id="claim-1",
                stance=CrossExamStance.REBUT,
                adjusted_confidence=0.85,
                rationale="Disputed exploitability.",
                reviewer_role=AgentRole.PERFORMANCE,
            ),
            CrossExamResponseItem(
                claim_id="claim-1",
                stance=CrossExamStance.REBUT,
                adjusted_confidence=0.85,
                rationale="Disputed caller flow.",
                reviewer_role=AgentRole.CLEAN_CODE,
            ),
        ],
        config=config,
    )
    assert split_vote.outcome == VoteOutcome.SPLIT
    assert split_vote.needs_arbitration is True

    # 3. Rejected (< 0.4): Low confidence author (0.35 * 1.5 = 0.525) vs two strong rebuttals (0.95 + 0.95 = 1.9)
    #    weighted_score = 0.525 / 2.425 = 0.216 < 0.4 -> REJECT
    weak_claim = sec_claim.model_copy(
        update={"agent_role": AgentRole.CLEAN_CODE, "confidence": 0.35, "cwe_id": None}
    )
    weak_cluster = cluster.model_copy(update={"canonical_claim": weak_claim, "claims": [weak_claim]})
    rejected = evaluate_cluster_votes(
        cluster=weak_cluster,
        responses=[
            CrossExamResponseItem(
                claim_id="claim-1",
                stance=CrossExamStance.REBUT,
                adjusted_confidence=0.95,
                rationale="Clearly false positive.",
                reviewer_role=AgentRole.SECURITY,
            ),
            CrossExamResponseItem(
                claim_id="claim-1",
                stance=CrossExamStance.REBUT,
                adjusted_confidence=0.95,
                rationale="Verified safe pattern.",
                reviewer_role=AgentRole.PERFORMANCE,
            ),
        ],
        config=config,
    )
    assert rejected.outcome == VoteOutcome.REJECT
    assert rejected.needs_arbitration is False


def test_confidence_routing_tiers() -> None:
    config = ConsensusConfig()
    assert route_confidence("accept", 0.92, config) == RoutingAction.AUTO_POST_INLINE
    assert route_confidence("accept", 0.80, config) == RoutingAction.AUTO_POST_INLINE
    assert route_confidence("accept", 0.79, config) == RoutingAction.HUMAN_REVIEW
    assert route_confidence("accept", 0.50, config) == RoutingAction.HUMAN_REVIEW
    assert route_confidence("accept", 0.49, config) == RoutingAction.DISCARD
    assert route_confidence("reject", 0.95, config) == RoutingAction.DISCARD


@pytest.mark.parametrize(
    ("meta_verdict", "meta_conf", "expected_routing"),
    [
        ("accept", 0.88, RoutingAction.AUTO_POST_INLINE),
        ("accept", 0.68, RoutingAction.HUMAN_REVIEW),
        ("reject", 0.20, RoutingAction.DISCARD),
    ],
)
async def test_meta_agent_tie_breaking_overrides_split_vote(
    meta_verdict: str,
    meta_conf: float,
    expected_routing: RoutingAction,
    test_settings: MACQASSettings,
) -> None:
    llm = ScriptedDebateLLMClient(
        cross_exam_mode="split_for_meta_arbitration",
        meta_verdict=meta_verdict,
        meta_confidence=meta_conf,
    )
    meta_agent = MetaAgent(llm_client=llm, settings=test_settings)
    engine = ConsensusEngine(config=ConsensusConfig(), meta_agent=meta_agent)

    sec_claim = AgentFinding(
        claim_id="claim-1",
        claim="SQL Injection via f-string",
        file_path="app/repositories/user_repo.py",
        line_start=6,
        line_end=7,
        severity=Severity.HIGH,
        confidence=0.90,
        evidence="L6: query = f'SELECT ...'",
        agent_role=AgentRole.SECURITY,
        cwe_id="CWE-89",
    )
    responses = [
        CrossExamResponseItem(
            claim_id="claim-1",
            stance=CrossExamStance.REBUT,
            adjusted_confidence=0.85,
            rationale="Disputing reachability.",
            reviewer_role=AgentRole.PERFORMANCE,
        ),
        CrossExamResponseItem(
            claim_id="claim-1",
            stance=CrossExamStance.REBUT,
            adjusted_confidence=0.85,
            rationale="Needs caller proof.",
            reviewer_role=AgentRole.CLEAN_CODE,
        ),
    ]

    outcome = await engine.evaluate(claims=[sec_claim], responses=responses)

    assert outcome.meta_arbitrations_triggered == 1
    assert llm.meta_calls == 1
    assert len(outcome.decisions) == 1
    decision = outcome.decisions[0]
    assert decision.arbitration is not None
    assert decision.final_verdict == meta_verdict
    assert decision.routing == expected_routing


def test_audit_scrubber_strips_diff_lines_pii_and_secrets_cr09() -> None:
    raw = (
        "Contact dev@example.com with token ghp_secret1234567890abcd\n"
        "L6: + query = f\"SELECT * FROM users WHERE name = '{u}'\"\n"
        "```python\nsecret = 'sk-testsecretkey123456'\n```"
    )
    scrubbed = scrub_diff_and_pii(raw)
    assert "dev@example.com" not in scrubbed
    assert "ghp_secret1234567890abcd" not in scrubbed
    assert "SELECT * FROM users" not in scrubbed
    assert "sk-testsecretkey123456" not in scrubbed
    assert "[email-redacted]" in scrubbed
    assert "[secret-redacted]" in scrubbed


async def test_full_consensus_pipeline_audit_routing_and_ephemeral_cleanup_cr09(
    test_settings: MACQASSettings,
) -> None:
    cleaned_sessions: list[SessionMemory] = []
    audit_store = AuditStore()
    mock_github = InlineMockGitHubClient()
    mock_llm = ScriptedDebateLLMClient(
        cross_exam_mode="split_for_meta_arbitration",
        meta_verdict="accept",
        meta_confidence=0.89,
    )
    consensus_cfg = ConsensusConfig()

    orchestrator = ReviewOrchestrator(
        settings=test_settings,
        github_client=mock_github,
        security_agent=SecurityAgent(llm_client=mock_llm, settings=test_settings),
        performance_agent=PerformanceAgent(llm_client=mock_llm, settings=test_settings),
        clean_code_agent=CleanCodeAgent(llm_client=mock_llm, settings=test_settings),
        debate_engine=DebateEngine(
            max_rounds=consensus_cfg.max_debate_rounds,
            confidence_shift_threshold=consensus_cfg.convergence_confidence_delta,
            token_budget=test_settings.token_budget,
        ),
        consensus_engine=ConsensusEngine(
            config=consensus_cfg,
            meta_agent=MetaAgent(llm_client=mock_llm, settings=test_settings),
        ),
        audit_store=audit_store,
        commenter=GitHubCommenter(github_client=mock_github),
        on_session_cleanup=cleaned_sessions.append,
    )

    job = ReviewJob(
        repo_full_name="acme/payments-api",
        pr_number=42,
        action="opened",
        head_sha="abcdef1234567890",
        base_sha="1234567890abcdef",
        pr_title="Refactor user lookup query",
    )

    result = await orchestrator.process_job(job)

    assert isinstance(result, ConsensusReviewResult)
    # Routing verification across all 3 tiers:
    # - Security SQLi (split -> MetaAgent accept @ 0.89) -> AUTO_POST_INLINE
    # - Performance fetchall (conf 0.65) -> HUMAN_REVIEW
    # - CleanCode naming nit (conf 0.35) -> DISCARD
    assert len(result.consensus_outcome.auto_post_findings) == 1
    assert len(result.consensus_outcome.human_review_findings) == 1
    assert len(result.consensus_outcome.discarded_findings) == 1
    assert result.consensus_outcome.meta_arbitrations_triggered == 1
    assert result.audit_record.total_tokens_used <= 100_000

    # GitHub comment verification: only >= 0.8 posted inline; 0.5-0.8 in Human Review section.
    assert len(mock_github.posted_reviews) == 1
    posted = mock_github.posted_reviews[0]
    assert len(posted["comments"]) == 1
    assert "Consensus Verdict:" in posted["comments"][0]["body"]
    assert "Meta-Agent Arbitration:" in posted["comments"][0]["body"]
    assert "## MACQAS Consensus Code Review" in posted["body"]
    assert "Flagged for Human Review" in posted["body"]
    assert "Short variable name conn" not in posted["body"]

    # Audit store captured non-PII, diff-scrubbed audit record
    stored = audit_store.get_audit(result.audit_record.audit_id)
    assert stored is not None
    assert stored.auto_posted_count == 1
    assert stored.human_review_count == 1
    assert stored.discarded_count == 1
    assert stored.meta_arbitrations_triggered == 1

    # CR_09: Ephemeral SessionMemory completely wiped in finally
    assert orchestrator.active_session_count == 0
    assert len(cleaned_sessions) == 1
    session = cleaned_sessions[0]
    assert session.cleaned is True
    assert session.raw_files == []
    assert session.file_contents == {}
    assert session.parsed_context is None
    assert session.debate_transcript is None
    assert session.consensus_outcome is None
    assert session.findings == []


async def test_consensus_pipeline_wipes_session_memory_on_cross_exam_error_cr09(
    test_settings: MACQASSettings,
) -> None:
    cleaned_sessions: list[SessionMemory] = []
    mock_github = InlineMockGitHubClient()
    mock_llm = ScriptedDebateLLMClient(fail_on_cross_exam=True)
    consensus_cfg = ConsensusConfig()

    orchestrator = ReviewOrchestrator(
        settings=test_settings,
        github_client=mock_github,
        security_agent=SecurityAgent(llm_client=mock_llm, settings=test_settings),
        performance_agent=PerformanceAgent(llm_client=mock_llm, settings=test_settings),
        clean_code_agent=CleanCodeAgent(llm_client=mock_llm, settings=test_settings),
        debate_engine=DebateEngine(max_rounds=3, token_budget=test_settings.token_budget),
        consensus_engine=ConsensusEngine(
            config=consensus_cfg,
            meta_agent=MetaAgent(llm_client=mock_llm, settings=test_settings),
        ),
        commenter=GitHubCommenter(github_client=mock_github),
        on_session_cleanup=cleaned_sessions.append,
    )

    job = ReviewJob(
        repo_full_name="acme/payments-api",
        pr_number=55,
        action="synchronize",
        head_sha="abcdef1234567890",
        base_sha="1234567890abcdef",
    )

    with pytest.raises(RuntimeError, match="Simulated cross-examination failure"):
        await orchestrator.process_job(job)

    assert orchestrator.active_session_count == 0
    assert len(cleaned_sessions) == 1
    assert cleaned_sessions[0].cleaned is True
    assert cleaned_sessions[0].parsed_context is None
    assert cleaned_sessions[0].raw_files == []
