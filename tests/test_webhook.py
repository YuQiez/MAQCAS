"""Tests for GitHub webhook HMAC-SHA256 verification, action filtering, and queue ingestion."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from src.config.settings import MACQASSettings
from src.ingestion.models import ReviewJob
from src.ingestion.queue import InMemoryReviewQueue, RedisReviewQueue
from src.ingestion.webhook import verify_github_signature
from src.main import create_app
from tests.conftest import (
    TEST_WEBHOOK_SECRET,
    build_pr_webhook_payload,
    sign_github_payload,
)


def test_verify_github_signature_helper() -> None:
    body = b'{"action":"opened"}'
    valid_sig = sign_github_payload(body, TEST_WEBHOOK_SECRET)
    assert verify_github_signature(body, valid_sig, TEST_WEBHOOK_SECRET) is True
    assert verify_github_signature(body, "sha256=deadbeef", TEST_WEBHOOK_SECRET) is False
    assert verify_github_signature(body, None, TEST_WEBHOOK_SECRET) is False
    assert verify_github_signature(body, valid_sig, "") is False


@pytest.mark.parametrize("action", ["opened", "synchronize", "reopened"])
async def test_webhook_enqueues_supported_pr_actions(
    action: str,
    test_settings: MACQASSettings,
    memory_queue: InMemoryReviewQueue,
) -> None:
    app = create_app(settings=test_settings, queue=memory_queue)
    payload = build_pr_webhook_payload(action=action, pr_number=101)
    raw_body = json.dumps(payload).encode("utf-8")
    headers = {
        "X-GitHub-Event": "pull_request",
        "X-Hub-Signature-256": sign_github_payload(raw_body),
        "X-GitHub-Delivery": f"delivery-{action}",
        "Content-Type": "application/json",
    }

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.post("/webhooks/github", content=raw_body, headers=headers)

    assert resp.status_code == 202
    data = resp.json()
    assert data["status"] == "enqueued"
    assert data["job_id"]
    assert await memory_queue.size() == 1

    queued_job = await memory_queue.dequeue(timeout_seconds=0.1)
    assert queued_job is not None
    assert queued_job.action == action
    assert queued_job.pr_number == 101
    assert queued_job.repo_full_name == "acme/payments-api"
    assert queued_job.delivery_id == f"delivery-{action}"


@pytest.mark.parametrize(
    "signature_header",
    [None, "", "sha1=invalid", "sha256=0000000000000000000000000000000000000000000000000000000000000000"],
)
async def test_webhook_rejects_invalid_or_missing_hmac_signature(
    signature_header: str | None,
    test_settings: MACQASSettings,
    memory_queue: InMemoryReviewQueue,
) -> None:
    app = create_app(settings=test_settings, queue=memory_queue)
    raw_body = json.dumps(build_pr_webhook_payload(action="opened")).encode("utf-8")
    headers = {
        "X-GitHub-Event": "pull_request",
        "Content-Type": "application/json",
    }
    if signature_header is not None:
        headers["X-Hub-Signature-256"] = signature_header

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.post("/webhooks/github", content=raw_body, headers=headers)

    assert resp.status_code == 401
    assert await memory_queue.size() == 0


@pytest.mark.parametrize("action", ["closed", "labeled", "edited", "ready_for_review", "assigned"])
async def test_webhook_ignores_unsupported_pr_actions(
    action: str,
    test_settings: MACQASSettings,
    memory_queue: InMemoryReviewQueue,
) -> None:
    app = create_app(settings=test_settings, queue=memory_queue)
    raw_body = json.dumps(build_pr_webhook_payload(action=action)).encode("utf-8")
    headers = {
        "X-GitHub-Event": "pull_request",
        "X-Hub-Signature-256": sign_github_payload(raw_body),
        "X-GitHub-Delivery": "delivery-ignored",
        "Content-Type": "application/json",
    }

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.post("/webhooks/github", content=raw_body, headers=headers)

    assert resp.status_code == 200
    assert resp.json()["status"] == "ignored"
    assert await memory_queue.size() == 0


async def test_webhook_ignores_non_pull_request_events(
    test_settings: MACQASSettings,
    memory_queue: InMemoryReviewQueue,
) -> None:
    app = create_app(settings=test_settings, queue=memory_queue)
    raw_body = json.dumps({"ref": "refs/heads/main"}).encode("utf-8")
    headers = {
        "X-GitHub-Event": "push",
        "X-Hub-Signature-256": sign_github_payload(raw_body),
        "Content-Type": "application/json",
    }

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.post("/webhooks/github", content=raw_body, headers=headers)

    assert resp.status_code == 200
    assert resp.json()["status"] == "ignored"
    assert await memory_queue.size() == 0


class _FakeAsyncRedis:
    """Minimal async Redis stub for testing `RedisReviewQueue` without a live server."""

    def __init__(self) -> None:
        self.lists: dict[str, list[str]] = {}

    async def rpush(self, key: str, value: str) -> int:
        self.lists.setdefault(key, []).append(value)
        return len(self.lists[key])

    async def blpop(self, keys: list[str], timeout: int = 1) -> tuple[str, str] | None:
        for key in keys:
            bucket = self.lists.get(key)
            if bucket:
                return (key, bucket.pop(0))
        return None

    async def llen(self, key: str) -> int:
        return len(self.lists.get(key, []))

    async def aclose(self) -> None:
        return None


async def test_redis_review_queue_roundtrip() -> None:
    fake_redis: Any = _FakeAsyncRedis()
    queue = RedisReviewQueue(
        redis_url="redis://unused:6379/0",
        queue_key="test:jobs",
        client=fake_redis,
    )
    job = ReviewJob(
        repo_full_name="acme/payments-api",
        pr_number=7,
        action="opened",
        head_sha="11111112222222",
        base_sha="33333334444444",
    )

    await queue.enqueue(job)
    assert await queue.size() == 1

    dequeued = await queue.dequeue(timeout_seconds=1.0)
    assert dequeued is not None
    assert dequeued.job_id == job.job_id
    assert dequeued.pr_number == 7
    assert await queue.size() == 0
    assert await queue.dequeue(timeout_seconds=1.0) is None
