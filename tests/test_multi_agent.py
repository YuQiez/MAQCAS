"""Unit tests for BaseAgent, PerformanceAgent, CleanCodeAgent, Ollama adapter, and SessionMemory."""

from __future__ import annotations

import json

import httpx
import pytest
from pydantic import ValidationError

from src.agents.base import BaseAgent
from src.agents.clean_code_agent import CLEAN_CODE_AGENT_SYSTEM_PROMPT, CleanCodeAgent
from src.agents.llm_client import CommercialLLMClient, DeterministicLLMRequest
from src.agents.performance_agent import PERFORMANCE_AGENT_SYSTEM_PROMPT, PerformanceAgent
from src.agents.schemas import (
    AgentFinding,
    AgentReviewResult,
    AgentRole,
    Severity,
)
from src.agents.security_agent import SecurityAgent
from src.config.settings import MACQASSettings
from src.orchestrator.memory import SessionMemory
from src.parser.diff_parser import normalize_and_budget_pr_files
from tests.conftest import (
    SAMPLE_VULNERABLE_PATCH,
    SAMPLE_VULNERABLE_PYTHON_SOURCE,
    MockDeterministicLLMClient,
)

SAMPLE_PERF_AND_CLEAN_SOURCE = """\
import time


async def sync_orders(orders: list[dict], existing_ids: list[int]):
    results = []
    for order in orders:
        if order["id"] in existing_ids:
            time.sleep(1)
            try:
                results.append(order["id"])
            except:
                pass
    return results
"""

SAMPLE_PERF_AND_CLEAN_PATCH = """\
@@ -1,4 +1,13 @@
+import time
+
+
+async def sync_orders(orders: list[dict], existing_ids: list[int]):
+    results = []
+    for order in orders:
+        if order["id"] in existing_ids:
+            time.sleep(1)
+            try:
+                results.append(order["id"])
+            except:
+                pass
+    return results
"""


def _build_perf_clean_context():
    return normalize_and_budget_pr_files(
        repo_full_name="acme/orders-service",
        pr_number=88,
        head_sha="fedcba9876543210",
        raw_files=[
            {
                "filename": "app/services/orders.py",
                "status": "added",
                "additions": 13,
                "deletions": 0,
                "changes": 13,
                "patch": SAMPLE_PERF_AND_CLEAN_PATCH,
            }
        ],
        file_contents={"app/services/orders.py": SAMPLE_PERF_AND_CLEAN_SOURCE},
    )


def test_agent_finding_validates_line_bounds_and_role() -> None:
    finding = AgentFinding(
        claim="Blocking sleep inside async coroutine",
        file_path="app/services/orders.py",
        line_start=8,
        line_end=8,
        severity=Severity.HIGH,
        confidence=0.93,
        evidence="L8: + time.sleep(1)",
        agent_role=AgentRole.PERFORMANCE,
    )
    assert finding.line_range.start == 8
    assert finding.line_range.end == 8

    with pytest.raises(ValidationError):
        AgentFinding(
            claim="Inverted range",
            file_path="app/services/orders.py",
            line_start=12,
            line_end=8,
            severity=Severity.MEDIUM,
            confidence=0.8,
            evidence="L8-L12",
            agent_role=AgentRole.PERFORMANCE,
        )

    with pytest.raises(ValidationError):
        AgentFinding(
            claim="Invalid role",
            file_path="app/services/orders.py",
            line_start=1,
            line_end=2,
            severity=Severity.LOW,
            confidence=0.5,
            evidence="L1",
            agent_role="unknown_role",  # type: ignore[arg-type]
        )


async def test_performance_agent_produces_validated_findings_and_enforces_determinism(
    test_settings: MACQASSettings,
) -> None:
    assert "blocking i/o" in PERFORMANCE_AGENT_SYSTEM_PROMPT.lower()
    assert "algorithmic complexity" in PERFORMANCE_AGENT_SYSTEM_PROMPT.lower()

    payload = {
        "summary": "Detected blocking sleep in async function and O(n*m) list lookup.",
        "findings": [
            {
                "claim": "Linear list membership scan inside loop (O(n*m))",
                "file_path": "app/services/orders.py",
                "line_start": 6,
                "line_end": 7,
                "severity": "medium",
                "confidence": 0.89,
                "evidence": 'L7: + if order["id"] in existing_ids:',
                "remediation": "Convert `existing_ids` to a `set` before the loop.",
                "rule_id": "PERF-DATA-STRUCT",
                "agent_role": "performance",
            },
            {
                "claim": "Blocking time.sleep() inside async function",
                "file_path": "app/services/orders.py",
                "line_start": 8,
                "line_end": 8,
                "severity": "high",
                "confidence": 0.97,
                "evidence": "L8: + time.sleep(1)",
                "remediation": "Replace `time.sleep(1)` with `await asyncio.sleep(1)`.",
                "rule_id": "PERF-BLOCKING-IO",
                "agent_role": "performance",
            },
        ],
    }
    mock_llm = MockDeterministicLLMClient(response_payload=payload)
    agent = PerformanceAgent(llm_client=mock_llm, settings=test_settings)
    assert isinstance(agent, BaseAgent)

    result = await agent.analyze(_build_perf_clean_context())

    assert isinstance(result, AgentReviewResult)
    assert result.agent_role == AgentRole.PERFORMANCE
    assert [f.severity for f in result.findings] == [Severity.HIGH, Severity.MEDIUM]
    assert all(f.agent_role == AgentRole.PERFORMANCE for f in result.findings)
    assert len(mock_llm.requests) == 1
    assert mock_llm.requests[0].temperature == 0.0
    assert mock_llm.requests[0].do_sample is False
    assert mock_llm.requests[0].seed == 42


async def test_clean_code_agent_produces_validated_findings_and_rejects_bad_output(
    test_settings: MACQASSettings,
) -> None:
    assert "PEP 8" in CLEAN_CODE_AGENT_SYSTEM_PROMPT
    assert "nesting" in CLEAN_CODE_AGENT_SYSTEM_PROMPT.lower()

    payload = {
        "summary": "Detected bare except clause swallowing system exceptions.",
        "findings": [
            {
                "claim": "Bare except clause catches BaseException including KeyboardInterrupt",
                "file_path": "app/services/orders.py",
                "line_start": 11,
                "line_end": 12,
                "severity": "medium",
                "confidence": 0.94,
                "evidence": "L11: + except:\nL12: + pass",
                "remediation": "Catch specific exception types and log or handle them explicitly.",
                "rule_id": "PEP8-E722",
                "agent_role": "clean_code",
            }
        ],
    }
    mock_llm = MockDeterministicLLMClient(response_payload=payload)
    agent = CleanCodeAgent(llm_client=mock_llm, settings=test_settings)
    assert isinstance(agent, BaseAgent)

    result = await agent.analyze(_build_perf_clean_context())
    assert result.agent_role == AgentRole.CLEAN_CODE
    assert len(result.findings) == 1
    assert result.findings[0].rule_id == "PEP8-E722"
    assert result.findings[0].line_start == 11
    assert result.findings[0].line_end == 12

    # Rejects malformed JSON consistently via BaseAgent
    bad_json_agent = CleanCodeAgent(
        llm_client=MockDeterministicLLMClient(response_payload="{broken json"),
        settings=test_settings,
    )
    with pytest.raises(ValueError, match="non-JSON"):
        await bad_json_agent.analyze(_build_perf_clean_context())

    # Rejects inverted line ranges consistently via AgentFinding schema
    bad_range_agent = CleanCodeAgent(
        llm_client=MockDeterministicLLMClient(
            response_payload={
                "summary": "Bad range",
                "findings": [
                    {
                        "claim": "Deep nesting",
                        "file_path": "app/services/orders.py",
                        "line_start": 12,
                        "line_end": 5,
                        "severity": "low",
                        "confidence": 0.8,
                        "evidence": "L5-L12",
                        "agent_role": "clean_code",
                    }
                ],
            }
        ),
        settings=test_settings,
    )
    with pytest.raises(ValidationError):
        await bad_range_agent.analyze(_build_perf_clean_context())


async def test_security_agent_inherits_base_agent_and_converts_to_unified_result(
    test_settings: MACQASSettings,
) -> None:
    mock_llm = MockDeterministicLLMClient()
    agent = SecurityAgent(llm_client=mock_llm, settings=test_settings)
    assert isinstance(agent, BaseAgent)

    context = normalize_and_budget_pr_files(
        repo_full_name="acme/payments-api",
        pr_number=42,
        head_sha="abcdef1234567",
        raw_files=[
            {
                "filename": "app/repositories/user_repo.py",
                "status": "modified",
                "patch": SAMPLE_VULNERABLE_PATCH,
            }
        ],
        file_contents={"app/repositories/user_repo.py": SAMPLE_VULNERABLE_PYTHON_SOURCE},
    )

    unified = await agent.analyze_as_agent_result(context)
    assert unified.agent_role == AgentRole.SECURITY
    assert len(unified.findings) == 1
    assert unified.findings[0].claim == "SQL Injection via f-string interpolation"
    assert unified.findings[0].file_path == "app/repositories/user_repo.py"
    assert unified.findings[0].line_start == 6
    assert unified.findings[0].line_end == 7
    assert unified.findings[0].agent_role == AgentRole.SECURITY


async def test_commercial_llm_client_supports_local_ollama_deterministic_endpoint() -> None:
    captured_path = ""
    captured_body: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal captured_path, captured_body
        captured_path = request.url.path
        captured_body = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "model": "qwen2.5-coder:14b",
                "message": {
                    "role": "assistant",
                    "content": json.dumps({"summary": "No issues found.", "findings": []}),
                },
                "prompt_eval_count": 410,
                "eval_count": 35,
            },
        )

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(base_url="http://localhost:11434", transport=transport) as http_client:
        client = CommercialLLMClient(
            api_key="",
            api_base_url="http://localhost:11434",
            http_client=http_client,
            provider="ollama",
        )
        response = await client.complete_json(
            DeterministicLLMRequest(
                system_prompt="System prompt",
                user_prompt="User diff",
                model="qwen2.5-coder:14b",
                temperature=0.0,
                top_p=1.0,
                do_sample=False,
                seed=42,
                max_output_tokens=2048,
            )
        )

    assert captured_path == "/api/chat"
    assert captured_body["stream"] is False
    assert captured_body["format"] == "json"
    assert captured_body["options"] == {
        "temperature": 0.0,
        "top_p": 1.0,
        "seed": 42,
        "num_predict": 2048,
    }
    assert response.prompt_tokens == 410
    assert response.completion_tokens == 35
    assert response.total_tokens == 445


def test_session_memory_builds_detached_snapshot_and_wipes_transient_state_cr09() -> None:
    context = _build_perf_clean_context()
    memory = SessionMemory(
        job_id="job-mem-1",
        repo_full_name="acme/orders-service",
        pr_number=88,
        head_sha="fedcba9876543210",
    )
    memory.raw_files = [{"filename": "app/services/orders.py", "patch": SAMPLE_PERF_AND_CLEAN_PATCH}]
    memory.file_contents = {"app/services/orders.py": SAMPLE_PERF_AND_CLEAN_SOURCE}
    memory.set_parsed_context(context)
    memory.record_agent_result(
        AgentReviewResult(
            agent_role=AgentRole.PERFORMANCE,
            summary="Blocking sleep detected.",
            findings=[
                AgentFinding(
                    claim="Blocking sleep in async path",
                    file_path="app/services/orders.py",
                    line_start=8,
                    line_end=8,
                    severity=Severity.HIGH,
                    confidence=0.95,
                    evidence="L8: + time.sleep(1)",
                    agent_role=AgentRole.PERFORMANCE,
                )
            ],
            model_used="gpt-4o-mini",
            tokens_estimated=500,
        )
    )

    snapshot = memory.build_multi_agent_result(model_used="gpt-4o-mini", deterministic_seed=42)
    memory.wipe()

    # Transient SessionMemory is completely cleared (CR_09).
    assert memory.cleaned is True
    assert memory.raw_files == []
    assert memory.file_contents == {}
    assert memory.parsed_context is None
    assert memory.agent_results == {}
    assert memory.findings == []
    assert memory.comment_body is None
    assert context.rendered_diff == ""
    assert context.files == []

    # Returned snapshot remains intact for callers.
    assert len(snapshot.findings) == 1
    assert snapshot.findings[0].claim == "Blocking sleep in async path"
