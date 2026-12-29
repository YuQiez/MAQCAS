"""Unit & integration tests for multi-agent orchestration, CR_07 budget, and inline PR comments + fallback."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from src.agents.clean_code_agent import CleanCodeAgent
from src.agents.llm_client import DeterministicLLMRequest, DeterministicLLMResponse
from src.agents.performance_agent import PerformanceAgent
from src.agents.schemas import (
    AgentFinding,
    AgentReviewResult,
    AgentRole,
    MultiAgentReviewResult,
    Severity,
)
from src.agents.security_agent import SecurityAgent
from src.config.settings import MACQASSettings
from src.fulfillment.commenter import GitHubCommenter
from src.fulfillment.formatter import (
    build_inline_review_comments,
    format_multi_agent_summary_comment,
)
from src.ingestion.models import ReviewJob
from src.ingestion.queue import InMemoryReviewQueue
from src.main import create_app
from src.orchestrator.memory import SessionMemory
from src.orchestrator.runner import ReviewOrchestrator
from src.parser.diff_parser import estimate_tokens, normalize_and_budget_pr_files
from src.parser.github_client import GitHubRestClient
from tests.conftest import (
    SAMPLE_VULNERABLE_PATCH,
    SAMPLE_VULNERABLE_PYTHON_SOURCE,
    MockGitHubClient,
)


class InlineMockGitHubClient(MockGitHubClient):
    """Mock GitHub client supporting `post_pr_review` inline comments and simulated 422 rejections."""

    def __init__(
        self,
        pr_files: list[dict[str, Any]] | None = None,
        file_contents: dict[str, str] | None = None,
        fail_on_inline_review: bool = False,
        fail_on_comment: bool = False,
    ) -> None:
        super().__init__(
            pr_files=pr_files,
            file_contents=file_contents,
            fail_on_comment=fail_on_comment,
        )
        self._fail_on_inline_review = fail_on_inline_review
        self.posted_reviews: list[dict[str, Any]] = []

    async def post_pr_review(
        self,
        repo_full_name: str,
        pr_number: int,
        commit_id: str,
        body: str,
        comments: list[dict[str, Any]],
        event: str = "COMMENT",
    ) -> dict[str, Any]:
        if self._fail_on_inline_review:
            request = httpx.Request(
                "POST",
                f"https://api.github.com/repos/{repo_full_name}/pulls/{pr_number}/reviews",
            )
            response = httpx.Response(
                422,
                request=request,
                json={"message": "Unprocessable Entity: line must be part of the diff"},
            )
            raise httpx.HTTPStatusError(
                "422 Unprocessable Entity",
                request=request,
                response=response,
            )
        record = {
            "id": len(self.posted_reviews) + 1,
            "repo_full_name": repo_full_name,
            "pr_number": pr_number,
            "commit_id": commit_id,
            "body": body,
            "comments": comments,
            "event": event,
        }
        self.posted_reviews.append(record)
        return record


class RoleRoutingMockLLMClient:
    """Mock deterministic LLM routing canned responses per specialized agent system prompt."""

    def __init__(self, fail_for_role: str | None = None) -> None:
        self._fail_for_role = fail_for_role
        self.requests: list[DeterministicLLMRequest] = []

    async def complete_json(self, request: DeterministicLLMRequest) -> DeterministicLLMResponse:
        self.requests.append(request)
        prompt_lower = request.system_prompt.lower()

        if "security agent" in prompt_lower:
            if self._fail_for_role == "security":
                raise RuntimeError("Simulated SecurityAgent LLM failure")
            payload: dict[str, Any] = {
                "summary": "Detected 1 SQL injection vulnerability.",
                "findings": [
                    {
                        "finding": "SQL Injection via f-string interpolation",
                        "file": "app/repositories/user_repo.py",
                        "line_range": {"start": 6, "end": 7},
                        "severity": "high",
                        "confidence": 0.96,
                        "cwe_id": "CWE-89",
                        "owasp_category": "A03:2021-Injection",
                        "evidence": 'L6: + query = f"SELECT ... {username}"',
                        "remediation": "Use parameterized query placeholders.",
                    }
                ],
            }
        elif "performance agent" in prompt_lower:
            if self._fail_for_role == "performance":
                raise RuntimeError("Simulated PerformanceAgent LLM failure")
            payload = {
                "summary": "Detected unbounded fetchall() on user query.",
                "findings": [
                    {
                        "claim": "Unbounded fetchall() loads full result set into memory",
                        "file_path": "app/repositories/user_repo.py",
                        "line_start": 7,
                        "line_end": 7,
                        "severity": "medium",
                        "confidence": 0.85,
                        "evidence": "L7: + return conn.execute(query).fetchall()",
                        "remediation": "Use `fetchone()` or apply a `LIMIT` clause.",
                        "rule_id": "PERF-MEMORY",
                        "agent_role": "performance",
                    }
                ],
            }
        else:
            if self._fail_for_role == "clean_code":
                raise RuntimeError("Simulated CleanCodeAgent LLM failure")
            payload = {
                "summary": "Detected missing return type annotation.",
                "findings": [
                    {
                        "claim": "Public repository method lacks explicit return type annotation",
                        "file_path": "app/repositories/user_repo.py",
                        "line_start": 5,
                        "line_end": 5,
                        "severity": "low",
                        "confidence": 0.82,
                        "evidence": "L5: def find_by_username(self, conn: sqlite3.Connection, username: str):",
                        "remediation": "Add explicit return type `-> list[tuple[int, str]]`.",
                        "rule_id": "CLEAN-TYPING",
                        "agent_role": "clean_code",
                    }
                ],
            }

        return DeterministicLLMResponse(
            content=json.dumps(payload),
            model=request.model,
            prompt_tokens=estimate_tokens(request.system_prompt) + estimate_tokens(request.user_prompt),
            completion_tokens=160,
            total_tokens=(
                estimate_tokens(request.system_prompt)
                + estimate_tokens(request.user_prompt)
                + 160
            ),
        )

    async def close(self) -> None:
        return None


async def test_github_rest_client_posts_inline_pr_review() -> None:
    captured_payload: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal captured_payload
        if request.url.path == "/repos/acme/api/pulls/42/reviews":
            captured_payload = json.loads(request.content.decode("utf-8"))
            return httpx.Response(200, json={"id": 321, "state": "COMMENTED"})
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(base_url="https://api.github.com", transport=transport) as http_client:
        client = GitHubRestClient(token="ghp_test", http_client=http_client)
        res = await client.post_pr_review(
            repo_full_name="acme/api",
            pr_number=42,
            commit_id="abcdef1234567",
            body="## Summary",
            comments=[{"path": "app.py", "side": "RIGHT", "line": 7, "body": "Fix SQLi"}],
        )

    assert res["id"] == 321
    assert captured_payload["commit_id"] == "abcdef1234567"
    assert captured_payload["event"] == "COMMENT"
    assert len(captured_payload["comments"]) == 1


def test_build_inline_review_comments_maps_single_multiline_and_unmapped_lines() -> None:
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

    findings = [
        AgentFinding(
            claim="SQL injection across two lines",
            file_path="app/repositories/user_repo.py",
            line_start=6,
            line_end=7,
            severity=Severity.HIGH,
            confidence=0.95,
            evidence="L6-L7",
            agent_role=AgentRole.SECURITY,
            cwe_id="CWE-89",
        ),
        AgentFinding(
            claim="Single-line context finding",
            file_path="app/repositories/user_repo.py",
            line_start=5,
            line_end=5,
            severity=Severity.LOW,
            confidence=0.8,
            evidence="L5: def find_by_username(...)",
            agent_role=AgentRole.CLEAN_CODE,
        ),
        AgentFinding(
            claim="Out-of-diff line finding",
            file_path="app/repositories/user_repo.py",
            line_start=99,
            line_end=101,
            severity=Severity.MEDIUM,
            confidence=0.7,
            evidence="L99: out of diff context",
            agent_role=AgentRole.PERFORMANCE,
        ),
    ]

    inline_comments, unmapped = build_inline_review_comments(findings, context)

    assert len(inline_comments) == 2
    assert len(unmapped) == 1
    assert unmapped[0].line_start == 99

    # First comment is multi-line (start_line=6, line=7, both RIGHT)
    assert inline_comments[0]["path"] == "app/repositories/user_repo.py"
    assert inline_comments[0]["start_line"] == 6
    assert inline_comments[0]["start_side"] == "RIGHT"
    assert inline_comments[0]["line"] == 7
    assert inline_comments[0]["side"] == "RIGHT"
    assert "[HIGH][SECURITY]" in inline_comments[0]["body"]

    # Second comment is single-line (no start_line)
    assert inline_comments[1]["line"] == 5
    assert "start_line" not in inline_comments[1]


async def test_commenter_falls_back_to_summary_comment_when_github_rejects_inline_position() -> None:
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
    finding = AgentFinding(
        claim="SQL Injection via f-string",
        file_path="app/repositories/user_repo.py",
        line_start=6,
        line_end=7,
        severity=Severity.HIGH,
        confidence=0.95,
        evidence="L6: query = f'SELECT ...'",
        agent_role=AgentRole.SECURITY,
        cwe_id="CWE-89",
    )
    multi_result = MultiAgentReviewResult(
        summary="Found 1 finding across 1 agent.",
        agent_results={
            AgentRole.SECURITY: AgentReviewResult(
                agent_role=AgentRole.SECURITY,
                summary="Found 1 SQLi.",
                findings=[finding],
            )
        },
        findings=[finding],
        model_used="gpt-4o-mini",
    )

    github_client = InlineMockGitHubClient(fail_on_inline_review=True)
    commenter = GitHubCommenter(github_client=github_client)

    fulfillment = await commenter.post_multi_agent_review(
        repo_full_name="acme/payments-api",
        pr_number=42,
        head_sha="abcdef1234567",
        result=multi_result,
        parsed_context=context,
    )

    assert fulfillment.used_fallback is True
    assert fulfillment.inline_comments_attempted == 1
    assert fulfillment.inline_comments_posted == 0
    assert len(github_client.posted_reviews) == 0
    assert len(github_client.posted_comments) == 1
    body = github_client.posted_comments[0]["body"]
    assert "Inline Comment Fallback" in body
    assert "SQL Injection via f-string" in body
    assert "### Security (1)" in body


async def test_multi_agent_orchestrator_runs_all_three_agents_posts_inline_and_cleans_memory(
    test_settings: MACQASSettings,
) -> None:
    cleaned_sessions: list[SessionMemory] = []
    mock_github = InlineMockGitHubClient()
    mock_llm = RoleRoutingMockLLMClient()

    orchestrator = ReviewOrchestrator(
        settings=test_settings,
        github_client=mock_github,
        security_agent=SecurityAgent(llm_client=mock_llm, settings=test_settings),
        performance_agent=PerformanceAgent(llm_client=mock_llm, settings=test_settings),
        clean_code_agent=CleanCodeAgent(llm_client=mock_llm, settings=test_settings),
        commenter=GitHubCommenter(github_client=mock_github),
        on_session_cleanup=cleaned_sessions.append,
    )

    job = ReviewJob(
        repo_full_name="acme/payments-api",
        pr_number=42,
        action="opened",
        head_sha="abcdef1234567890",
        base_sha="1234567890abcdef",
    )

    result = await orchestrator.process_job(job)

    assert isinstance(result, MultiAgentReviewResult)
    assert set(result.agent_results.keys()) == {
        AgentRole.SECURITY,
        AgentRole.PERFORMANCE,
        AgentRole.CLEAN_CODE,
    }
    assert len(result.findings) == 3
    assert [f.severity for f in result.findings] == [Severity.HIGH, Severity.MEDIUM, Severity.LOW]
    assert len(mock_llm.requests) == 3
    assert all(req.temperature == 0.0 and req.do_sample is False and req.seed == 42 for req in mock_llm.requests)

    # Inline review posted with categorized summary + 3 inline comments
    assert len(mock_github.posted_reviews) == 1
    review = mock_github.posted_reviews[0]
    assert "### Security (1)" in review["body"]
    assert "### Performance (1)" in review["body"]
    assert "### Clean Code (1)" in review["body"]
    assert len(review["comments"]) == 3

    # CR_09: Ephemeral SessionMemory completely wiped after completion
    assert orchestrator.active_session_count == 0
    assert len(cleaned_sessions) == 1
    session = cleaned_sessions[0]
    assert session.cleaned is True
    assert session.raw_files == []
    assert session.file_contents == {}
    assert session.parsed_context is None
    assert session.agent_results == {}
    assert session.findings == []
    assert session.comment_body is None


async def test_multi_agent_orchestrator_wipes_session_memory_on_agent_failure_cr09(
    test_settings: MACQASSettings,
) -> None:
    cleaned_sessions: list[SessionMemory] = []
    mock_github = InlineMockGitHubClient()
    mock_llm = RoleRoutingMockLLMClient(fail_for_role="performance")

    orchestrator = ReviewOrchestrator(
        settings=test_settings,
        github_client=mock_github,
        security_agent=SecurityAgent(llm_client=mock_llm, settings=test_settings),
        performance_agent=PerformanceAgent(llm_client=mock_llm, settings=test_settings),
        clean_code_agent=CleanCodeAgent(llm_client=mock_llm, settings=test_settings),
        commenter=GitHubCommenter(github_client=mock_github),
        on_session_cleanup=cleaned_sessions.append,
    )

    job = ReviewJob(
        repo_full_name="acme/payments-api",
        pr_number=99,
        action="synchronize",
        head_sha="abcdef1234567890",
        base_sha="1234567890abcdef",
    )

    with pytest.raises(RuntimeError, match="Simulated PerformanceAgent LLM failure"):
        await orchestrator.process_job(job)

    assert orchestrator.active_session_count == 0
    assert len(cleaned_sessions) == 1
    assert cleaned_sessions[0].cleaned is True
    assert cleaned_sessions[0].parsed_context is None
    assert cleaned_sessions[0].findings == []


async def test_multi_agent_orchestrator_enforces_aggregate_100k_token_budget_cr07(
    test_settings: MACQASSettings,
) -> None:
    huge_line = "value = 'large_diff_payload_for_multi_agent_token_budget_test_0123456789'\n"
    huge_patch = "@@ -1,1 +1,900 @@\n" + "".join(f"+{huge_line}" for _ in range(900))
    raw_files = [
        {
            "filename": f"src/big_module_{idx:02d}.py",
            "status": "added",
            "additions": 900,
            "deletions": 0,
            "changes": 900,
            "patch": huge_patch,
        }
        for idx in range(10)
    ]

    mock_github = InlineMockGitHubClient(pr_files=raw_files, file_contents={})
    mock_llm = RoleRoutingMockLLMClient()
    budget_settings = test_settings.model_copy(update={"fetch_python_file_contents": False})

    orchestrator = ReviewOrchestrator(
        settings=budget_settings,
        github_client=mock_github,
        security_agent=SecurityAgent(llm_client=mock_llm, settings=budget_settings),
        performance_agent=PerformanceAgent(llm_client=mock_llm, settings=budget_settings),
        clean_code_agent=CleanCodeAgent(llm_client=mock_llm, settings=budget_settings),
        commenter=GitHubCommenter(github_client=mock_github),
    )

    job = ReviewJob(
        repo_full_name="acme/monorepo",
        pr_number=100,
        action="opened",
        head_sha="abcdef1234567890",
        base_sha="1234567890abcdef",
    )

    result = await orchestrator.process_job(job)

    assert isinstance(result, MultiAgentReviewResult)
    assert result.truncated is True
    total_prompt_plus_output = sum(
        estimate_tokens(req.system_prompt)
        + estimate_tokens(req.user_prompt)
        + req.max_output_tokens
        for req in mock_llm.requests
    )
    assert total_prompt_plus_output <= 100_000


async def test_app_health_reports_multi_agent_team(
    test_settings: MACQASSettings,
    memory_queue: InMemoryReviewQueue,
) -> None:
    app = create_app(settings=test_settings, queue=memory_queue)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["agents"] == ["security", "performance", "clean_code"]


def test_format_multi_agent_summary_comment_clean_pr() -> None:
    empty_result = MultiAgentReviewResult(
        summary="Completed multi-agent review across 3 agent(s); 0 total finding(s).",
        agent_results={
            AgentRole.SECURITY: AgentReviewResult(agent_role=AgentRole.SECURITY, summary="Clean."),
            AgentRole.PERFORMANCE: AgentReviewResult(agent_role=AgentRole.PERFORMANCE, summary="Clean."),
            AgentRole.CLEAN_CODE: AgentReviewResult(agent_role=AgentRole.CLEAN_CODE, summary="Clean."),
        },
        findings=[],
        model_used="gpt-4o-mini",
    )
    rendered = format_multi_agent_summary_comment(empty_result, head_sha="abcdef1234567")
    assert "## MACQAS Multi-Agent Code Review" in rendered
    assert "No security, performance, or clean-code issues were detected" in rendered
