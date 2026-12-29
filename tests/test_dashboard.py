"""Unit & integration tests for the MACQAS System Dashboard UI, OAuth stub, Audit Views, and Config API."""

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
)
from src.consensus.engine import RoutingAction
from src.ingestion.queue import InMemoryReviewQueue
from src.main import create_app
from tests.conftest import (
    TEST_WEBHOOK_SECRET,
    build_pr_webhook_payload,
    sign_github_payload,
)


def _seed_sample_audit(with_meta_arbitration: bool = True) -> ConsensusAuditRecord:
    arbitration = (
        AuditArbitrationSummary(
            verdict="accept",
            final_confidence=0.89,
            rationale="Confirmed SQL injection risk overrides reachability objection.",
            tokens_estimated=420,
        )
        if with_meta_arbitration
        else None
    )
    return ConsensusAuditRecord(
        audit_id="audit-meta-1" if with_meta_arbitration else "audit-plain-2",
        job_id="job-123",
        repo_full_name="acme/payments-api",
        pr_number=42 if with_meta_arbitration else 43,
        head_sha="abcdef1234567890",
        pr_title="Refactor user lookup query",
        latency_seconds=18.4,
        total_tokens_used=12_450,
        token_budget_limit=100_000,
        debate_rounds_executed=2,
        converged=True,
        convergence_reason="Converged at Round 2: max confidence shift <= 0.1.",
        debate_transcript=[
            AuditDebateRound(
                round_number=1,
                new_claims_count=2,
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
                supporting_roles=[AgentRole.SECURITY],
                votes=[
                    AuditVoteSummary(
                        voter_role=AgentRole.SECURITY,
                        stance=CrossExamStance.CORROBORATE,
                        confidence=0.92,
                        specialization_weight=1.8,
                        effective_weight=1.656,
                        rationale="Unsanitized interpolation in SQL statement.",
                    )
                ],
                weighted_score=0.52 if with_meta_arbitration else 0.92,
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


async def test_dashboard_oauth_login_and_logout_stub(
    test_settings: MACQASSettings,
    memory_queue: InMemoryReviewQueue,
) -> None:
    app = create_app(settings=test_settings, queue=memory_queue)

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://test",
            follow_redirects=True,
        ) as client:
            login_page = await client.get("/dashboard/login")
            assert login_page.status_code == 200
            assert "Sign in with GitHub" in login_page.text

            status_before = await client.get("/api/dashboard/auth/status")
            assert status_before.json()["authenticated"] is False

            oauth_resp = await client.get("/dashboard/auth/github")
            assert oauth_resp.status_code == 200
            assert "MACQAS Main Dashboard Hub" in oauth_resp.text
            assert "Project Lead: project-lead" in oauth_resp.text

            status_after = await client.get("/api/dashboard/auth/status")
            assert status_after.json()["authenticated"] is True
            assert status_after.json()["role"] == "project_lead"

            logout_resp = await client.post("/dashboard/logout")
            assert logout_resp.status_code == 200
            status_logged_out = await client.get("/api/dashboard/auth/status")
            assert status_logged_out.json()["authenticated"] is False


async def test_dashboard_hub_live_webhook_feed_and_audit_trail_views(
    test_settings: MACQASSettings,
    memory_queue: InMemoryReviewQueue,
) -> None:
    audit_store = AuditStore()
    audit_with_meta = _seed_sample_audit(with_meta_arbitration=True)
    audit_without_meta = _seed_sample_audit(with_meta_arbitration=False)
    audit_store.record_audit(audit_with_meta)
    audit_store.record_audit(audit_without_meta)

    app = create_app(
        settings=test_settings,
        queue=memory_queue,
        audit_store=audit_store,
    )

    payload = build_pr_webhook_payload(action="opened", pr_number=42)
    raw_body = json.dumps(payload).encode("utf-8")

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # Trigger a live webhook to verify the Hub webhook activity feed captures it.
            wh_resp = await client.post(
                "/webhooks/github",
                content=raw_body,
                headers={
                    "X-GitHub-Event": "pull_request",
                    "X-Hub-Signature-256": sign_github_payload(raw_body, TEST_WEBHOOK_SECRET),
                    "X-GitHub-Delivery": "deliv-hub-1",
                    "Content-Type": "application/json",
                },
            )
            assert wh_resp.status_code == 202

            # Main Dashboard Hub HTML + Overview API
            hub_html = await client.get("/dashboard")
            assert hub_html.status_code == 200
            assert "Within SLA (&lt;= 2 min)" in hub_html.text
            assert "0 / 50" in hub_html.text
            assert "acme/payments-api#42" in hub_html.text

            overview = await client.get("/api/dashboard/overview")
            assert overview.status_code == 200
            ov_data = overview.json()
            assert ov_data["metrics"]["latency_within_sla"] is True
            assert ov_data["metrics"]["max_concurrent_reviews"] == 50
            assert len(ov_data["recent_audits"]) == 2
            assert len(ov_data["webhook_events"]) == 1
            assert ov_data["webhook_events"][0]["status"] == "enqueued"

            # Branch A: PR Audit Trail with Meta-Agent Arbitration panel
            pr_meta_html = await client.get(f"/dashboard/pr/{audit_with_meta.audit_id}")
            assert pr_meta_html.status_code == 200
            assert "Debate Transcript Accordion" in pr_meta_html.text
            assert "meta-agent-arbitration-panel" in pr_meta_html.text
            assert "Meta-Agent: ACCEPT" in pr_meta_html.text

            # Branch A: PR Audit Trail without Meta-Agent omits the conditional panel
            pr_plain_html = await client.get(f"/dashboard/pr/{audit_without_meta.audit_id}")
            assert pr_plain_html.status_code == 200
            assert "meta-agent-arbitration-panel" not in pr_plain_html.text

            # Branch A JSON API + 404 check
            audit_json = await client.get(f"/api/dashboard/audits/{audit_with_meta.audit_id}")
            assert audit_json.status_code == 200
            assert audit_json.json()["meta_arbitrations_triggered"] == 1
            missing = await client.get("/api/dashboard/audits/does-not-exist")
            assert missing.status_code == 404

            # Branch B: System Observability HTML + JSON API
            obs_html = await client.get("/dashboard/observability")
            assert obs_html.status_code == 200
            assert "Token Budget Usage (CR_07 Cap: 100,000 Tokens)" in obs_html.text
            obs_json = await client.get("/api/dashboard/observability")
            assert obs_json.status_code == 200
            assert obs_json.json()["total_reviews"] == 2
            assert obs_json.json()["token_budget_limit"] == 100_000


async def test_dashboard_config_api_validates_updates_and_redacts_secrets(
    test_settings: MACQASSettings,
    memory_queue: InMemoryReviewQueue,
) -> None:
    app = create_app(settings=test_settings, queue=memory_queue)

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # HTML view must never expose raw secrets
            cfg_html = await client.get("/dashboard/config")
            assert cfg_html.status_code == 200
            assert "test-llm-key" not in cfg_html.text
            assert "test-github-token" not in cfg_html.text
            assert TEST_WEBHOOK_SECRET not in cfg_html.text

            # GET config API must redact secrets and return defaults
            cfg_get = await client.get("/api/dashboard/config")
            assert cfg_get.status_code == 200
            data = cfg_get.json()
            assert data["consensus_threshold"] == 0.7
            assert data["similarity_threshold"] == 0.8
            assert data["auto_post_threshold"] == 0.8
            assert data["human_review_threshold"] == 0.5
            assert data["max_debate_rounds"] == 3
            assert data["llm_api_key_configured"] is True
            assert "test-llm-key" not in json.dumps(data)
            assert "test-github-token" not in json.dumps(data)
            assert TEST_WEBHOOK_SECRET not in json.dumps(data)

            # Valid PUT update applies cleanly
            cfg_put = await client.put(
                "/api/dashboard/config",
                json={
                    "consensus_threshold": 0.75,
                    "similarity_threshold": 0.85,
                    "auto_post_threshold": 0.85,
                    "human_review_threshold": 0.55,
                    "max_debate_rounds": 2,
                    "llm_model": "qwen2.5-coder:14b",
                    "llm_provider": "ollama",
                    "agent_weights": {"security": 1.6, "performance": 1.1, "clean_code": 0.9},
                },
            )
            assert cfg_put.status_code == 200
            updated = cfg_put.json()
            assert updated["consensus_threshold"] == 0.75
            assert updated["max_debate_rounds"] == 2
            assert updated["llm_model"] == "qwen2.5-coder:14b"
            assert updated["llm_provider"] == "ollama"
            assert updated["agent_weights"]["security"] == 1.6

            # Invalid updates rejected with 422
            bad_rounds = await client.put("/api/dashboard/config", json={"max_debate_rounds": 4})
            assert bad_rounds.status_code == 422

            bad_cutoffs = await client.put(
                "/api/dashboard/config",
                json={"human_review_threshold": 0.9, "auto_post_threshold": 0.8},
            )
            assert bad_cutoffs.status_code == 422

            bad_weight = await client.put(
                "/api/dashboard/config",
                json={"agent_weights": {"security": 0.0}},
            )
            assert bad_weight.status_code == 422
