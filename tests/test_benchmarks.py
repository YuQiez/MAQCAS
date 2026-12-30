"""Unit & integration tests for MACQAS Automated Benchmark Suite (Public Repo & Dataset Modes)."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from pathlib import Path
from typing import Any

import httpx

from src.agents.clean_code_agent import CleanCodeAgent
from src.agents.llm_client import DeterministicLLMRequest, DeterministicLLMResponse
from src.agents.performance_agent import PerformanceAgent
from src.agents.security_agent import SecurityAgent
from src.config.settings import MACQASSettings
from src.consensus.audit import AuditStore
from src.consensus.config import ConsensusConfig
from src.consensus.engine import ConsensusEngine
from src.consensus.meta_agent import MetaAgent
from src.evaluation.benchmark_service import BenchmarkStore
from src.evaluation.dataset_loader import (
    list_builtin_datasets,
    load_builtin_dataset,
    parse_uploaded_dataset,
)
from src.evaluation.metrics import compute_line_iou
from src.evaluation.sast_runner import SastBanditRunner
from src.fulfillment.commenter import GitHubCommenter
from src.ingestion.queue import InMemoryReviewQueue
from src.main import create_app
from src.orchestrator.debate import DebateEngine
from src.orchestrator.progress import ReviewProgressStore
from src.orchestrator.runner import ReviewOrchestrator
from src.parser.repo_context import RepositoryContextStore
from src.storage.sqlite_store import SQLiteStateStore
from tests.test_dashboard import INTERNAL_TOKEN, RepoCapableMockGitHubClient, _auth_headers
from tests.test_debate_consensus import ScriptedDebateLLMClient


class BenchmarkScriptedLLMClient(ScriptedDebateLLMClient):
    """Scripted deterministic LLM supporting both Single-LLM baseline and MACQAS multi-agent debate."""

    def __init__(self) -> None:
        super().__init__(
            cross_exam_mode="split_for_meta_arbitration",
            meta_verdict="accept",
            meta_confidence=0.89,
        )

    async def complete_json(self, request: DeterministicLLMRequest) -> DeterministicLLMResponse:
        # Handle Single-LLM monolithic baseline requests with 1 true finding + 1 hallucinated finding
        if "single-pass static Python code reviewer" in request.system_prompt:
            self.requests.append(request)
            if "app/safe_users.py" in request.user_prompt or "benign" in request.user_prompt:
                payload = {"summary": "No issues found.", "findings": []}
            elif "app/users.py" in request.user_prompt:
                payload = {
                    "summary": "Found SQL injection and one speculative note.",
                    "findings": [
                        {
                            "file_path": "app/users.py",
                            "start_line": 5,
                            "end_line": 6,
                            "category": "security",
                            "severity": "high",
                            "confidence": 0.90,
                            "message": "SQL injection via f-string interpolation",
                        },
                        {
                            "file_path": "app/users.py",
                            "start_line": 99,
                            "end_line": 100,
                            "category": "performance",
                            "severity": "low",
                            "confidence": 0.80,
                            "message": "Speculative out-of-diff hallucinated finding",
                        },
                    ],
                }
            else:
                payload = {
                    "summary": "Found SQL injection and one speculative warning.",
                    "findings": [
                        {
                            "file_path": "app/repositories/user_repo.py",
                            "start_line": 6,
                            "end_line": 7,
                            "category": "security",
                            "severity": "high",
                            "confidence": 0.91,
                            "message": "SQL injection via f-string interpolation",
                        },
                        {
                            "file_path": "app/repositories/user_repo.py",
                            "start_line": 88,
                            "end_line": 89,
                            "category": "clean_code",
                            "severity": "low",
                            "confidence": 0.82,
                            "message": "Hallucinated non-existent line issue",
                        },
                    ],
                }
            return DeterministicLLMResponse(
                content=json.dumps(payload),
                model=request.model,
                prompt_tokens=300,
                completion_tokens=120,
                total_tokens=420,
            )

        # For dataset sec-001 (app/users.py), return exact ground-truth lines for MACQAS agents
        if "app/users.py" in request.user_prompt and "Cross-Examination Round:" not in request.user_prompt and "Cluster ID:" not in request.user_prompt:
            self.requests.append(request)
            if "Security Agent" in request.system_prompt:
                payload = {
                    "summary": "Detected SQL injection in app/users.py.",
                    "findings": [
                        {
                            "finding": "SQL injection via f-string interpolation",
                            "file": "app/users.py",
                            "line_range": {"start": 5, "end": 6},
                            "severity": "high",
                            "confidence": 0.95,
                            "cwe_id": "CWE-89",
                            "owasp_category": "A03:2021-Injection",
                            "evidence": "L5: query = f'SELECT ...'",
                            "remediation": "Use bound SQL placeholders.",
                        }
                    ],
                }
            else:
                payload = {"summary": "No issues found.", "findings": []}
            return DeterministicLLMResponse(
                content=json.dumps(payload),
                model=request.model,
                prompt_tokens=250,
                completion_tokens=90,
                total_tokens=340,
            )

        if "app/safe_users.py" in request.user_prompt and "Cross-Examination Round:" not in request.user_prompt and "Cluster ID:" not in request.user_prompt:
            self.requests.append(request)
            return DeterministicLLMResponse(
                content=json.dumps({"summary": "Clean PR.", "findings": []}),
                model=request.model,
                prompt_tokens=200,
                completion_tokens=40,
                total_tokens=240,
            )

        return await super().complete_json(request)


def test_builtin_curated_dataset_has_20_samples_and_parses_jsonl() -> None:
    catalog = list_builtin_datasets()
    assert any(ds.dataset_id == "synthetic_python_prs" for ds in catalog)
    synth = next(ds for ds in catalog if ds.dataset_id == "synthetic_python_prs")
    assert synth.sample_count == 20
    assert synth.clean_samples == 4

    samples = load_builtin_dataset("synthetic_python_prs")
    assert len(samples) == 20
    assert samples[0].sample_id == "sec-001"
    assert samples[0].ground_truth[0].cwe == "CWE-89"

    # Also test JSONL SecurityEval-style upload without explicit unified diff
    jsonl_payload = (
        '{"id": "se-001", "file_path": "demo.py", "code": "import pickle\\npickle.loads(data)\\n", '
        '"cwe": "CWE-502", "vulnerable_line": 2}\n'
    )
    uploaded = parse_uploaded_dataset(jsonl_payload)
    assert len(uploaded) == 1
    assert uploaded[0].sample_id == "se-001"
    assert "@@" in uploaded[0].diff
    assert uploaded[0].ground_truth[0].cwe == "CWE-502"

    # Also test BigCodeBench JSONL format (code_prompt + canonical_solution)
    bcb_jsonl = json.dumps(
        {
            "task_id": "BigCodeBench/0",
            "instruct_prompt": "Calculates average absolute differences.",
            "code_prompt": "import itertools\ndef task_func(numbers):\n",
            "canonical_solution": "    return sum(numbers)\n",
        }
    )
    bcb_samples = parse_uploaded_dataset(bcb_jsonl + "\n")
    assert len(bcb_samples) == 1
    assert bcb_samples[0].sample_id == "BigCodeBench/0"
    assert "def task_func" in bcb_samples[0].file_content
    assert "return sum(numbers)" in bcb_samples[0].file_content
    assert "@@" in bcb_samples[0].diff


def test_line_iou_calculation() -> None:
    assert compute_line_iou(5, 6, 5, 6) == 1.0
    assert compute_line_iou(5, 6, 6, 7) == round(1 / 3, 4)
    assert compute_line_iou(5, 8, 6, 7) == 0.5
    assert compute_line_iou(1, 2, 10, 12) == 0.0


async def test_sast_runner_cleans_up_temp_files_in_finally_cr09() -> None:
    observed_dir: list[Path] = []

    async def fake_bandit(tmp_dir: Path) -> list[dict[str, Any]]:
        observed_dir.append(tmp_dir)
        assert tmp_dir.exists()
        target_file = tmp_dir / "app/users.py"
        assert target_file.exists()
        return [
            {
                "test_id": "B608",
                "issue_severity": "HIGH",
                "issue_confidence": "HIGH",
                "line_number": 5,
                "line_range": [5, 6],
                "issue_text": "SQL injection vector detected.",
                "filename": str(target_file),
            }
        ]

    runner = SastBanditRunner(executor=fake_bandit)
    findings, latency = await runner.run(
        item_key="sec-001",
        file_contents={"app/users.py": "query = f'SELECT * FROM u WHERE x={a}'\n"},
        valid_lines_by_file={"app/users.py": {5, 6}},
    )
    assert latency >= 0.0
    assert len(findings) == 1
    assert findings[0].system == "sast"
    assert findings[0].grounded_in_diff is True
    assert observed_dir and not observed_dir[0].exists()


async def test_public_repo_benchmark_read_only_sqlite_audit_and_exports(
    test_settings: MACQASSettings,
    memory_queue: InMemoryReviewQueue,
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "benchmarks.db"
    sqlite_store = SQLiteStateStore(str(db_path))
    audit_store = AuditStore(sqlite_store=sqlite_store)
    repo_store = RepositoryContextStore(sqlite_store=sqlite_store)
    benchmark_store = BenchmarkStore(sqlite_store=sqlite_store)
    progress_store = ReviewProgressStore()
    mock_github = RepoCapableMockGitHubClient()
    mock_llm = BenchmarkScriptedLLMClient()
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
        benchmark_store=benchmark_store,
        llm_client_override=mock_llm,
    )

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # Auth check
            assert (await client.get("/api/v1/benchmarks")).status_code == 401
            assert (await client.get("/api/v1/benchmarks", headers=_auth_headers("bad"))).status_code == 403

            # 1. Start Public Repo benchmark in strictly read-only mode
            start_resp = await client.post(
                "/api/v1/benchmarks/run",
                headers=_auth_headers(),
                json={
                    "repo_full_name": "pallets/flask",
                    "branch": "main",
                    "pr_numbers": [42],
                    "systems": ["sast", "single_llm", "macqas"],
                    "github_access_token": "gho_bench_ephemeral_token_never_saved",
                },
            )
            assert start_resp.status_code == 202
            run_id = start_resp.json()["run_id"]

            # 2. Poll live progress until completed
            progress_data: dict[str, Any] = {}
            for _ in range(100):
                p = await client.get(f"/api/v1/benchmarks/{run_id}/progress", headers=_auth_headers())
                assert p.status_code == 200
                progress_data = p.json()
                if progress_data["status"] in ("completed", "failed"):
                    break
                await asyncio.sleep(0.01)

            assert progress_data["status"] == "completed", f"Progress: {progress_data}"
            assert progress_data["completed_prs"] == 1
            assert progress_data["total_prs"] == 1

            # Verify strictly read-only: ZERO comments or reviews posted to GitHub!
            assert len(mock_github.posted_reviews) == 0
            assert len(mock_github.posted_comments) == 0

            # 3. Inspect full report
            report = (await client.get(f"/api/v1/benchmarks/{run_id}", headers=_auth_headers())).json()
            assert set(report["aggregate_metrics"].keys()) == {"sast", "single_llm", "macqas"}
            assert report["aggregate_metrics"]["macqas"]["median_within_sla"] is True
            assert report["aggregate_metrics"]["macqas"]["within_token_budget"] is True

            # 4. Human audit findings and verify Precision, Hallucination Rate, Reduction %, and Kappa
            single_findings = [f for f in report["findings"] if f["system"] == "single_llm"]
            macqas_findings = [f for f in report["findings"] if f["system"] == "macqas"]
            assert len(single_findings) == 2
            assert len(macqas_findings) >= 1

            # Single-LLM: 1 supported, 1 hallucinated -> HR = 50%
            await client.post(
                f"/api/v1/benchmarks/{run_id}/findings/{single_findings[0]['finding_id']}/audit",
                headers=_auth_headers(),
                json={"label": "supported"},
            )
            await client.post(
                f"/api/v1/benchmarks/{run_id}/findings/{single_findings[1]['finding_id']}/audit",
                headers=_auth_headers(),
                json={"label": "hallucinated"},
            )
            # MACQAS: all findings supported -> HR = 0%, Hallucination Reduction = +100%
            last_audit_resp: dict[str, Any] = {}
            for mf in macqas_findings:
                resp = await client.post(
                    f"/api/v1/benchmarks/{run_id}/findings/{mf['finding_id']}/audit",
                    headers=_auth_headers(),
                    json={"label": "supported"},
                )
                assert resp.status_code == 200
                last_audit_resp = resp.json()

            agg = last_audit_resp["aggregate_metrics"]
            assert agg["single_llm"]["hallucination_rate"] == 0.5
            assert agg["single_llm"]["precision"] == 0.5
            assert agg["macqas"]["hallucination_rate"] == 0.0
            assert agg["macqas"]["precision"] == 1.0
            assert agg["macqas"]["hallucination_reduction_pct"] == 100.0
            assert agg["macqas"]["cohens_kappa"] is not None
            assert agg["macqas"]["ece"] is not None
            assert agg["macqas"]["brier_score"] is not None

            # 5. CSV & Markdown export endpoints
            csv_resp = await client.get(
                f"/api/v1/benchmarks/{run_id}/export",
                params={"format": "csv"},
                headers=_auth_headers(),
            )
            assert csv_resp.status_code == 200
            assert "hallucination_reduction_pct" in csv_resp.text
            assert "macqas" in csv_resp.text

            md_resp = await client.get(
                f"/api/v1/benchmarks/{run_id}/export",
                params={"format": "markdown"},
                headers=_auth_headers(),
            )
            assert md_resp.status_code == 200
            assert "| System | Median Latency |" in md_resp.text
            assert "MACQAS Multi-Agent" in md_resp.text

            # 6. Verify SQLite persistence across restart & CR_09 compliance (no raw code / tokens)
            reloaded_sql = SQLiteStateStore(str(db_path))
            reloaded_store = BenchmarkStore(sqlite_store=reloaded_sql)
            persisted = reloaded_store.get_run(run_id)
            assert persisted is not None
            assert persisted.status == "completed"
            assert persisted.aggregate_metrics["macqas"].hallucination_reduction_pct == 100.0
            reloaded_sql.close()

            conn = sqlite3.connect(str(db_path))
            try:
                rows_text = json.dumps(conn.execute("SELECT * FROM benchmark_runs").fetchall())
                assert "gho_bench_ephemeral_token_never_saved" not in rows_text
                assert "class UserRepository" not in rows_text
            finally:
                conn.close()

    sqlite_store.close()


async def test_dataset_benchmark_mode_computes_precision_recall_f1_iou_kappa_ece_brier(
    test_settings: MACQASSettings,
    memory_queue: InMemoryReviewQueue,
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "dataset_bench.db"
    sqlite_store = SQLiteStateStore(str(db_path))
    benchmark_store = BenchmarkStore(sqlite_store=sqlite_store)
    mock_github = RepoCapableMockGitHubClient()
    mock_llm = BenchmarkScriptedLLMClient()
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
        audit_store=AuditStore(sqlite_store=sqlite_store),
        repo_store=RepositoryContextStore(sqlite_store=sqlite_store),
        progress_store=ReviewProgressStore(),
        commenter=GitHubCommenter(github_client=mock_github),
    )

    app = create_app(
        settings=test_settings,
        queue=memory_queue,
        orchestrator=orchestrator,
        benchmark_store=benchmark_store,
        github_client=mock_github,
        llm_client_override=mock_llm,
    )

    # Upload 2-sample subset (1 vulnerable SQL injection + 1 clean benign PR)
    all_samples = load_builtin_dataset("synthetic_python_prs")
    subset = [
        all_samples[0].model_dump(mode="json"),   # sec-001 (app/users.py)
        all_samples[16].model_dump(mode="json"),  # benign-001 (app/safe_users.py)
    ]

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            ds_list = (await client.get("/api/v1/benchmarks/datasets", headers=_auth_headers())).json()
            assert any(d["dataset_id"] == "synthetic_python_prs" for d in ds_list)

            start_resp = await client.post(
                "/api/v1/benchmarks/run-dataset",
                headers=_auth_headers(),
                json={
                    "dataset_name": "synthetic-2-slice",
                    "uploaded_json": json.dumps(subset),
                    "max_samples": 2,
                    "systems": ["sast", "single_llm", "macqas"],
                },
            )
            assert start_resp.status_code == 202
            run_id = start_resp.json()["run_id"]

            for _ in range(100):
                p = (await client.get(f"/api/v1/benchmarks/{run_id}/progress", headers=_auth_headers())).json()
                if p["status"] in ("completed", "failed"):
                    break
                await asyncio.sleep(0.01)

            report = (await client.get(f"/api/v1/benchmarks/{run_id}", headers=_auth_headers())).json()
            assert report["status"] == "completed"
            assert report["mode"] == "dataset"
            assert len(report["per_pr"]) == 2

            mac = report["aggregate_metrics"]["macqas"]
            sll = report["aggregate_metrics"]["single_llm"]
            assert mac["precision"] == 1.0
            assert mac["recall"] == 1.0
            assert mac["f1_score"] == 1.0
            assert mac["mean_iou"] == 1.0
            assert mac["hallucination_rate"] == 0.0
            assert mac["cohens_kappa"] == 1.0
            assert mac["ece"] is not None
            assert mac["brier_score"] is not None

            # Single-LLM had 1 true match + 1 out-of-diff hallucination -> precision 0.5, HR 0.5
            assert sll["precision"] == 0.5
            assert sll["hallucination_rate"] == 0.5
            assert mac["hallucination_reduction_pct"] == 100.0

            # CR_09: Raw uploaded source/diff must NEVER be persisted in SQLite
            conn = sqlite3.connect(str(db_path))
            try:
                rows_text = json.dumps(conn.execute("SELECT * FROM benchmark_runs").fetchall())
                assert "def find_user" not in rows_text
                assert "def get_active_users" not in rows_text
            finally:
                conn.close()

    sqlite_store.close()


async def test_reasoning_model_empty_content_triggers_deterministic_retry_cr03() -> None:
    """Reproduces qwen3.5:9b exhausting max_tokens inside reasoning_content (leaving content='')."""
    from src.agents.llm_client import CommercialLLMClient

    seen_payloads: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen_payloads.append(body)
        if len(seen_payloads) == 1:
            return httpx.Response(
                200,
                json={
                    "model": "qwen3.5:9b",
                    "choices": [
                        {
                            "index": 0,
                            "finish_reason": "length",
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "reasoning_content": "Thinking Process:\n1. Analyzing SQL query...",
                            },
                        }
                    ],
                    "usage": {"prompt_tokens": 400, "completion_tokens": 2048, "total_tokens": 2448},
                },
            )
        return httpx.Response(
            200,
            json={
                "model": "qwen3.5:9b",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {
                            "role": "assistant",
                            "content": '{"summary": "Detected SQL injection.", "findings": []}',
                        },
                    }
                ],
                "usage": {"prompt_tokens": 430, "completion_tokens": 90, "total_tokens": 520},
            },
        )

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport, base_url="http://mock-llm") as http_client:
        client = CommercialLLMClient(
            api_key="test-key",
            api_base_url="http://mock-llm",
            http_client=http_client,
        )
        res = await client.complete_json(
            DeterministicLLMRequest(
                system_prompt="Return JSON.",
                user_prompt="Analyze diff.",
                model="qwen3.5:9b",
                temperature=0.0,
                do_sample=False,
                seed=42,
                max_output_tokens=2048,
            )
        )

    assert len(seen_payloads) == 2
    assert seen_payloads[0]["max_tokens"] == 2048
    assert seen_payloads[1]["max_tokens"] == 4096
    assert seen_payloads[1]["temperature"] == 0.0
    assert seen_payloads[1]["seed"] == 42
    assert "Detected SQL injection." in res.content


async def test_truncated_json_and_partial_agent_parse_error_do_not_drop_sec001_findings(
    test_settings: MACQASSettings,
) -> None:
    """Reproduces exact bench-c27d0f7386 sec-001/sec-006 truncated JSON & single-agent failure modes."""
    from src.agents.base import _try_parse_json_object
    from src.parser.diff_parser import normalize_and_budget_pr_files

    # 1. Exact truncated Round 2 cross-exam JSON from bench-c27d0f7386 sec-001
    truncated_cross_exam = (
        '{   "responses": [     {       "claim_id": "claim-2",       "stance": "corroborate", '
        '      "adjusted_confidence": 1.0,       "rationale": "The diff explicitly shows a regression fr'
    )
    recovered_ce = _try_parse_json_object(truncated_cross_exam)
    assert recovered_ce is not None
    assert recovered_ce["responses"][0]["claim_id"] == "claim-2"
    assert recovered_ce["responses"][0]["stance"] == "corroborate"

    # 2. Exact truncated Round 1 finding JSON from bench-c27d0f7386 sec-006
    truncated_r1 = (
        '{"summary": "Detected SQL injection.", "findings": ['
        '{"finding": "SQL injection via f-string", "file": "app/users.py", '
        '"line_range": {"start": 5, "end": 6}, "severity": "high", "confidence": 0.95, '
        '"evidence": "L5: query = f\'SELECT\'"}, {"finding": "Cut off mid'
    )
    recovered_r1 = _try_parse_json_object(truncated_r1)
    assert recovered_r1 is not None
    assert len(recovered_r1["findings"]) >= 1
    assert recovered_r1["findings"][0]["finding"] == "SQL injection via f-string"

    # 3. End-to-end sec-001 debate where CleanCode fails with empty content and Round 2 truncates:
    #    MACQAS must preserve SecurityAgent's valid SQL injection finding instead of returning 0!
    class FlakyPeerLLMClient:
        async def complete_json(self, request: DeterministicLLMRequest) -> DeterministicLLMResponse:
            if "Cross-Examination Round:" in request.user_prompt:
                return DeterministicLLMResponse(
                    content=truncated_cross_exam.replace("claim-2", "claim-1"),
                    model=request.model,
                    total_tokens=210,
                )
            if "Security Agent" in request.system_prompt:
                return DeterministicLLMResponse(
                    content=json.dumps(
                        {
                            "summary": "Detected SQL injection in app/users.py.",
                            "findings": [
                                {
                                    "finding": "SQL injection via f-string interpolation",
                                    "file": "app/users.py",
                                    "line_range": {"start": 5, "end": 6},
                                    "severity": "high",
                                    "confidence": 0.95,
                                    "cwe_id": "CWE-89",
                                    "owasp_category": "A03:2021-Injection",
                                    "evidence": "L5: query = f'SELECT ...'",
                                }
                            ],
                        }
                    ),
                    model=request.model,
                    total_tokens=320,
                )
            if "Clean Code Agent" in request.system_prompt:
                raise ValueError("LLM response choice contained empty content.")
            return DeterministicLLMResponse(
                content=json.dumps({"summary": "No performance issues.", "findings": []}),
                model=request.model,
                total_tokens=180,
            )

        async def close(self) -> None:
            return None

    sec_001 = load_builtin_dataset("synthetic_python_prs")[0]
    flaky_llm = FlakyPeerLLMClient()
    debate = DebateEngine(max_rounds=3, token_budget=test_settings.token_budget)
    consensus = ConsensusEngine(
        config=ConsensusConfig(),
        meta_agent=MetaAgent(llm_client=flaky_llm, settings=test_settings),
    )
    context = normalize_and_budget_pr_files(
        repo_full_name="dataset/synthetic_python_prs",
        pr_number=1,
        head_sha="dataset0000000",
        raw_files=[{"filename": sec_001.file_path, "status": "modified", "patch": sec_001.diff}],
        file_contents={sec_001.file_path: sec_001.file_content},
    )

    agents = [
        SecurityAgent(llm_client=flaky_llm, settings=test_settings),
        PerformanceAgent(llm_client=flaky_llm, settings=test_settings),
        CleanCodeAgent(llm_client=flaky_llm, settings=test_settings),
    ]
    _, transcript = await debate.run_debate(agents=agents, context=context)
    outcome = await consensus.evaluate(
        claims=transcript.final_claims,
        responses=transcript.all_responses,
    )
    accepted = outcome.auto_post_findings + outcome.human_review_findings
    assert len(accepted) == 1
    assert accepted[0].finding.file_path == "app/users.py"
    assert accepted[0].finding.line_start == 5
    assert accepted[0].finding.line_end == 6


async def test_bench_c60f7af565_cross_domain_dedup_tight_span_grounding_and_timeout_isolation(
    test_settings: MACQASSettings,
) -> None:
    """Reproduces exact bench-c60f7af565 issues: duplicate cross-domain clones, span widening, ungrounded lines, and single-agent timeout."""
    from src.agents.schemas import AgentFinding, AgentRole, Severity
    from src.consensus.clustering import cluster_claims
    from src.parser.diff_parser import normalize_and_budget_pr_files

    # 1. Cross-domain duplicates from bench-c60f7af565 perf-004 (L2-3 Performance + L1-3 CleanCode + L3-4 Security)
    #    must merge into 1 cluster keeping PerformanceAgent's exact tight L2-3 span (not widened to L1-4!).
    perf_claim = AgentFinding(
        claim_id="claim-1",
        claim="Removed LIMIT 500 and replaced cursor iteration with .fetchall(), causing O(n) memory load",
        file_path="app/export.py",
        line_start=2,
        line_end=3,
        severity=Severity.CRITICAL,
        confidence=0.95,
        evidence="L2: rows = conn.execute(...).fetchall()",
        agent_role=AgentRole.PERFORMANCE,
    )
    clean_dup = AgentFinding(
        claim_id="claim-2",
        claim="LIMIT 500 clause removed from query - changes semantics and could cause memory issues",
        file_path="app/export.py",
        line_start=1,
        line_end=3,
        severity=Severity.MEDIUM,
        confidence=0.87,
        evidence="L2: fetchall()",
        agent_role=AgentRole.CLEAN_CODE,
    )
    sec_dup = AgentFinding(
        claim_id="claim-3",
        claim="Removal of SQL LIMIT clause exposes all rows without pagination protection",
        file_path="app/export.py",
        line_start=3,
        line_end=4,
        severity=Severity.MEDIUM,
        confidence=0.80,
        evidence="L3: return rows",
        agent_role=AgentRole.SECURITY,
    )
    clusters = cluster_claims([perf_claim, clean_dup, sec_dup], similarity_threshold=0.8)
    assert len(clusters) == 1
    assert clusters[0].canonical_claim.agent_role == AgentRole.PERFORMANCE
    assert clusters[0].line_start == 2
    assert clusters[0].line_end == 3
    assert compute_line_iou(clusters[0].line_start, clusters[0].line_end, 2, 3) == 1.0

    # 2. Strict grounding filter discards out-of-diff claims + single-agent ReadTimeout does not abort PR
    sec_001 = load_builtin_dataset("synthetic_python_prs")[0]
    context = normalize_and_budget_pr_files(
        repo_full_name="dataset/synthetic_python_prs",
        pr_number=1,
        head_sha="dataset0000000",
        raw_files=[{"filename": sec_001.file_path, "status": "modified", "patch": sec_001.diff}],
        file_contents={sec_001.file_path: sec_001.file_content},
    )

    class TimeoutAndUngroundedLLM:
        async def complete_json(self, request: DeterministicLLMRequest) -> DeterministicLLMResponse:
            if "Cross-Examination Round:" in request.user_prompt:
                return DeterministicLLMResponse(
                    content=json.dumps(
                        {
                            "responses": [
                                {
                                    "claim_id": "claim-1",
                                    "stance": "corroborate",
                                    "adjusted_confidence": 0.94,
                                    "rationale": "Confirmed SQL injection.",
                                }
                            ],
                            "new_claims": [],
                        }
                    ),
                    model=request.model,
                    total_tokens=160,
                )
            if "Security Agent" in request.system_prompt:
                return DeterministicLLMResponse(
                    content=json.dumps(
                        {
                            "summary": "Found SQL injection.",
                            "findings": [
                                {
                                    "finding": "SQL injection via f-string",
                                    "file": "app/users.py",
                                    "line_range": {"start": 5, "end": 6},
                                    "severity": "high",
                                    "confidence": 0.96,
                                    "cwe_id": "CWE-89",
                                    "evidence": "L5: query = f'SELECT ...'",
                                },
                                {
                                    "finding": "Hallucinated line 99 issue",
                                    "file": "app/users.py",
                                    "line_range": {"start": 99, "end": 100},
                                    "severity": "low",
                                    "confidence": 0.85,
                                    "evidence": "L99: imaginary code",
                                },
                            ],
                        }
                    ),
                    model=request.model,
                    total_tokens=280,
                )
            if "Performance Agent" in request.system_prompt:
                raise httpx.ReadTimeout("Simulated slow GPU timeout on single agent")
            return DeterministicLLMResponse(
                content=json.dumps({"summary": "Clean.", "findings": []}),
                model=request.model,
                total_tokens=120,
            )

        async def close(self) -> None:
            return None

    llm = TimeoutAndUngroundedLLM()
    debate = DebateEngine(max_rounds=3, token_budget=test_settings.token_budget)
    consensus = ConsensusEngine(
        config=ConsensusConfig(),
        meta_agent=MetaAgent(llm_client=llm, settings=test_settings),
    )
    agents = [
        SecurityAgent(llm_client=llm, settings=test_settings),
        PerformanceAgent(llm_client=llm, settings=test_settings),
        CleanCodeAgent(llm_client=llm, settings=test_settings),
    ]
    _, transcript = await debate.run_debate(agents=agents, context=context)
    # Hallucinated L99-100 claim was stripped before cross-exam; Performance timeout didn't crash PR
    assert len(transcript.final_claims) == 1
    assert transcript.final_claims[0].line_start == 5
    assert transcript.final_claims[0].line_end == 6
    assert transcript.rounds_executed == 2  # Fast-path early convergence at Round 2

    outcome = await consensus.evaluate(
        claims=transcript.final_claims,
        responses=transcript.all_responses,
    )
    assert len(outcome.auto_post_findings) == 1
    assert outcome.meta_arbitrations_triggered == 0


async def test_benchmark_pause_resume_stop_partial_metrics_cr09_and_409_conflict(
    test_settings: MACQASSettings,
    memory_queue: InMemoryReviewQueue,
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "control_bench.db"
    sqlite_store = SQLiteStateStore(str(db_path))
    benchmark_store = BenchmarkStore(sqlite_store=sqlite_store)
    mock_github = RepoCapableMockGitHubClient()
    consensus_cfg = ConsensusConfig()

    # Gate lets us pause deterministically after the 1st sample completes
    item1_done = asyncio.Event()
    allow_item1_finish = asyncio.Event()

    class GatedLLMClient(BenchmarkScriptedLLMClient):
        def __init__(self) -> None:
            super().__init__()
            self.single_calls = 0

        async def complete_json(self, request: DeterministicLLMRequest) -> DeterministicLLMResponse:
            if "single-pass static Python code reviewer" in request.system_prompt:
                self.single_calls += 1
                if self.single_calls == 1:
                    item1_done.set()
                    await allow_item1_finish.wait()
            return await super().complete_json(request)

    gated_llm = GatedLLMClient()
    orchestrator = ReviewOrchestrator(
        settings=test_settings,
        github_client=mock_github,
        security_agent=SecurityAgent(llm_client=gated_llm, settings=test_settings),
        performance_agent=PerformanceAgent(llm_client=gated_llm, settings=test_settings),
        clean_code_agent=CleanCodeAgent(llm_client=gated_llm, settings=test_settings),
        debate_engine=DebateEngine(
            max_rounds=consensus_cfg.max_debate_rounds,
            confidence_shift_threshold=consensus_cfg.convergence_confidence_delta,
            token_budget=test_settings.token_budget,
        ),
        consensus_engine=ConsensusEngine(
            config=consensus_cfg,
            meta_agent=MetaAgent(llm_client=gated_llm, settings=test_settings),
        ),
        audit_store=AuditStore(sqlite_store=sqlite_store),
        repo_store=RepositoryContextStore(sqlite_store=sqlite_store),
        progress_store=ReviewProgressStore(),
        commenter=GitHubCommenter(github_client=mock_github),
    )

    app = create_app(
        settings=test_settings,
        queue=memory_queue,
        orchestrator=orchestrator,
        benchmark_store=benchmark_store,
        github_client=mock_github,
        llm_client_override=gated_llm,
    )

    all_samples = load_builtin_dataset("synthetic_python_prs")
    two_samples = [
        all_samples[0].model_dump(mode="json"),   # sec-001
        all_samples[16].model_dump(mode="json"),  # benign-001
    ]

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # --- Scenario A: Pause -> verify halted -> Resume -> Completed -> 409 on terminal ---
            start_a = await client.post(
                "/api/v1/benchmarks/run-dataset",
                headers=_auth_headers(),
                json={
                    "dataset_name": "pause-resume-test",
                    "uploaded_json": json.dumps(two_samples),
                    "max_samples": 2,
                    "systems": ["single_llm"],
                },
            )
            assert start_a.status_code == 202
            run_a = start_a.json()["run_id"]

            await asyncio.wait_for(item1_done.wait(), timeout=2.0)
            pause_resp = await client.post(f"/api/v1/benchmarks/{run_a}/pause", headers=_auth_headers())
            assert pause_resp.status_code == 200
            assert pause_resp.json()["status"] == "paused"

            # Let item 1 finish; loop must halt at checkpoint before item 2
            allow_item1_finish.set()
            await asyncio.sleep(0.05)
            prog_paused = (await client.get(f"/api/v1/benchmarks/{run_a}/progress", headers=_auth_headers())).json()
            assert prog_paused["status"] == "paused"
            assert prog_paused["completed_prs"] == 1
            assert gated_llm.single_calls == 1

            # Resume -> completes item 2
            resume_resp = await client.post(f"/api/v1/benchmarks/{run_a}/resume", headers=_auth_headers())
            assert resume_resp.status_code == 200
            assert resume_resp.json()["status"] == "running"

            for _ in range(100):
                p = (await client.get(f"/api/v1/benchmarks/{run_a}/progress", headers=_auth_headers())).json()
                if p["status"] in ("completed", "stopped", "failed"):
                    break
                await asyncio.sleep(0.01)
            assert p["status"] == "completed"
            assert gated_llm.single_calls == 2

            # Calling pause/resume/stop on an already-completed run MUST return 409 Conflict
            for action in ("pause", "resume", "stop"):
                conflict = await client.post(
                    f"/api/v1/benchmarks/{run_a}/{action}",
                    headers=_auth_headers(),
                )
                assert conflict.status_code == 409

            # --- Scenario B: Pause after item 1 -> Stop while paused -> partial metrics preserved + CR_09 ---
            item1_done.clear()
            allow_item1_finish.clear()
            gated_llm.single_calls = 0

            start_b = await client.post(
                "/api/v1/benchmarks/run-dataset",
                headers=_auth_headers(),
                json={
                    "dataset_name": "stop-while-paused-test",
                    "uploaded_json": json.dumps(two_samples),
                    "max_samples": 2,
                    "systems": ["single_llm"],
                },
            )
            assert start_b.status_code == 202
            run_b = start_b.json()["run_id"]

            await asyncio.wait_for(item1_done.wait(), timeout=2.0)
            assert (await client.post(f"/api/v1/benchmarks/{run_b}/pause", headers=_auth_headers())).status_code == 200
            allow_item1_finish.set()
            await asyncio.sleep(0.05)

            stop_resp = await client.post(f"/api/v1/benchmarks/{run_b}/stop", headers=_auth_headers())
            assert stop_resp.status_code == 200
            assert stop_resp.json()["status"] == "stopped"

            for _ in range(100):
                p = (await client.get(f"/api/v1/benchmarks/{run_b}/progress", headers=_auth_headers())).json()
                if p["status"] in ("completed", "stopped", "failed"):
                    break
                await asyncio.sleep(0.01)
            assert p["status"] == "stopped"

            report_b = (await client.get(f"/api/v1/benchmarks/{run_b}", headers=_auth_headers())).json()
            assert report_b["status"] == "stopped"
            assert len(report_b["per_pr"]) == 1
            assert report_b["aggregate_metrics"]["single_llm"]["precision"] == 0.5
            assert report_b["aggregate_metrics"]["single_llm"]["recall"] == 1.0
            assert report_b["aggregate_metrics"]["single_llm"]["hallucination_rate"] == 0.5

            # Control handle cleaned up & 409 on stopped run
            assert run_b not in app.state.benchmark_service._controls
            assert (await client.post(f"/api/v1/benchmarks/{run_b}/stop", headers=_auth_headers())).status_code == 409

            # CR_09: Zero raw source persisted in SQLite
            conn = sqlite3.connect(str(db_path))
            try:
                rows_text = json.dumps(conn.execute("SELECT * FROM benchmark_runs").fetchall())
                assert "def find_user" not in rows_text
            finally:
                conn.close()

    sqlite_store.close()
