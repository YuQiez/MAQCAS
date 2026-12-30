"""Shared fixtures and deterministic mocks for MACQAS tests."""

from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any

import pytest
from pydantic import SecretStr

from src.agents.llm_client import DeterministicLLMRequest, DeterministicLLMResponse
from src.config.settings import MACQASSettings
from src.ingestion.queue import InMemoryReviewQueue

TEST_WEBHOOK_SECRET = "test-macqas-webhook-secret"

SAMPLE_VULNERABLE_PYTHON_SOURCE = """\
import sqlite3


class UserRepository:
    def find_by_username(self, conn: sqlite3.Connection, username: str):
        query = f"SELECT id, email FROM users WHERE username = '{username}'"
        return conn.execute(query).fetchall()
"""

SAMPLE_VULNERABLE_PATCH = """\
@@ -3,5 +3,6 @@ import sqlite3
 
 class UserRepository:
     def find_by_username(self, conn: sqlite3.Connection, username: str):
-        return conn.execute("SELECT id, email FROM users WHERE username = ?", (username,)).fetchall()
+        query = f"SELECT id, email FROM users WHERE username = '{username}'"
+        return conn.execute(query).fetchall()
"""


def sign_github_payload(raw_body: bytes, secret: str = TEST_WEBHOOK_SECRET) -> str:
    """Compute a valid GitHub `X-Hub-Signature-256` header."""
    digest = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def build_pr_webhook_payload(
    action: str = "opened",
    repo_full_name: str = "acme/payments-api",
    pr_number: int = 42,
    head_sha: str = "abcdef1234567890abcdef1234567890abcdef12",
    base_sha: str = "1234567890abcdef1234567890abcdef12345678",
) -> dict[str, Any]:
    """Construct a minimal valid GitHub `pull_request` webhook payload."""
    return {
        "action": action,
        "number": pr_number,
        "pull_request": {
            "number": pr_number,
            "title": "Refactor user lookup query",
            "html_url": f"https://github.com/{repo_full_name}/pull/{pr_number}",
            "head": {"sha": head_sha, "ref": "feat/user-lookup"},
            "base": {"sha": base_sha, "ref": "main"},
        },
        "repository": {
            "full_name": repo_full_name,
        },
    }


class MockGitHubClient:
    """Injectable mock implementing `GitHubClientProtocol`."""

    def __init__(
        self,
        pr_files: list[dict[str, Any]] | None = None,
        file_contents: dict[str, str] | None = None,
        fail_on_comment: bool = False,
    ) -> None:
        self._pr_files = pr_files if pr_files is not None else [
            {
                "filename": "app/repositories/user_repo.py",
                "status": "modified",
                "additions": 2,
                "deletions": 1,
                "changes": 3,
                "patch": SAMPLE_VULNERABLE_PATCH,
            }
        ]
        self._file_contents = file_contents if file_contents is not None else {
            "app/repositories/user_repo.py": SAMPLE_VULNERABLE_PYTHON_SOURCE
        }
        self._fail_on_comment = fail_on_comment
        self.posted_comments: list[dict[str, Any]] = []
        self.fetched_contents: list[tuple[str, str, str]] = []

    async def get_pr_files(self, repo_full_name: str, pr_number: int) -> list[dict[str, Any]]:
        # Return fresh copies so session cleanup does not mutate test fixture templates.
        return [dict(item) for item in self._pr_files]

    async def get_file_content(
        self,
        repo_full_name: str,
        file_path: str,
        ref: str,
    ) -> str | None:
        self.fetched_contents.append((repo_full_name, file_path, ref))
        return self._file_contents.get(file_path)

    async def post_pr_comment(
        self,
        repo_full_name: str,
        pr_number: int,
        body: str,
    ) -> dict[str, Any]:
        if self._fail_on_comment:
            raise RuntimeError("Simulated GitHub REST API failure while posting comment.")
        record = {
            "id": len(self.posted_comments) + 1,
            "repo_full_name": repo_full_name,
            "pr_number": pr_number,
            "body": body,
        }
        self.posted_comments.append(record)
        return record

    async def close(self) -> None:
        return None


class MockDeterministicLLMClient:
    """Injectable mock implementing `DeterministicLLMClient`."""

    def __init__(
        self,
        response_payload: dict[str, Any] | str | None = None,
        error: Exception | None = None,
    ) -> None:
        self._error = error
        if response_payload is None:
            response_payload = {
                "summary": "Detected 1 high-severity SQL injection vulnerability.",
                "findings": [
                    {
                        "finding": "SQL Injection via f-string interpolation",
                        "file": "app/repositories/user_repo.py",
                        "line_range": {"start": 6, "end": 7},
                        "severity": "high",
                        "confidence": 0.96,
                        "cwe_id": "CWE-89",
                        "owasp_category": "A03:2021-Injection",
                        "evidence": (
                            'L6: +        query = f"SELECT id, email FROM users WHERE '
                            "username = '{username}'\""
                        ),
                        "remediation": "Use parameterized SQL placeholders (`?`) instead of f-strings.",
                    }
                ],
            }
        self._raw_content = (
            response_payload if isinstance(response_payload, str) else json.dumps(response_payload)
        )
        self.requests: list[DeterministicLLMRequest] = []

    async def complete_json(self, request: DeterministicLLMRequest) -> DeterministicLLMResponse:
        self.requests.append(request)
        if self._error is not None:
            raise self._error
        return DeterministicLLMResponse(
            content=self._raw_content,
            model=request.model,
            prompt_tokens=650,
            completion_tokens=180,
            total_tokens=830,
        )

    async def close(self) -> None:
        return None


@pytest.fixture
def test_settings() -> MACQASSettings:
    """Provide isolated deterministic settings for tests (independent of local .env)."""
    return MACQASSettings(
        _env_file=None,
        llm_api_key=SecretStr("test-llm-key"),
        llm_model="gpt-4o-mini",
        llm_temperature=0.0,
        llm_top_p=1.0,
        llm_do_sample=False,
        llm_seed=42,
        token_budget=100_000,
        max_concurrent_reviews=50,
        github_token=SecretStr("test-github-token"),
        github_webhook_secret=SecretStr(TEST_WEBHOOK_SECRET),
        macqas_internal_api_token=SecretStr("macqas-dev-internal-token"),
        macqas_state_db_path=":memory:",
        enable_background_worker=False,
    )


@pytest.fixture
def memory_queue() -> InMemoryReviewQueue:
    """Provide a fresh in-memory async queue."""
    return InMemoryReviewQueue()
