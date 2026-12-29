"""Integration tests for full PR review pipeline, concurrency (CR_08), and cleanup (CR_09)."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from src.agents.llm_client import DeterministicLLMRequest, DeterministicLLMResponse
from src.agents.security_agent import SecurityAgent
from src.config.settings import MACQASSettings
from src.fulfillment.commenter import GitHubCommenter
from src.ingestion.models import ReviewJob
from src.ingestion.queue import InMemoryReviewQueue
from src.main import create_app
from src.orchestrator.runner import EphemeralReviewSession, ReviewOrchestrator
from tests.conftest import (
    MockDeterministicLLMClient,
    MockGitHubClient,
    build_pr_webhook_payload,
    sign_github_payload,
)


async def test_end_to_end_webhook_to_pr_comment_and_ephemeral_cleanup(
    test_settings: MACQASSettings,
    memory_queue: InMemoryReviewQueue,
) -> None:
    cleaned_sessions: list[EphemeralReviewSession] = []
    mock_github = MockGitHubClient()
    mock_llm = MockDeterministicLLMClient()
    agent = SecurityAgent(llm_client=mock_llm, settings=test_settings)
    commenter = GitHubCommenter(github_client=mock_github)
    orchestrator = ReviewOrchestrator(
        settings=test_settings,
        github_client=mock_github,
        security_agent=agent,
        commenter=commenter,
        on_session_cleanup=cleaned_sessions.append,
    )

    app = create_app(settings=test_settings, queue=memory_queue, orchestrator=orchestrator)
    payload = build_pr_webhook_payload(action="opened", pr_number=42)
    raw_body = json.dumps(payload).encode("utf-8")
    headers = {
        "X-GitHub-Event": "pull_request",
        "X-Hub-Signature-256": sign_github_payload(raw_body),
        "X-GitHub-Delivery": "delivery-e2e-1",
        "Content-Type": "application/json",
    }

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.post("/webhooks/github", content=raw_body, headers=headers)
        assert resp.status_code == 202

        queued_job = await memory_queue.dequeue(timeout_seconds=0.5)
        assert queued_job is not None
        result = await orchestrator.process_job(queued_job)

    assert len(result.findings) == 1
    assert len(mock_github.posted_comments) == 1
    comment = mock_github.posted_comments[0]
    assert comment["repo_full_name"] == "acme/payments-api"
    assert comment["pr_number"] == 42
    assert "## MACQAS Security Review" in comment["body"]
    assert "CWE-89" in comment["body"]
    assert "A03:2021-Injection" in comment["body"]
    assert "app/repositories/user_repo.py:L6-L7" in comment["body"]
    assert "temp=0" in comment["body"]

    # CR_09: Ephemeral cleanup verified after completion.
    assert orchestrator.active_session_count == 0
    assert len(cleaned_sessions) == 1
    session = cleaned_sessions[0]
    assert session.cleaned is True
    assert session.raw_files == []
    assert session.file_contents == {}
    assert session.parsed_context is None
    assert session.comment_body is None


@pytest.mark.parametrize("failure_stage", ["llm", "github_comment"])
async def test_ephemeral_cleanup_runs_in_finally_on_error_cr09(
    failure_stage: str,
    test_settings: MACQASSettings,
) -> None:
    cleaned_sessions: list[EphemeralReviewSession] = []
    mock_github = MockGitHubClient(fail_on_comment=(failure_stage == "github_comment"))
    mock_llm = MockDeterministicLLMClient(
        error=RuntimeError("Simulated LLM outage") if failure_stage == "llm" else None
    )
    agent = SecurityAgent(llm_client=mock_llm, settings=test_settings)
    commenter = GitHubCommenter(github_client=mock_github)
    orchestrator = ReviewOrchestrator(
        settings=test_settings,
        github_client=mock_github,
        security_agent=agent,
        commenter=commenter,
        on_session_cleanup=cleaned_sessions.append,
    )
    job = ReviewJob(
        repo_full_name="acme/payments-api",
        pr_number=77,
        action="synchronize",
        head_sha="abcdef1234567",
        base_sha="1234567abcdef",
    )

    with pytest.raises(RuntimeError):
        await orchestrator.process_job(job)

    assert orchestrator.active_session_count == 0
    assert len(cleaned_sessions) == 1
    session = cleaned_sessions[0]
    assert session.cleaned is True
    assert session.raw_files == []
    assert session.file_contents == {}
    assert session.parsed_context is None
    assert session.comment_body is None


async def test_concurrency_semaphore_bounds_parallel_reviews_cr08(
    test_settings: MACQASSettings,
) -> None:
    bounded_settings = test_settings.model_copy(update={"max_concurrent_reviews": 5})
    in_flight = 0
    peak_in_flight = 0

    class SlowMockLLM:
        async def complete_json(self, request: DeterministicLLMRequest) -> DeterministicLLMResponse:
            nonlocal in_flight, peak_in_flight
            in_flight += 1
            peak_in_flight = max(peak_in_flight, in_flight)
            await asyncio.sleep(0.03)
            in_flight -= 1
            return DeterministicLLMResponse(
                content=json.dumps({"summary": "No issues found.", "findings": []}),
                model=request.model,
            )

        async def close(self) -> None:
            return None

    mock_github = MockGitHubClient()
    agent = SecurityAgent(llm_client=SlowMockLLM(), settings=bounded_settings)
    commenter = GitHubCommenter(github_client=mock_github)
    orchestrator = ReviewOrchestrator(
        settings=bounded_settings,
        github_client=mock_github,
        security_agent=agent,
        commenter=commenter,
    )

    jobs = [
        ReviewJob(
            repo_full_name="acme/payments-api",
            pr_number=idx + 1,
            action="opened",
            head_sha=f"{idx:07d}abcdef",
            base_sha="1234567abcdef",
        )
        for idx in range(15)
    ]

    results = await asyncio.gather(*(orchestrator.process_job(job) for job in jobs))

    assert len(results) == 15
    assert peak_in_flight <= 5
    assert peak_in_flight >= 2
    assert len(mock_github.posted_comments) == 15
    assert orchestrator.active_session_count == 0
