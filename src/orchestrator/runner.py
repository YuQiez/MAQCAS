"""PR review orchestrator with multi-agent team execution, CR_07/CR_08 caps, and CR_09 cleanup."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any

from src.agents.base import BaseAgent
from src.agents.clean_code_agent import CleanCodeAgent
from src.agents.performance_agent import PerformanceAgent
from src.agents.schemas import (
    AgentReviewResult,
    MultiAgentReviewResult,
    SecurityReviewResult,
)
from src.agents.security_agent import SECURITY_AGENT_SYSTEM_PROMPT, SecurityAgent
from src.config.settings import MACQASSettings
from src.fulfillment.commenter import GitHubCommenter
from src.ingestion.models import ReviewJob
from src.ingestion.queue import ReviewQueue
from src.orchestrator.memory import SessionMemory
from src.parser.diff_parser import (
    detect_language,
    estimate_tokens,
    normalize_and_budget_pr_files,
)
from src.parser.github_client import GitHubClientProtocol

logger = logging.getLogger(__name__)

# Backward-compatible Iteration 1 alias.
EphemeralReviewSession = SessionMemory


class ReviewOrchestrator:
    """Coordinates fetch -> parse/budget -> multi-agent team -> PR fulfillment -> CR_09 cleanup."""

    def __init__(
        self,
        settings: MACQASSettings,
        github_client: GitHubClientProtocol,
        security_agent: SecurityAgent,
        commenter: GitHubCommenter,
        performance_agent: PerformanceAgent | None = None,
        clean_code_agent: CleanCodeAgent | None = None,
        on_session_cleanup: Callable[[SessionMemory], None] | None = None,
    ) -> None:
        self._settings = settings
        self._github_client = github_client
        self._security_agent = security_agent
        self._performance_agent = performance_agent
        self._clean_code_agent = clean_code_agent
        self._commenter = commenter
        self._on_session_cleanup = on_session_cleanup
        self._semaphore = asyncio.Semaphore(settings.max_concurrent_reviews)
        self._active_sessions: dict[str, SessionMemory] = {}

    @property
    def active_agents(self) -> list[BaseAgent[Any]]:
        """Ordered list of active specialized agents configured on this orchestrator."""
        agents: list[BaseAgent[Any]] = [self._security_agent]
        if self._performance_agent is not None:
            agents.append(self._performance_agent)
        if self._clean_code_agent is not None:
            agents.append(self._clean_code_agent)
        return agents

    @property
    def is_multi_agent_enabled(self) -> bool:
        """True when specialized Iteration 2 agents are configured alongside SecurityAgent."""
        return len(self.active_agents) > 1

    @property
    def active_session_count(self) -> int:
        """Number of transient review sessions currently in memory."""
        return len(self._active_sessions)

    @property
    def max_concurrent_reviews(self) -> int:
        """Configured maximum concurrent PR reviews (CR_08)."""
        return self._settings.max_concurrent_reviews

    def _reserved_prompt_overhead(self) -> int:
        """Reserve tokens for single-agent SecurityAgent mode (Iteration 1 compatibility)."""
        system_tokens = estimate_tokens(SECURITY_AGENT_SYSTEM_PROMPT)
        wrapper_margin = 512
        return system_tokens + wrapper_margin + self._settings.llm_max_output_tokens

    def _compute_multi_agent_diff_budget(self) -> tuple[int, int]:
        """Compute `(diff_token_budget, per_agent_budget)` respecting aggregate CR_07 100k cap.

        Ensures: `sum(agent_overhead_i) + N * diff_tokens <= settings.token_budget`.
        """
        agents = self.active_agents
        num_agents = len(agents)
        overheads = [agent.estimate_overhead_tokens() for agent in agents]
        total_overhead = sum(overheads)
        remaining_for_diffs = self._settings.token_budget - total_overhead
        if remaining_for_diffs <= 0:
            raise ValueError(
                f"Combined agent prompt/output overhead ({total_overhead}) exceeds "
                f"token_budget ({self._settings.token_budget})."
            )
        per_agent_diff_tokens = remaining_for_diffs // num_agents
        max_overhead = max(overheads)
        # Keep the shared diff capped so every agent's total stays strictly under CR_07.
        shared_context_budget = per_agent_diff_tokens + max_overhead
        return shared_context_budget, max_overhead

    async def process_job(
        self,
        job: ReviewJob,
    ) -> SecurityReviewResult | MultiAgentReviewResult:
        """Execute a PR review and guarantee ephemeral SessionMemory cleanup in `finally`."""
        async with self._semaphore:
            session = SessionMemory(
                job_id=job.job_id,
                repo_full_name=job.repo_full_name,
                pr_number=job.pr_number,
                head_sha=job.head_sha,
            )
            self._active_sessions[job.job_id] = session
            try:
                session.raw_files = await self._github_client.get_pr_files(
                    repo_full_name=job.repo_full_name,
                    pr_number=job.pr_number,
                )

                if self._settings.fetch_python_file_contents:
                    await self._fetch_python_sources(job=job, session=session)

                if not self.is_multi_agent_enabled:
                    return await self._process_single_agent(job=job, session=session)

                return await self._process_multi_agent(job=job, session=session)
            finally:
                # CR_09: Always wipe transient PR diffs, contents, and findings on completion or error.
                session.wipe()
                self._active_sessions.pop(job.job_id, None)
                if self._on_session_cleanup is not None:
                    self._on_session_cleanup(session)

    async def _process_single_agent(
        self,
        job: ReviewJob,
        session: SessionMemory,
    ) -> SecurityReviewResult:
        """Iteration 1 compatible SecurityAgent-only review path."""
        parsed_context = normalize_and_budget_pr_files(
            repo_full_name=job.repo_full_name,
            pr_number=job.pr_number,
            head_sha=job.head_sha,
            raw_files=session.raw_files,
            file_contents=session.file_contents,
            token_budget=self._settings.token_budget,
            reserved_overhead_tokens=self._reserved_prompt_overhead(),
        )
        session.set_parsed_context(parsed_context)

        result = await self._security_agent.analyze(parsed_context)
        session.record_agent_result(result.to_agent_review_result())

        comment_body, _ = await self._commenter.post_review(
            repo_full_name=job.repo_full_name,
            pr_number=job.pr_number,
            head_sha=job.head_sha,
            result=result,
            budget_report=parsed_context.budget_report,
        )
        session.comment_body = comment_body
        return result

    async def _process_multi_agent(
        self,
        job: ReviewJob,
        session: SessionMemory,
    ) -> MultiAgentReviewResult:
        """Iteration 2 concurrent multi-agent team pipeline (Security + Performance + Clean Code)."""
        shared_context_budget, reserved_overhead = self._compute_multi_agent_diff_budget()
        parsed_context = normalize_and_budget_pr_files(
            repo_full_name=job.repo_full_name,
            pr_number=job.pr_number,
            head_sha=job.head_sha,
            raw_files=session.raw_files,
            file_contents=session.file_contents,
            token_budget=shared_context_budget,
            reserved_overhead_tokens=reserved_overhead,
        )
        # Preserve the full PR budget limit metadata for reporting while keeping actual diff capped.
        parsed_context.budget_report.budget_limit = self._settings.token_budget
        session.set_parsed_context(parsed_context)

        agents = self.active_agents
        per_agent_semaphore = asyncio.Semaphore(len(agents))

        async def _run_agent(agent: BaseAgent[Any]) -> AgentReviewResult:
            async with per_agent_semaphore:
                per_agent_cap = (
                    agent.estimate_overhead_tokens() + parsed_context.budget_report.used_tokens + 256
                )
                return await agent.analyze_as_agent_result(
                    context=parsed_context,
                    token_budget_override=min(per_agent_cap, self._settings.token_budget),
                )

        agent_results = await asyncio.gather(*(_run_agent(agent) for agent in agents))
        for agent_result in agent_results:
            session.record_agent_result(agent_result)

        combined_result = session.build_multi_agent_result(
            model_used=self._settings.llm_model,
            deterministic_seed=self._settings.llm_seed,
        )

        fulfillment = await self._commenter.post_multi_agent_review(
            repo_full_name=job.repo_full_name,
            pr_number=job.pr_number,
            head_sha=job.head_sha,
            result=combined_result,
            parsed_context=parsed_context,
            budget_report=parsed_context.budget_report,
        )
        session.comment_body = fulfillment.summary_body
        session.inline_comments_posted = fulfillment.inline_comments_posted
        return combined_result

    async def _fetch_python_sources(
        self,
        job: ReviewJob,
        session: SessionMemory,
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
