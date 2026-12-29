"""Unit & integration tests for the bearer-protected /api/v1 internal REST API consumed by Laravel."""

from __future__ import annotations

import json

import httpx

from src.agents.schemas import AgentRole, CrossExamStance, Severity
from src.config.settings import MACQASSettings
from src.consensus.audit import (
    AuditArbitrationSummary,
    AuditClusterDecision,
    AuditDebateRound,
    AuditRebuttalSummary,
    AuditStore,
    AuditVoteSummary,
    ConsensusAuditRecord,
    scrub_diff_and_pii,
)
from src.consensus.engine import RoutingAction
from src.ingestion.queue import InMemoryReviewQueue
from src.main import create_app
from tests.conftest import (
    TEST_WEBHOOK_SECRET,
    build_pr_webhook_payload,
    sign_github_payload,
)

INTERNAL_TOKEN = "macqas-dev-internal-token"


def _auth_headers(token: str = INTERNAL_TOKEN) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _seed_sample_audit(
    audit_id: str = "audit-meta-1",
    with_meta_arbitration: bool = True,
    latency_seconds: float = 18.4,
) -> ConsensusAuditRecord:
    arbitration = (
        AuditArbitrationSummary(
            verdict="accept",
            final_confidence=0.89,
            rationale=scrub_diff_and_pii(
                "Confirmed SQL injection risk; scrubbed token ghp_secret1234567890abcd."
            ),
            tokens_estimated=420,
        )
        if with_meta_arbitration
        else None
    )
    return ConsensusAuditRecord(
        audit_id=audit_id,
        job_id="job-123",
        repo_full_name="acme/payments-api",
        pr_number=42 if with_meta_arbitration else 43,
        head_sha="abcdef1234567890",
        pr_title="Refactor user lookup query",
        latency_seconds=latency_seconds,
        total_tokens_used=12_450,
        token_budget_limit=100_000,
        debate_rounds_executed=2,
        converged=True,
        convergence_reason="Converged at Round 2: max confidence shift <= 0.1.",
        debate_transcript=[
            AuditDebateRound(
                round_number=1,
                new_claims_count=1,
                rebuttals_count=0,
                corroborations_count=0,
                max_confidence_shift=0.0,
                tokens_estimated=7_200,
                converged=False,
                convergence_reason="",
                responses=[],
            ),
            AuditDebateRound(
                round_number=2,
                new_claims_count=0,
                rebuttals_count=1 if with_meta_arbitration else 0,
                corroborations_count=1,
                max_confidence_shift=0.05,
                tokens_estimated=4_830,
                converged=True,
                convergence_reason="Converged at Round 2.",
                responses=[
                    AuditRebuttalSummary(
                        claim_id="claim-1",
                        reviewer_role=AgentRole.PERFORMANCE,
                        stance=CrossExamStance.REBUT if with_meta_arbitration else CrossExamStance.CORROBORATE,
                        adjusted_confidence=0.85,
                        rationale="Reviewed query execution path.",
                    )
                ],
            ),
        ],
        decisions=[
            AuditClusterDecision(
                cluster_id="cluster-1",
                file_path="app/repositories/user_repo.py",
                line_start=6,
                line_end=7,
                severity=Severity.HIGH,
                claim="SQL Injection via f-string interpolation",
                supporting_roles=[AgentRole.SECURITY, AgentRole.CLEAN_CODE],
                votes=[
                    AuditVoteSummary(
                        voter_role=AgentRole.SECURITY,
                        stance=CrossExamStance.CORROBORATE,
                        confidence=0.92,
                        specialization_weight=1.8,
                        effective_weight=1.656,
                        rationale="Unsanitized interpolation in SQL statement.",
                    ),
                    AuditVoteSummary(
                        voter_role=AgentRole.CLEAN_CODE,
                        stance=CrossExamStance.CORROBORATE,
                        confidence=0.88,
                        specialization_weight=1.0,
                        effective_weight=0.88,
                        rationale="Matches SQL injection pattern.",
                    ),
                    AuditVoteSummary(
                        voter_role=AgentRole.PERFORMANCE,
                        stance=CrossExamStance.REBUT if with_meta_arbitration else CrossExamStance.CORROBORATE,
                        confidence=0.85,
                        specialization_weight=1.0,
                        effective_weight=0.85,
                        rationale="Evaluated query path.",
                    ),
                ],
                weighted_score=0.52 if with_meta_arbitration else 1.0,
                arbitration=arbitration,
                final_verdict="accept",
                consensus_confidence=0.89,
                routing=RoutingAction.AUTO_POST_INLINE,
                rationale="Meta-Agent accepted SQL injection finding." if with_meta_arbitration else "Weighted vote accepted.",
            )
        ],
        auto_posted_count=1,
        human_review_count=0,
        discarded_count=0,
        meta_arbitrations_triggered=1 if with_meta_arbitration else 0,
        inline_comments_posted=1,
        final_routing_outcome="auto_posted",
    )


async def test_internal_api_rejects_missing_and_invalid_bearer_tokens(
    test_settings: MACQASSettings,
    memory_queue: InMemoryReviewQueue,
) -> None:
    app = create_app(settings=test_settings, queue=memory_queue)

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            for endpoint in (
                "/api/v1/dashboard/hub",
                "/api/v1/reviews/audit-1/audit",
                "/api/v1/observability",
                "/api/v1/config/consensus",
            ):
                missing = await client.get(endpoint)
                assert missing.status_code == 401

                malformed = await client.get(endpoint, headers={"Authorization": "Basic abc123"})
                assert malformed.status_code == 401

                wrong = await client.get(endpoint, headers=_auth_headers("wrong-token"))
                assert wrong.status_code == 403

            # Legacy FastAPI server-rendered HTML dashboard routes are removed (decoupled into Laravel).
            legacy = await client.get("/dashboard")
            assert legacy.status_code == 404


async def test_internal_api_hub_audit_observability_and_webhook_deduplication(
    test_settings: MACQASSettings,
    memory_queue: InMemoryReviewQueue,
) -> None:
    audit_store = AuditStore()
    audit_1 = _seed_sample_audit(audit_id="audit-meta-1", with_meta_arbitration=True, latency_seconds=18.4)
    audit_2 = _seed_sample_audit(audit_id="audit-plain-2", with_meta_arbitration=False, latency_seconds=45.0)
    audit_store.record_audit(audit_1)
    audit_store.record_audit(audit_2)

    app = create_app(settings=test_settings, queue=memory_queue, audit_store=audit_store)
    payload = build_pr_webhook_payload(action="opened", pr_number=42)
    raw_body = json.dumps(payload).encode("utf-8")
    wh_headers = {
        "X-GitHub-Event": "pull_request",
        "X-Hub-Signature-256": sign_github_payload(raw_body, TEST_WEBHOOK_SECRET),
        "X-GitHub-Delivery": "deliv-idempotent-1",
        "Content-Type": "application/json",
    }

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # First webhook enqueues; duplicate delivery_id is ignored (Ch. 3.2 idempotency).
            first_wh = await client.post("/webhooks/github", content=raw_body, headers=wh_headers)
            assert first_wh.status_code == 202
            dup_wh = await client.post("/webhooks/github", content=raw_body, headers=wh_headers)
            assert dup_wh.status_code == 200
            assert dup_wh.json()["status"] == "ignored"
            assert await memory_queue.size() == 1

            # 1. GET /api/v1/dashboard/hub
            hub_resp = await client.get("/api/v1/dashboard/hub", headers=_auth_headers())
            assert hub_resp.status_code == 200
            hub = hub_resp.json()
            assert hub["webhook_listener"]["status"] == "online"
            assert hub["concurrency"] == {"active": 0, "max": 50}
            assert hub["latency"]["median_within_sla"] is True
            assert hub["latency"]["p95_within_sla"] is True
            assert hub["prs_analyzed_today"] == 2
            assert len(hub["recent_prs"]) == 2
            assert len(hub["webhook_feed"]) == 2

            # 2. GET /api/v1/reviews/{review_id}/audit (CR_09: scrubbed, no raw diff/secret)
            audit_resp = await client.get(
                f"/api/v1/reviews/{audit_1.audit_id}/audit",
                headers=_auth_headers(),
            )
            assert audit_resp.status_code == 200
            audit_data = audit_resp.json()
            assert audit_data["audit_id"] == "audit-meta-1"
            assert audit_data["meta_arbitrations_triggered"] == 1
            assert audit_data["decisions"][0]["arbitration"]["verdict"] == "accept"
            serialized_audit = json.dumps(audit_data)
            assert "ghp_secret1234567890abcd" not in serialized_audit
            assert "raw_files" not in audit_data
            assert "rendered_diff" not in audit_data

            missing_audit = await client.get("/api/v1/reviews/nonexistent/audit", headers=_auth_headers())
            assert missing_audit.status_code == 404

            # 3. GET /api/v1/observability (median <=2m, p95 <=5m, tokens vs 100k, agreement matrix & kappa)
            obs_resp = await client.get("/api/v1/observability", headers=_auth_headers())
            assert obs_resp.status_code == 200
            obs = obs_resp.json()
            assert obs["total_reviews"] == 2
            assert obs["latency_sla_seconds"] == 120.0
            assert obs["p95_latency_sla_seconds"] == 300.0
            assert obs["p95_latency_within_sla"] is True
            assert obs["token_budget_limit"] == 100_000
            assert set(obs["agent_agreement_matrix"].keys()) == {
                "security",
                "performance",
                "clean_code",
            }
            assert obs["agent_agreement_matrix"]["security"]["clean_code"] == 1.0
            assert obs["cohens_kappa_target"] == 0.6


async def test_internal_consensus_config_validates_personas_and_blocks_secrets_cr06(
    test_settings: MACQASSettings,
    memory_queue: InMemoryReviewQueue,
) -> None:
    app = create_app(settings=test_settings, queue=memory_queue)

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            cfg_get = await client.get("/api/v1/config/consensus", headers=_auth_headers())
            assert cfg_get.status_code == 200
            data = cfg_get.json()
            assert data["consensus_threshold"] == 0.7
            assert data["similarity_threshold"] == 0.8
            assert data["auto_post_threshold"] == 0.8
            assert data["human_review_threshold"] == 0.5
            assert data["max_debate_rounds"] == 3
            assert data["llm_temperature"] == 0.0
            assert data["llm_do_sample"] is False
            assert set(data["agent_personas"].keys()) == {"security", "performance", "clean_code"}
            assert data["llm_api_key_configured"] is True

            # Secrets must NEVER appear in response JSON (CR_06).
            dumped = json.dumps(data)
            assert "test-llm-key" not in dumped
            assert "test-github-token" not in dumped
            assert TEST_WEBHOOK_SECRET not in dumped
            assert INTERNAL_TOKEN not in dumped

            # Valid update including agent persona tuning
            cfg_put = await client.put(
                "/api/v1/config/consensus",
                headers=_auth_headers(),
                json={
                    "consensus_threshold": 0.75,
                    "similarity_threshold": 0.85,
                    "auto_post_threshold": 0.85,
                    "human_review_threshold": 0.55,
                    "max_debate_rounds": 2,
                    "llm_model": "qwen2.5-coder:14b",
                    "llm_provider": "ollama",
                    "agent_weights": {"security": 1.6, "performance": 1.1, "clean_code": 0.9},
                    "agent_personas": {
                        "security": "Custom OWASP Top 10 / CWE Security Agent persona prompt."
                    },
                },
            )
            assert cfg_put.status_code == 200
            updated = cfg_put.json()
            assert updated["consensus_threshold"] == 0.75
            assert updated["max_debate_rounds"] == 2
            assert updated["llm_model"] == "qwen2.5-coder:14b"
            assert updated["llm_provider"] == "ollama"
            assert updated["llm_temperature"] == 0.0
            assert "Custom OWASP Top 10" in updated["agent_personas"]["security"]

            # Reject attempts to inject raw secrets (CR_06 — extra="forbid")
            secret_attempt = await client.put(
                "/api/v1/config/consensus",
                headers=_auth_headers(),
                json={"llm_api_key": "sk-should-be-rejected"},
            )
            assert secret_attempt.status_code == 422

            # Reject invalid debate rounds / routing cutoffs / weights / temperature override
            assert (
                await client.put(
                    "/api/v1/config/consensus",
                    headers=_auth_headers(),
                    json={"max_debate_rounds": 4},
                )
            ).status_code == 422
            assert (
                await client.put(
                    "/api/v1/config/consensus",
                    headers=_auth_headers(),
                    json={"human_review_threshold": 0.9, "auto_post_threshold": 0.8},
                )
            ).status_code == 422
            assert (
                await client.put(
                    "/api/v1/config/consensus",
                    headers=_auth_headers(),
                    json={"llm_temperature": 0.5},
                )
            ).status_code == 422
