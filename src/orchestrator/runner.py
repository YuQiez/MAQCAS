"""PR review orchestrator with bounded concurrency (CR_08) and ephemeral cleanup (CR_09)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from src.agents.schemas import SecurityReviewResult
from src.agents.security_agent import SECURITY_AGENT_SYSTEM_PROMPT, SecurityAgent
from src.config.settings import MACQASSettings
from src.fulfillment.commenter import GitHubCommenter
from src.ingestion.models import ReviewJob
from src.ingestion.queue import ReviewQueue
from src.parser.diff_parser import (
    detect_language,
    estimate_tokens,
    normalize_and_budget_pr_files,
)
from src.parser.github_client import GitHubClientProtocol
from src.parser.models import ParsedPRContext

logger = logging.getLogger(__name__)


@dataclass
class EphemeralReviewSession:
    """In-memory container for all transient PR artifacts of a single review run (CR_09)."""

    job_id: str
    raw_files: list[dict[str, Any]] = field(default_factory=list)
    file_contents: dict[str, str] = field(default_factory=dict)
    parsed_context: ParsedPRContext | None = None
    comment_body: str | None = None
    cleaned: bool = False

    def cleanup(self) -> None:
        """Wipe all transient PR diffs, source contents, and rendered text from memory."""
        for item in self.raw_files:
            if isinstance(item, dict):
                item.clear()
        self.raw_files.clear()
        self.file_contents.clear()
        if self.parsed_context is not None:
            self.parsed_context.wipe()
            self.parsed_context = None
        self.comment_body = None
        self.cleaned = True


class ReviewOrchestrator:
    """Coordinates fetch -> parse/budget -> Security Agent -> PR comment -> ephemeral cleanup."""

    def __init__(
        self,
        settings: MACQASSettings,
        github_client: GitHubClientProtocol,
        security_agent: SecurityAgent,
        commenter: GitHubCommenter,
        on_session_cleanup: Callable[[EphemeralReviewSession], None] | None = None,
    ) -> None:
        self._settings = settings
        self._github_client = github_client
        self._security_agent = security_agent
        self._commenter = commenter
        self._on_session_cleanup = on_session_cleanup
        self._semaphore = asyncio.Semaphore(settings.max_concurrent_reviews)
        self._active_sessions: dict[str, EphemeralReviewSession] = {}

    @property
    def active_session_count(self) -> int:
        """Number of transient review sessions currently in memory."""
        return len(self._active_sessions)

    @property
    def max_concurrent_reviews(self) -> int:
        """Configured maximum concurrent PR reviews (CR_08)."""
        return self._settings.max_concurrent_reviews

    def _reserved_prompt_overhead(self) -> int:
        """Reserve tokens for system prompt, wrapper metadata, and structured JSON output."""
        system_tokens = estimate_tokens(SECURITY_AGENT_SYSTEM_PROMPT)
        wrapper_margin = 512
        return system_tokens + wrapper_margin + self._settings.llm_max_output_tokens

    async def process_job(self, job: ReviewJob) -> SecurityReviewResult:
        """Execute a single PR security review and guarantee ephemeral cleanup in `finally`."""
        async with self._semaphore:
            session = EphemeralReviewSession(job_id=job.job_id)
            self._active_sessions[job.job_id] = session
            try:
                session.raw_files = await self._github_client.get_pr_files(
                    repo_full_name=job.repo_full_name,
                    pr_number=job.pr_number,
                )

                if self._settings.fetch_python_file_contents:
                    await self._fetch_python_sources(job=job, session=session)

                session.parsed_context = normalize_and_budget_pr_files(
                    repo_full_name=job.repo_full_name,
                    pr_number=job.pr_number,
                    head_sha=job.head_sha,
                    raw_files=session.raw_files,
                    file_contents=session.file_contents,
                    token_budget=self._settings.token_budget,
                    reserved_overhead_tokens=self._reserved_prompt_overhead(),
                )

                result = await self._security_agent.analyze(session.parsed_context)

                comment_body, _ = await self._commenter.post_review(
                    repo_full_name=job.repo_full_name,
                    pr_number=job.pr_number,
                    head_sha=job.head_sha,
                    result=result,
                    budget_report=session.parsed_context.budget_report,
                )
                session.comment_body = comment_body
                return result
            finally:
                # CR_09: Always wipe transient PR diffs/contents on completion or error.
                session.cleanup()
                self._active_sessions.pop(job.job_id, None)
                if self._on_session_cleanup is not None:
                    self._on_session_cleanup(session)

    async def _fetch_python_sources(
        self,
        job: ReviewJob,
        session: EphemeralReviewSession,
    ) -> None:
        """Fetch changed Python files at head_sha via `contents:read` for AST line enrichment."""
        for entry in session.raw_files:
            filename = str(entry.get("filename", "")).strip()
            status = str(entry.get("status", "modified"))
            if not filename or status == "removed":
                continue
            if detect_language(filename) != "python":
                continue
            try:
                content = await self._github_client.get_file_content(
                    repo_full_name=job.repo_full_name,
                    file_path=filename,
                    ref=job.head_sha,
                )
            except Exception:
                logger.warning(
                    "Skipping AST enrichment for %s@%s due to content fetch error.",
                    filename,
                    job.head_sha[:7],
                    exc_info=True,
                )
                continue
            if content is not None:
                session.file_contents[filename] = content

    async def run_worker(
        self,
        queue: ReviewQueue,
        stop_event: asyncio.Event,
        poll_timeout_seconds: float = 1.0,
    ) -> None:
        """Continuously dequeue jobs and dispatch up to `max_concurrent_reviews` tasks."""
        in_flight: set[asyncio.Task[Any]] = set()

        async def _run_single(job: ReviewJob) -> None:
            try:
                await self.process_job(job)
            except Exception:
                logger.exception(
                    "Failed processing PR review job %s (%s#%s)",
                    job.job_id,
                    job.repo_full_name,
                    job.pr_number,
                )

        try:
            while not stop_event.is_set():
                if len(in_flight) >= self._settings.max_concurrent_reviews:
                    _, pending = await asyncio.wait(
                        in_flight,
                        timeout=poll_timeout_seconds,
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    in_flight = pending
                    continue

                job = await queue.dequeue(timeout_seconds=poll_timeout_seconds)
                if job is None:
                    continue

                task = asyncio.create_task(_run_single(job))
                in_flight.add(task)
                task.add_done_callback(in_flight.discard)
        finally:
            if in_flight:
                await asyncio.gather(*in_flight, return_exceptions=True)
