"""Unit & integration tests for the bearer-protected /api/v1 internal REST API consumed by Laravel."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from pathlib import Path
from typing import Any

import httpx
import pytest

from src.agents.clean_code_agent import CleanCodeAgent
from src.agents.performance_agent import PerformanceAgent
from src.agents.schemas import AgentRole, CrossExamStance, Severity
from src.agents.security_agent import SecurityAgent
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
from src.consensus.config import ConsensusConfig
from src.consensus.engine import ConsensusEngine, RoutingAction
from src.consensus.meta_agent import MetaAgent
from src.fulfillment.commenter import GitHubCommenter
from src.ingestion.queue import InMemoryReviewQueue
from src.main import create_app
from src.orchestrator.debate import DebateEngine
from src.orchestrator.progress import ReviewProgressStore
from src.orchestrator.runner import ReviewOrchestrator
from src.parser.repo_context import RepositoryContextStore, initialize_repository_profile
from src.storage.sqlite_store import SQLiteStateStore
from tests.conftest import (
    SAMPLE_VULNERABLE_PATCH,
    SAMPLE_VULNERABLE_PYTHON_SOURCE,
    TEST_WEBHOOK_SECRET,
    build_pr_webhook_payload,
    sign_github_payload,
)
from tests.test_debate_consensus import ScriptedDebateLLMClient
from tests.test_inline_fulfillment import InlineMockGitHubClient

INTERNAL_TOKEN = "macqas-dev-internal-token"


class RepoCapableMockGitHubClient(InlineMockGitHubClient):
    """Mock GitHub REST client adding get_repo_tree and get_pr_details for repo init & on-demand review."""

    def __init__(self, fail_on_inline_review: bool = False) -> None:
        super().__init__(fail_on_inline_review=fail_on_inline_review)
        self._file_contents["pyproject.toml"] = (
            '[project]\nname = "payments-api"\nrequires-python = ">=3.11"\n'
            'dependencies = ["fastapi>=0.111.0", "pydantic>=2.7", "httpx>=0.27"]\n'
        )
        self._file_contents["requirements.txt"] = (
            "# pinned deps\nredis==5.0.8\n"
            "git+https://ghp_secret_should_never_be_stored@github.com/acme/private.git\n"
            "uvicorn>=0.30\n"
        )
        self._tree = [
            {"path": "pyproject.toml", "type": "blob"},
            {"path": "requirements.txt", "type": "blob"},
            {"path": "app/repositories/user_repo.py", "type": "blob"},
            {"path": "app/main.py", "type": "blob"},
            {"path": "tests/test_user_repo.py", "type": "blob"},
        ]

    async def get_repo_tree(self, repo_full_name: str, ref: str) -> list[dict[str, Any]]:
        return list(self._tree)

    async def get_pr_details(self, repo_full_name: str, pr_number: int) -> dict[str, Any]:
        return {
            "number": pr_number,
            "title": "Refactor user lookup query",
            "state": "open",
            "html_url": f"https://github.com/{repo_full_name}/pull/{pr_number}",
            "head": {"sha": "abcdef1234567890abcdef1234567890abcdef12"},
            "base": {"sha": "1234567890abcdef1234567890abcdef12345678"},
        }


def _auth_headers(token: str = INTERNAL_TOKEN) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _seed_sample_audit(
    audit_id: str = "audit-meta-1",
    repo_full_name: str = "acme/payments-api",
    with_meta_arbitration: bool = True,
    latency_seconds: float = 18.4,
    routing: RoutingAction = RoutingAction.AUTO_POST_INLINE,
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
        repo_full_name=repo_full_name,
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
                finding_id="cluster-1",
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
                consensus_confidence=0.89 if routing == RoutingAction.AUTO_POST_INLINE else 0.66,
                routing=routing,
                rationale="Meta-Agent accepted SQL injection finding." if with_meta_arbitration else "Weighted vote accepted.",
                remediation="Use parameterized SQL queries.",
            )
        ],
        auto_posted_count=1 if routing == RoutingAction.AUTO_POST_INLINE else 0,
        human_review_count=1 if routing == RoutingAction.HUMAN_REVIEW else 0,
        discarded_count=0,
        meta_arbitrations_triggered=1 if with_meta_arbitration else 0,
        inline_comments_posted=1 if routing == RoutingAction.AUTO_POST_INLINE else 0,
        final_routing_outcome="auto_posted" if routing == RoutingAction.AUTO_POST_INLINE else "human_review_flagged",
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
                "/api/v1/repos",
                "/api/v1/reviews/audit-1/audit",
                "/api/v1/reviews/audit-1/progress",
                "/api/v1/repos/acme/payments-api/prs/42/progress",
                "/api/v1/observability",
                "/api/v1/config/consensus",
            ):
                missing = await client.get(endpoint)
                assert missing.status_code == 401

                malformed = await client.get(endpoint, headers={"Authorization": "Basic abc123"})
                assert malformed.status_code == 401

                wrong = await client.get(endpoint, headers=_auth_headers("wrong-token"))
                assert wrong.status_code == 403

            legacy = await client.get("/dashboard")
            assert legacy.status_code == 404


async def test_internal_api_hub_audit_observability_repo_filter_and_webhook_dedup(
    test_settings: MACQASSettings,
    memory_queue: InMemoryReviewQueue,
) -> None:
    audit_store = AuditStore()
    audit_1 = _seed_sample_audit(
        audit_id="audit-meta-1",
        repo_full_name="acme/payments-api",
        with_meta_arbitration=True,
        latency_seconds=18.4,
    )
    audit_2 = _seed_sample_audit(
        audit_id="audit-plain-2",
        repo_full_name="acme/billing-worker",
        with_meta_arbitration=False,
        latency_seconds=45.0,
    )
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
            first_wh = await client.post("/webhooks/github", content=raw_body, headers=wh_headers)
            assert first_wh.status_code == 202
            dup_wh = await client.post("/webhooks/github", content=raw_body, headers=wh_headers)
            assert dup_wh.status_code == 200
            assert dup_wh.json()["status"] == "ignored"
            assert await memory_queue.size() == 1

            # Global hub returns both repos
            hub_all = (await client.get("/api/v1/dashboard/hub", headers=_auth_headers())).json()
            assert hub_all["total_reviews"] == 2
            assert len(hub_all["recent_prs"]) == 2

            # ?repo= filtering scopes hub & observability to one repo
            hub_scoped = (
                await client.get(
                    "/api/v1/dashboard/hub",
                    params={"repo": "acme/payments-api"},
                    headers=_auth_headers(),
                )
            ).json()
            assert hub_scoped["repo_filter"] == "acme/payments-api"
            assert hub_scoped["total_reviews"] == 1
            assert len(hub_scoped["recent_prs"]) == 1
            assert hub_scoped["recent_prs"][0]["repo_full_name"] == "acme/payments-api"

            obs_scoped = (
                await client.get(
                    "/api/v1/observability",
                    params={"repo": "acme/billing-worker"},
                    headers=_auth_headers(),
                )
            ).json()
            assert obs_scoped["total_reviews"] == 1
            assert obs_scoped["median_latency_seconds"] == 45.0

            # Scrubbed audit check (CR_09)
            audit_resp = await client.get(
                f"/api/v1/reviews/{audit_1.audit_id}/audit",
                headers=_auth_headers(),
            )
            assert audit_resp.status_code == 200
            audit_data = audit_resp.json()
            serialized_audit = json.dumps(audit_data)
            assert "ghp_secret1234567890abcd" not in serialized_audit
            assert "raw_files" not in audit_data
            assert "rendered_diff" not in audit_data


async def test_repo_initialize_context_injection_on_demand_review_and_finding_actions(
    test_settings: MACQASSettings,
    memory_queue: InMemoryReviewQueue,
) -> None:
    mock_github = RepoCapableMockGitHubClient()
    mock_llm = ScriptedDebateLLMClient(
        cross_exam_mode="split_for_meta_arbitration",
        meta_verdict="accept",
        meta_confidence=0.89,
    )
    audit_store = AuditStore()
    repo_store = RepositoryContextStore()
    progress_store = ReviewProgressStore()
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
        repo_store=repo_store,
        progress_store=progress_store,
        commenter=GitHubCommenter(github_client=mock_github),
    )

    app = create_app(
        settings=test_settings,
        queue=memory_queue,
        orchestrator=orchestrator,
        audit_store=audit_store,
        repo_store=repo_store,
        progress_store=progress_store,
        github_client=mock_github,
    )

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Initialize repo on two branches via REST API (CR_09: zero raw source, zero OAuth token persisted)
            init_resp = await client.post(
                "/api/v1/repos/initialize",
                headers=_auth_headers(),
                json={
                    "repo_full_name": "acme/payments-api",
                    "branch": "main",
                    "default_branch": "main",
                    "github_access_token": "gho_ephemeral_user_token_never_stored",
                },
            )
            assert init_resp.status_code == 200
            profile = init_resp.json()
            assert profile["repo_full_name"] == "acme/payments-api"
            assert profile["branch"] == "main"
            assert profile["status"] == "initialized"
            assert profile["total_python_files"] == 3
            assert "fastapi" in profile["dependencies"]
            assert "redis" in profile["dependencies"]
            assert profile["python_requires"] == ">=3.11"
            dumped_profile = json.dumps(profile)
            assert "gho_ephemeral_user_token_never_stored" not in dumped_profile
            assert "ghp_secret_should_never_be_stored" not in dumped_profile
            assert "SELECT id, email" not in dumped_profile

            init_dev = await client.post(
                "/api/v1/repos/initialize",
                headers=_auth_headers(),
                json={
                    "repo_full_name": "acme/payments-api",
                    "branch": "develop",
                },
            )
            assert init_dev.status_code == 200
            assert init_dev.json()["branch"] == "develop"

            # Verify GET /api/v1/repos?repo= and branch-scoped GET /api/v1/repos/{owner}/{repo}?branch=
            repos_list = (
                await client.get(
                    "/api/v1/repos",
                    params={"repo": "acme/payments-api"},
                    headers=_auth_headers(),
                )
            ).json()
            assert len(repos_list) == 2
            assert {r["branch"] for r in repos_list} == {"main", "develop"}

            single_repo = (
                await client.get(
                    "/api/v1/repos/acme/payments-api",
                    params={"branch": "develop"},
                    headers=_auth_headers(),
                )
            ).json()
            assert single_repo["repo_full_name"] == "acme/payments-api"
            assert single_repo["branch"] == "develop"
            assert (
                await client.get("/api/v1/repos/acme/unknown-repo", headers=_auth_headers())
            ).status_code == 404

            # 2. Trigger async on-demand consensus review for PR #42 (returns 202 queued immediately)
            review_resp = await client.post(
                "/api/v1/repos/acme/payments-api/prs/42/review",
                headers=_auth_headers(),
                json={
                    "branch": "main",
                    "github_access_token": "gho_ephemeral_user_token_never_stored",
                },
            )
            assert review_resp.status_code == 202
            queued = review_resp.json()
            assert queued["status"] == "queued"
            review_id = queued["review_id"]
            assert review_id

            # Poll live progress endpoint until background task completes
            progress_data: dict[str, Any] = {}
            for _ in range(100):
                prog_resp = await client.get(
                    f"/api/v1/reviews/{review_id}/progress",
                    headers=_auth_headers(),
                )
                assert prog_resp.status_code == 200
                progress_data = prog_resp.json()
                if progress_data["stage"] in ("completed", "failed"):
                    break
                await asyncio.sleep(0.01)

            assert progress_data["stage"] == "completed", f"Unexpected progress: {progress_data}"
            assert progress_data["percentage"] == 100
            assert progress_data["step_index"] == 5
            assert progress_data["audit_id"] == review_id
            event_stages = {ev["stage"] for ev in progress_data["events"]}
            assert "round_1_analysis" in event_stages
            assert "consensus_voting" in event_stages
            assert "completed" in event_stages

            # PR-scoped progress endpoint returns latest snapshot for PR #42
            pr_prog_resp = await client.get(
                "/api/v1/repos/acme/payments-api/prs/42/progress",
                headers=_auth_headers(),
            )
            assert pr_prog_resp.status_code == 200
            assert pr_prog_resp.json()["review_id"] == review_id
            assert pr_prog_resp.json()["stage"] == "completed"

            # Fetch full structured debate audit payload
            audit_resp = await client.get(
                f"/api/v1/reviews/{review_id}/audit",
                headers=_auth_headers(),
            )
            assert audit_resp.status_code == 200
            audit_data = audit_resp.json()
            assert audit_data["repo_full_name"] == "acme/payments-api"
            assert audit_data["pr_number"] == 42
            assert audit_data["auto_posted_count"] == 1
            assert audit_data["human_review_count"] == 1
            assert audit_data["total_tokens_used"] <= 100_000

            # Full structured readable debate transcript fields
            assert len(audit_data["round_1"]) >= 2
            first_r1 = audit_data["round_1"][0]
            assert first_r1["agent_role"] in ("security", "performance", "clean_code")
            assert first_r1["title"]
            assert first_r1["file_path"] == "app/repositories/user_repo.py"
            assert first_r1["line_start"] >= 1

            assert len(audit_data["cross_examination"]) >= 1
            first_ce = audit_data["cross_examination"][0]
            assert first_ce["speaker_agent"] in ("security", "performance", "clean_code")
            assert first_ce["target_claim_id"]
            assert first_ce["stance"] in ("corroborate", "rebut", "refine")
            assert "confidence_delta" in first_ce

            assert len(audit_data["consensus"]) == len(audit_data["decisions"])
            assert len(audit_data["meta_arbitration"]) == 1
            assert audit_data["meta_arbitration"][0]["verdict"] == "accept"
            assert audit_data["meta_arbitration"][0]["rationale"]

            # PR Overview & All-Agent Final Comments (3 core agents + Meta-Agent since arbitration triggered)
            overview = audit_data["pr_overview"]
            assert overview["overall_verdict"] == "changes_requested"
            assert overview["risk_level"] == "high"
            assert overview["summary"]
            assert len(overview["key_highlights"]) >= 2

            final_comments = audit_data["agent_final_comments"]
            assert [c["agent"] for c in final_comments] == [
                "security",
                "performance",
                "clean_code",
                "meta_agent",
            ]
            for fc in final_comments:
                assert fc["stance"] in ("approve", "comment", "request_changes")
                assert fc["final_comment"]
                assert 0.0 <= fc["confidence"] <= 1.0
            clean_comment = next(c for c in final_comments if c["agent"] == "clean_code")
            assert clean_comment["issues_raised"] == 1
            assert clean_comment["final_comment"]

            # Verify Repository Context Profile was injected into Round 1 agent prompts!
            assert any("Repository Context Profile:" in req.user_prompt for req in mock_llm.requests)
            assert any("fastapi" in req.user_prompt for req in mock_llm.requests)

            # 3. Approve & post the 0.5-0.8 human-review finding to GitHub
            human_finding = next(
                d for d in audit_data["decisions"] if d["routing"] == "human_review"
            )
            post_finding_resp = await client.post(
                f"/api/v1/reviews/{audit_data['audit_id']}/findings/{human_finding['finding_id']}/post",
                headers=_auth_headers(),
                json={"note": "Verified valid memory risk."},
            )
            assert post_finding_resp.status_code == 200
            assert post_finding_resp.json()["status"] == "approved_posted"
            assert post_finding_resp.json()["finding"]["human_action_status"] == "approved_posted"
            assert len(mock_github.posted_reviews) == 2

            # 4. Dismiss a finding in the audit trail
            other_finding = audit_data["decisions"][0]
            dismiss_resp = await client.post(
                f"/api/v1/reviews/{audit_data['audit_id']}/findings/{other_finding['finding_id']}/dismiss",
                headers=_auth_headers(),
                json={"reason": "Tracked in follow-up hardening ticket."},
            )
            assert dismiss_resp.status_code == 200
            assert dismiss_resp.json()["status"] == "dismissed"
            assert dismiss_resp.json()["finding"]["human_action_status"] == "dismissed"


async def test_sqlite_persistence_survives_simulated_restart_and_enforces_cr09(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "subdir" / "macqas_state.db"
    mock_github = RepoCapableMockGitHubClient()

    # Boot 1: initialize two branches and save an audit record
    store_boot_1 = SQLiteStateStore(db_path)
    repo_store_1 = RepositoryContextStore(sqlite_store=store_boot_1)
    audit_store_1 = AuditStore(sqlite_store=store_boot_1)

    prof_main = await initialize_repository_profile(
        repo_full_name="acme/payments-api",
        default_branch="main",
        github_client=mock_github,
        webhook_ready=True,
    )
    prof_dev = await initialize_repository_profile(
        repo_full_name="acme/payments-api",
        default_branch="develop",
        github_client=mock_github,
        webhook_ready=True,
    )
    repo_store_1.upsert(prof_main)
    repo_store_1.upsert(prof_dev)

    sample_audit = _seed_sample_audit(audit_id="audit-persist-1", repo_full_name="acme/payments-api")
    audit_store_1.record_audit(sample_audit)
    audit_store_1.update_finding_action(
        audit_id="audit-persist-1",
        finding_id="cluster-1",
        action_status="approved_posted",
        note="Verified after restart.",
    )

    # CR_09 guard: SQLiteStateStore refuses forbidden raw-source or token keys
    with pytest.raises(ValueError, match="CR_09"):
        store_boot_1.upsert_repo_profile(
            "acme/payments-api",
            "main",
            "2026-12-30T00:00:00+00:00",
            {"repo_full_name": "acme/payments-api", "raw_files": ["secret code"]},
        )

    store_boot_1.close()

    # Boot 2: fresh store instances reading the exact same SQLite file
    store_boot_2 = SQLiteStateStore(db_path)
    repo_store_2 = RepositoryContextStore(sqlite_store=store_boot_2)
    audit_store_2 = AuditStore(sqlite_store=store_boot_2)

    reloaded_all = repo_store_2.list_all(repo_full_name="acme/payments-api")
    assert len(reloaded_all) == 2
    assert {p.branch for p in reloaded_all} == {"main", "develop"}

    reloaded_dev = repo_store_2.get("acme/payments-api", branch="develop")
    assert reloaded_dev is not None
    assert reloaded_dev.branch == "develop"
    assert "fastapi" in reloaded_dev.dependencies

    reloaded_audit = audit_store_2.get_audit("audit-persist-1")
    assert reloaded_audit is not None
    assert reloaded_audit.repo_full_name == "acme/payments-api"
    assert reloaded_audit.decisions[0].human_action_status == "approved_posted"
    store_boot_2.close()

    # Inspect raw SQLite rows directly to guarantee CR_09 compliance (zero raw source / secrets)
    conn = sqlite3.connect(str(db_path))
    try:
        all_rows_text = ""
        for table in ("initialized_repos", "consensus_audits", "webhook_events"):
            rows = conn.execute(f"SELECT * FROM {table}").fetchall()
            all_rows_text += json.dumps(rows)
        assert "SELECT id, email" not in all_rows_text
        assert "class UserRepository" not in all_rows_text
        assert "ghp_secret" not in all_rows_text
        assert "gho_" not in all_rows_text
    finally:
        conn.close()


def test_clean_pr_audit_emits_ready_overview_all_three_agent_comments_and_scrubs_pii() -> None:
    from src.agents.schemas import AgentReviewResult, DebateRoundRecord, DebateTranscript
    from src.consensus.audit import build_consensus_audit_record
    from src.consensus.engine import ConsensusOutcome

    transcript = DebateTranscript(
        rounds=[
            DebateRoundRecord(
                round_number=1,
                new_claims=[],
                responses=[],
                max_confidence_shift=0.0,
                tokens_estimated=1_200,
                converged=True,
                convergence_reason="No claims raised in Round 1.",
            )
        ],
        final_claims=[],
        all_responses=[],
        total_tokens_estimated=1_200,
        converged=True,
        convergence_reason="No claims raised in Round 1.",
        rounds_executed=1,
    )
    agent_results = {
        AgentRole.SECURITY: AgentReviewResult(
            agent_role=AgentRole.SECURITY,
            summary="No OWASP issues; scrubbed alice@example.com and ghp_secret1234567890abcd.",
            findings=[],
        ),
        AgentRole.PERFORMANCE: AgentReviewResult(
            agent_role=AgentRole.PERFORMANCE,
            summary="Performance review completed.",
            findings=[],
        ),
        AgentRole.CLEAN_CODE: AgentReviewResult(
            agent_role=AgentRole.CLEAN_CODE,
            summary="Clean code review completed.",
            findings=[],
        ),
    }

    audit = build_consensus_audit_record(
        job_id="job-clean-1",
        repo_full_name="acme/payments-api",
        pr_number=99,
        head_sha="1111111abcdef",
        pr_title="Add helper docstring",
        latency_seconds=4.2,
        token_budget_limit=100_000,
        transcript=transcript,
        outcome=ConsensusOutcome(),
        agent_results=agent_results,
        included_files=["app/helpers.py"],
    )

    assert audit.pr_overview.overall_verdict == "ready_to_merge"
    assert audit.pr_overview.risk_level == "low"
    assert "app/helpers.py" in " ".join(audit.pr_overview.key_highlights)

    assert [c.agent for c in audit.agent_final_comments] == [
        "security",
        "performance",
        "clean_code",
    ]
    assert all(c.stance == "approve" for c in audit.agent_final_comments)
    assert all(c.issues_raised == 0 for c in audit.agent_final_comments)
    assert all(len(c.final_comment) > 20 for c in audit.agent_final_comments)

    dumped = json.dumps(audit.model_dump(mode="json"))
    assert "alice@example.com" not in dumped
    assert "ghp_secret1234567890abcd" not in dumped


async def test_public_external_repo_persists_read_only_dry_run_review_and_delete(
    test_settings: MACQASSettings,
    memory_queue: InMemoryReviewQueue,
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "public_repos_state.db"
    sqlite_store = SQLiteStateStore(db_path)
    audit_store = AuditStore(sqlite_store=sqlite_store)
    repo_store = RepositoryContextStore(sqlite_store=sqlite_store)
    progress_store = ReviewProgressStore()
    mock_github = RepoCapableMockGitHubClient()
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
        repo_store=repo_store,
        progress_store=progress_store,
        commenter=GitHubCommenter(github_client=mock_github),
    )

    app = create_app(
        settings=test_settings,
        queue=memory_queue,
        orchestrator=orchestrator,
        audit_store=audit_store,
        repo_store=repo_store,
        progress_store=progress_store,
        github_client=mock_github,
    )

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Initialize external public repo as read_only_public
            init_resp = await client.post(
                "/api/v1/repos/initialize",
                headers=_auth_headers(),
                json={
                    "repo_full_name": "pallets/flask",
                    "branch": "main",
                    "access_mode": "read_only_public",
                    "is_external": True,
                    "github_access_token": "gho_public_rate_limit_token_never_stored",
                },
            )
            assert init_resp.status_code == 200
            profile = init_resp.json()
            assert profile["access_mode"] == "read_only_public"
            assert profile["is_external"] is True
            assert profile["webhook_ready"] is False
            assert "gho_public_rate_limit_token_never_stored" not in json.dumps(profile)

            # 2. Trigger review with publish_to_github omitted (auto-defaults to False for read_only_public)
            review_resp = await client.post(
                "/api/v1/repos/pallets/flask/prs/101/review",
                headers=_auth_headers(),
                json={
                    "branch": "main",
                    "publish_to_github": False,
                    "github_access_token": "gho_public_rate_limit_token_never_stored",
                },
            )
            assert review_resp.status_code == 202
            queued = review_resp.json()
            assert queued["publish_to_github"] is False
            review_id = queued["review_id"]

            progress_data: dict[str, Any] = {}
            for _ in range(100):
                prog = await client.get(
                    f"/api/v1/reviews/{review_id}/progress",
                    headers=_auth_headers(),
                )
                assert prog.status_code == 200
                progress_data = prog.json()
                if progress_data["stage"] in ("completed", "failed"):
                    break
                await asyncio.sleep(0.01)

            assert progress_data["stage"] == "completed"
            # Zero GitHub comments or reviews posted!
            assert len(mock_github.posted_reviews) == 0
            assert len(mock_github.posted_comments) == 0

            # Full consensus audit saved with ready_dashboard_only markers
            audit_data = (
                await client.get(f"/api/v1/reviews/{review_id}/audit", headers=_auth_headers())
            ).json()
            assert audit_data["publish_to_github"] is False
            assert audit_data["final_routing_outcome"] == "ready_dashboard_only"
            assert audit_data["inline_comments_posted"] == 0
            assert audit_data["pr_overview"]["overall_verdict"] == "changes_requested"
            assert len(audit_data["agent_final_comments"]) == 4
            auto_decisions = [d for d in audit_data["decisions"] if d["routing"] == "auto_post_inline"]
            assert len(auto_decisions) == 1
            assert auto_decisions[0]["human_action_status"] == "ready_dashboard_only"

            # 3. Verify persistence across simulated restart before deleting
            sqlite_store_reloaded = SQLiteStateStore(db_path)
            repo_store_reloaded = RepositoryContextStore(sqlite_store=sqlite_store_reloaded)
            persisted = repo_store_reloaded.get("pallets/flask", branch="main")
            assert persisted is not None
            assert persisted.access_mode == "read_only_public"
            assert persisted.is_external is True
            sqlite_store_reloaded.close()

            # 4. DELETE /api/v1/repos/{owner}/{repo} removes external repo cleanly
            del_resp = await client.delete(
                "/api/v1/repos/pallets/flask",
                headers=_auth_headers(),
            )
            assert del_resp.status_code == 200
            assert del_resp.json()["status"] == "removed"
            assert del_resp.json()["deleted_count"] == 1
            assert (
                await client.get("/api/v1/repos/pallets/flask", headers=_auth_headers())
            ).status_code == 404

    sqlite_store.close()


def test_agent_final_comments_and_overview_strip_raw_json_and_fenced_blocks() -> None:
    from src.agents.schemas import AgentReviewResult, DebateRoundRecord, DebateTranscript
    from src.consensus.audit import (
        AuditAgentFinalComment,
        AuditPROverview,
        build_consensus_audit_record,
    )
    from src.consensus.engine import ConsensusOutcome

    # 1. Direct AuditAgentFinalComment sanitization on raw JSON string & ```json fenced string
    raw_json_comment = AuditAgentFinalComment(
        agent="security",
        stance="approve",
        final_comment=(
            '{"final_comment": "No SQL injection or auth bypass issues found.", '
            '"points": ["All SQL queries use parameterized placeholders.", "Auth middleware verified."]}'
        ),
        issues_raised=0,
        confidence=0.95,
    )
    fenced_json_comment = AuditAgentFinalComment(
        agent="performance",
        stance="comment",
        final_comment=(
            '```json\n{"summary": "Nested loop in sync_orders() causes O(n^2) lookup on line 42.", '
            '"key_points": ["Convert existing_ids list to a set.", "Avoid blocking sleep in async handler."]}\n```'
        ),
        issues_raised=1,
        confidence=0.84,
    )
    dict_overview = AuditPROverview(
        summary='```json\n{"summary": "Clean refactor with one performance optimization opportunity."}\n```',
        overall_verdict="needs_minor_fixes",
        risk_level="medium",
        key_highlights=['{"message": "Reviewed app/services/orders.py cleanly."}'],
    )

    for item in (raw_json_comment, fenced_json_comment):
        assert "{" not in item.final_comment
        assert "}" not in item.final_comment
        assert "```" not in item.final_comment
        assert '"final_comment":' not in item.final_comment
        assert '"summary":' not in item.final_comment
        assert len(item.key_points) >= 2
        for pt in item.key_points:
            assert "{" not in pt and "}" not in pt and "```" not in pt

    assert raw_json_comment.final_comment == "No SQL injection or auth bypass issues found."
    assert "All SQL queries use parameterized placeholders." in raw_json_comment.key_points
    assert "O(n^2) lookup on line 42" in fenced_json_comment.final_comment
    assert "Convert existing_ids list to a set." in fenced_json_comment.key_points

    assert dict_overview.summary == "Clean refactor with one performance optimization opportunity."
    assert "{" not in dict_overview.summary and "```" not in dict_overview.summary
    assert dict_overview.key_highlights == ["Reviewed app/services/orders.py cleanly."]

    # 2. End-to-end build_consensus_audit_record with raw JSON / fenced summaries from LLM agents
    transcript = DebateTranscript(
        rounds=[
            DebateRoundRecord(
                round_number=1,
                new_claims=[],
                responses=[],
                max_confidence_shift=0.0,
                tokens_estimated=900,
                converged=True,
                convergence_reason="No claims raised in Round 1.",
            )
        ],
        final_claims=[],
        all_responses=[],
        total_tokens_estimated=900,
        converged=True,
        convergence_reason="No claims raised in Round 1.",
        rounds_executed=1,
    )
    agent_results = {
        AgentRole.SECURITY: AgentReviewResult(
            agent_role=AgentRole.SECURITY,
            summary='```json\n{"final_comment": "No OWASP issues found.", "points": ["No injection vectors."]}\n```',
            findings=[],
        ),
        AgentRole.PERFORMANCE: AgentReviewResult(
            agent_role=AgentRole.PERFORMANCE,
            summary='{"summary": "No O(n^2) bottlenecks found.", "points": ["Async I/O verified."]}',
            findings=[],
        ),
        AgentRole.CLEAN_CODE: AgentReviewResult(
            agent_role=AgentRole.CLEAN_CODE,
            summary="Clean code review completed.",
            findings=[],
        ),
    }
    audit = build_consensus_audit_record(
        job_id="job-json-strip",
        repo_full_name="acme/payments-api",
        pr_number=77,
        head_sha="abcdef012345",
        pr_title="Cleanup handlers",
        latency_seconds=2.5,
        token_budget_limit=100_000,
        transcript=transcript,
        outcome=ConsensusOutcome(),
        agent_results=agent_results,
    )
    for fc in audit.agent_final_comments:
        assert "{" not in fc.final_comment
        assert "}" not in fc.final_comment
        assert "```" not in fc.final_comment
        assert '"final_comment":' not in fc.final_comment
        assert len(fc.key_points) >= 1
        for pt in fc.key_points:
            assert "{" not in pt and "}" not in pt and "```" not in pt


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

            dumped = json.dumps(data)
            assert "test-llm-key" not in dumped
            assert "test-github-token" not in dumped
            assert TEST_WEBHOOK_SECRET not in dumped
            assert INTERNAL_TOKEN not in dumped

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

            assert (
                await client.put(
                    "/api/v1/config/consensus",
                    headers=_auth_headers(),
                    json={"llm_api_key": "sk-should-be-rejected"},
                )
            ).status_code == 422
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
