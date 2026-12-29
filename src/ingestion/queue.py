"""Async queue abstraction with Redis and injectable in-memory implementations."""

from __future__ import annotations

import asyncio
from typing import Protocol, runtime_checkable

import redis.asyncio as aioredis

from src.ingestion.models import ReviewJob


@runtime_checkable
class ReviewQueue(Protocol):
    """Async queue interface for enqueuing and dequeuing PR review jobs."""

    async def enqueue(self, job: ReviewJob) -> None:
        """Push a review job onto the queue."""
        ...

    async def dequeue(self, timeout_seconds: float = 1.0) -> ReviewJob | None:
        """Pop the next review job or return None if the timeout expires."""
        ...

    async def size(self) -> int:
        """Return the current queue length."""
        ...

    async def close(self) -> None:
        """Release underlying queue resources."""
        ...


class RedisReviewQueue:
    """Redis-backed async FIFO queue using RPUSH/BLPOP."""

    def __init__(
        self,
        redis_url: str,
        queue_key: str = "macqas:review_jobs",
        client: aioredis.Redis | None = None,
    ) -> None:
        self._queue_key = queue_key
        self._owns_client = client is None
        self._client: aioredis.Redis = client or aioredis.from_url(
            redis_url,
            encoding="utf-8",
            decode_responses=True,
        )

    async def enqueue(self, job: ReviewJob) -> None:
        await self._client.rpush(self._queue_key, job.model_dump_json())

    async def dequeue(self, timeout_seconds: float = 1.0) -> ReviewJob | None:
        timeout_int = max(1, int(round(timeout_seconds)))
        result = await self._client.blpop([self._queue_key], timeout=timeout_int)
        if not result:
            return None
        _, raw_payload = result
        return ReviewJob.model_validate_json(raw_payload)

    async def size(self) -> int:
        return int(await self._client.llen(self._queue_key))

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()


class InMemoryReviewQueue:
    """In-memory async queue for unit/integration tests and local development."""

    def __init__(self) -> None:
        self._queue: asyncio.Queue[str] = asyncio.Queue()

    async def enqueue(self, job: ReviewJob) -> None:
        await self._queue.put(job.model_dump_json())

    async def dequeue(self, timeout_seconds: float = 1.0) -> ReviewJob | None:
        try:
            raw_payload = await asyncio.wait_for(self._queue.get(), timeout=timeout_seconds)
        except asyncio.TimeoutError:
            return None
        return ReviewJob.model_validate_json(raw_payload)

    async def size(self) -> int:
        return self._queue.qsize()

    async def close(self) -> None:
        while not self._queue.empty():
            try:
                self._queue.get_nowait()
            except asyncio.QueueEmpty:
                break
