"""Unit tests for the OWASP/CWE Security Agent and deterministic LLM client."""

from __future__ import annotations

import json

import httpx
import pytest
from pydantic import ValidationError

from src.agents.llm_client import CommercialLLMClient, DeterministicLLMRequest
from src.agents.schemas import LineRange, SecurityReviewResult, Severity
from src.agents.security_agent import SECURITY_AGENT_SYSTEM_PROMPT, SecurityAgent
from src.config.settings import MACQASSettings
from src.parser.diff_parser import normalize_and_budget_pr_files
from tests.conftest import (
    SAMPLE_VULNERABLE_PATCH,
    SAMPLE_VULNERABLE_PYTHON_SOURCE,
    MockDeterministicLLMClient,
)


def test_security_prompt_is_owasp_and_cwe_grounded() -> None:
    assert "OWASP Top 10" in SECURITY_AGENT_SYSTEM_PROMPT
    assert "CWE-89" in SECURITY_AGENT_SYSTEM_PROMPT
    assert "CWE-78" in SECURITY_AGENT_SYSTEM_PROMPT
    assert "CWE-502" in SECURITY_AGENT_SYSTEM_PROMPT
    assert "line_range" in SECURITY_AGENT_SYSTEM_PROMPT


def test_line_range_rejects_inverted_bounds() -> None:
    with pytest.raises(ValidationError):
        LineRange(start=10, end=5)


async def test_security_agent_enforces_deterministic_request_and_sorts_findings(
    test_settings: MACQASSettings,
) -> None:
    unsorted_response = {
        "summary": "Found two issues.",
        "findings": [
            {
                "finding": "Verbose error details",
                "file": "app/api.py",
                "line_range": {"start": 20, "end": 22},
                "severity": "low",
                "confidence": 0.75,
                "cwe_id": "CWE-209",
                "owasp_category": "A04:2021-Insecure Design",
                "evidence": "L20: + return str(exc)",
            },
            {
                "finding": "SQL Injection via f-string",
                "file": "app/repositories/user_repo.py",
                "line_range": {"start": 6, "end": 7},
                "severity": "critical",
                "confidence": 0.98,
                "cwe_id": "CWE-89",
                "owasp_category": "A03:2021-Injection",
                "evidence": 'L6: + query = f"SELECT ... {username}"',
                "remediation": "Use bound parameters.",
            },
        ],
    }
    mock_llm = MockDeterministicLLMClient(response_payload=unsorted_response)
    agent = SecurityAgent(llm_client=mock_llm, settings=test_settings)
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

    result = await agent.analyze(context)

    assert isinstance(result, SecurityReviewResult)
    assert len(mock_llm.requests) == 1
    sent = mock_llm.requests[0]
    assert sent.temperature == 0.0
    assert sent.do_sample is False
    assert sent.seed == 42
    assert "UserRepository.find_by_username" in sent.user_prompt
    assert [f.severity for f in result.findings] == [Severity.CRITICAL, Severity.LOW]


async def test_security_agent_rejects_malformed_json_output(
    test_settings: MACQASSettings,
) -> None:
    mock_llm = MockDeterministicLLMClient(response_payload="NOT VALID JSON")
    agent = SecurityAgent(llm_client=mock_llm, settings=test_settings)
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
    )

    with pytest.raises(ValueError, match="non-JSON"):
        await agent.analyze(context)


async def test_security_agent_coerces_dict_summary_and_nested_text_fields(
    test_settings: MACQASSettings,
) -> None:
    dict_summary_response = {
        "summary": {
            "files_modified": ["src/consensus/audit.py"],
            "notes": ["Handles zero total pairs gracefully"],
        },
        "findings": [
            {
                "finding": "SQL Injection via f-string",
                "file": "app/repositories/user_repo.py",
                "line_range": {"start": 6, "end": 7},
                "severity": "HIGH",
                "confidence": 0.91,
                "evidence": ["L6: query = f'SELECT ...'", "Unescaped user input"],
                "remediation": {"fix": "Use parameterized placeholders"},
            }
        ],
    }
    mock_llm = MockDeterministicLLMClient(response_payload=dict_summary_response)
    agent = SecurityAgent(llm_client=mock_llm, settings=test_settings)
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

    result = await agent.analyze(context)

    assert isinstance(result.summary, str)
    assert "src/consensus/audit.py" in result.summary
    assert "Handles zero total pairs gracefully" in result.summary
    assert len(result.findings) == 1
    assert "L6: query = f'SELECT ...'" in result.findings[0].evidence
    assert "parameterized placeholders" in result.findings[0].remediation


async def test_commercial_llm_client_sends_deterministic_payload() -> None:
    captured_body: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal captured_body
        captured_body = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "model": "gpt-4o-mini",
                "choices": [
                    {
                        "message": {
                            "content": json.dumps({"summary": "Clean PR.", "findings": []})
                        }
                    }
                ],
                "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
            },
        )

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(base_url="https://api.openai.com/v1", transport=transport) as http_client:
        client = CommercialLLMClient(api_key="sk-test", http_client=http_client)
        response = await client.complete_json(
            DeterministicLLMRequest(
                system_prompt="System prompt",
                user_prompt="User diff",
                model="gpt-4o-mini",
                temperature=0.0,
                top_p=1.0,
                do_sample=False,
                seed=42,
                max_output_tokens=1024,
            )
        )

    assert captured_body["temperature"] == 0.0
    assert captured_body["seed"] == 42
    assert captured_body["response_format"] == {"type": "json_object"}
    assert response.total_tokens == 120


async def test_security_agent_retries_deterministically_on_echoed_or_truncated_code_json(
    test_settings: MACQASSettings,
) -> None:
    """Reproduce local LLM echoing diff templates (`CLEAN_CODE_TEMPLATES`) and verify deterministic recovery."""

    class _EchoThenValidLLM:
        def __init__(self) -> None:
            self.requests: list[DeterministicLLMRequest] = []

        async def complete_json(self, request: DeterministicLLMRequest):
            from src.agents.llm_client import DeterministicLLMResponse

            self.requests.append(request)
            if len(self.requests) == 1:
                return DeterministicLLMResponse(
                    content=(
                        '```json\n{ "CLEAN_CODE_TEMPLATES": [ { "id": "bare_except", '
                        '"title": "Add config parser wrapper (bare except swallowing errors)", "code": "try:'
                    ),
                    model=request.model,
                    prompt_tokens=400,
                    completion_tokens=2048,
                    total_tokens=2448,
                    finish_reason="length",
                )
            return DeterministicLLMResponse(
                content=json.dumps(
                    {
                        "summary": "No concrete OWASP vulnerabilities introduced.",
                        "findings": [],
                    }
                ),
                model=request.model,
                prompt_tokens=300,
                completion_tokens=30,
                total_tokens=330,
                finish_reason="stop",
            )

        async def close(self) -> None:
            return None

    llm = _EchoThenValidLLM()
    agent = SecurityAgent(llm_client=llm, settings=test_settings)
    context = normalize_and_budget_pr_files(
        repo_full_name="acme/payments-api",
        pr_number=42,
        head_sha="abcdef1234567",
        raw_files=[
            {
                "filename": "scripts/generate_fault_injected_bigcodebench.py",
                "status": "added",
                "patch": "@@ -0,0 +1,3 @@\n+CLEAN_CODE_TEMPLATES = [\n+    {\"id\": \"bare_except\"}\n+]\n",
            },
            {
                "filename": "src/app.py",
                "status": "modified",
                "patch": SAMPLE_VULNERABLE_PATCH,
            },
        ],
    )
    # App source under src/ must be prioritized ahead of scripts/
    assert context.budget_report.included_files[0] == "src/app.py"

    result = await agent.analyze(context)

    assert len(llm.requests) == 2
    # CR_03: both calls strictly deterministic
    assert all(r.temperature == 0.0 and not r.do_sample and r.seed == 42 for r in llm.requests)
    assert "Do NOT echo" in llm.requests[0].user_prompt
    assert "STRICT FORMAT CORRECTION" in llm.requests[1].user_prompt
    assert result.findings == []
    assert "No concrete OWASP" in result.summary
