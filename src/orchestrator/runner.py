"""PR review orchestrator supporting Iteration 1, 2, and 3 (Debate + Consensus + Audit)."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from typing import Any

from src.agents.base import BaseAgent
from src.agents.clean_code_agent import CleanCodeAgent
from src.agents.performance_agent import PerformanceAgent
from src.agents.schemas import (
    AgentReviewResult,
    DebateTranscript,
    MultiAgentReviewResult,
    SecurityReviewResult,
)
from src.agents.security_agent import SECURITY_AGENT_SYSTEM_PROMPT, SecurityAgent
from src.config.settings import MACQASSettings
from src.consensus.audit import (
    AuditStore,
    ConsensusAuditRecord,
    build_consensus_audit_record,
)
from src.consensus.engine import ConsensusEngine, ConsensusOutcome
from src.fulfillment.commenter import GitHubCommenter
from src.ingestion.models import ReviewJob
from src.ingestion.queue import ReviewQueue
from src.orchestrator.debate import DebateEngine
from src.orchestrator.memory import SessionMemory
from src.orchestrator.progress import ReviewProgressStore, ReviewStage
from src.parser.diff_parser import (
    detect_language,
    estimate_tokens,
    normalize_and_budget_pr_files,
)
from src.parser.github_client import GitHubClientProtocol
from src.parser.repo_context import RepositoryContextStore

logger = logging.getLogger(__name__)

# Backward-compatible Iteration 1 alias.
EphemeralReviewSession = SessionMemory


class ConsensusReviewResult(MultiAgentReviewResult):
    """Multi-agent review result enriched with DebateTranscript, ConsensusOutcome, and AuditRecord."""

    debate_transcript: DebateTranscript
    consensus_outcome: ConsensusOutcome
    audit_record: ConsensusAuditRecord


class ReviewOrchestrator:
    """Coordinates fetch -> parse/budget -> agents/debate/consensus -> PR fulfillment -> CR_09 cleanup."""

    def __init__(
        self,
        settings: MACQASSettings,
        github_client: GitHubClientProtocol,
        security_agent: SecurityAgent,
        commenter: GitHubCommenter,
        performance_agent: PerformanceAgent | None = None,
        clean_code_agent: CleanCodeAgent | None = None,
        debate_engine: DebateEngine | None = None,
        consensus_engine: ConsensusEngine | None = None,
        audit_store: AuditStore | None = None,
        repo_store: RepositoryContextStore | None = None,
        progress_store: ReviewProgressStore | None = None,
        on_session_cleanup: Callable[[SessionMemory], None] | None = None,
    ) -> None:
        self._settings = settings
        self._github_client = github_client
        self._security_agent = security_agent
        self._performance_agent = performance_agent
        self._clean_code_agent = clean_code_agent
        self._debate_engine = debate_engine
        self._consensus_engine = consensus_engine
        self._audit_store = audit_store
        self._repo_store = repo_store
        self._progress_store = progress_store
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
    def is_consensus_enabled(self) -> bool:
        """True when Iteration 3 debate + consensus engines are configured."""
        return (
            self.is_multi_agent_enabled
            and self._debate_engine is not None
            and self._consensus_engine is not None
        )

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

    def _compute_multi_agent_diff_budget(self, rounds_multiplier: int = 1) -> tuple[int, int]:
        """Compute `(shared_context_budget, max_overhead)` respecting aggregate CR_07 100k cap."""
        agents = self.active_agents
        num_calls = len(agents) * max(1, rounds_multiplier)
        overheads = [agent.estimate_overhead_tokens() for agent in agents]
        meta_reserve = 6_000 if rounds_multiplier > 1 else 0
        total_overhead = sum(overheads) * max(1, rounds_multiplier) + meta_reserve
        remaining_for_diffs = self._settings.token_budget - total_overhead
        if remaining_for_diffs <= 0:
            raise ValueError(
                f"Combined agent prompt/output overhead ({total_overhead}) exceeds "
                f"token_budget ({self._settings.token_budget})."
            )
        per_call_diff_tokens = remaining_for_diffs // num_calls
        max_overhead = max(overheads)
        # Also respect per-call model context window so local LLMs (e.g. Ollama) never drop the system prompt.
        model_window_diff_cap = max(512, self._settings.llm_max_context_tokens - max_overhead)
        bounded_diff_tokens = min(per_call_diff_tokens, model_window_diff_cap)
        shared_context_budget = bounded_diff_tokens + max_overhead
        return shared_context_budget, max_overhead

    def _resolve_repo_context_summary(
        self,
        repo_full_name: str,
        branch: str | None = None,
    ) -> str:
        if self._repo_store is None:
            return ""
        profile = self._repo_store.get(repo_full_name, branch=branch)
        if profile is None and branch:
            profile = self._repo_store.get(repo_full_name)
        return profile.to_prompt_summary() if profile is not None else ""

    async def process_job(
        self,
        job: ReviewJob,
        github_client_override: GitHubClientProtocol | None = None,
        review_id: str | None = None,
        base_branch: str | None = None,
        publish_to_github: bool = True,
    ) -> SecurityReviewResult | MultiAgentReviewResult | ConsensusReviewResult:
        """Execute a PR review and guarantee ephemeral SessionMemory cleanup in `finally`."""
        active_github = github_client_override or self._github_client
        active_commenter = (
            GitHubCommenter(github_client=active_github)
            if github_client_override is not None
            else self._commenter
        )
        progress = self._progress_store
        async with self._semaphore:
            started_at = time.monotonic()
            session = SessionMemory(
                job_id=job.job_id,
                repo_full_name=job.repo_full_name,
                pr_number=job.pr_number,
                head_sha=job.head_sha,
            )
            self._active_sessions[job.job_id] = session
            try:
                if progress is not None and review_id is not None:
                    progress.set_stage(
                        review_id,
                        ReviewStage.PARSING_DIFF,
                        f"Fetching PR #{job.pr_number} diff and normalizing AST line ranges.",
                        active_agents=[],
                    )

                session.raw_files = await active_github.get_pr_files(
                    repo_full_name=job.repo_full_name,
                    pr_number=job.pr_number,
                )

                if self._settings.fetch_python_file_contents:
                    await self._fetch_python_sources(
                        job=job,
                        session=session,
                        github_client=active_github,
                    )

                if not self.is_multi_agent_enabled:
                    return await self._process_single_agent(
                        job=job,
                        session=session,
                        commenter=active_commenter,
                    )

                if self.is_consensus_enabled:
                    return await self._process_consensus_debate(
                        job=job,
                        session=session,
                        started_at=started_at,
                        commenter=active_commenter,
                        review_id=review_id,
                        base_branch=base_branch,
                        publish_to_github=publish_to_github,
                    )

                return await self._process_multi_agent(
                    job=job,
                    session=session,
                    commenter=active_commenter,
                )
            except Exception as exc:
                if progress is not None and review_id is not None:
                    progress.set_stage(
                        review_id,
                        ReviewStage.FAILED,
                        f"Review failed: {type(exc).__name__}: {exc}",
                        active_agents=[],
                        error=f"{type(exc).__name__}: {exc}",
                    )
                raise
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
        commenter: GitHubCommenter | None = None,
    ) -> SecurityReviewResult:
        """Iteration 1 compatible SecurityAgent-only review path."""
        active_commenter = commenter or self._commenter
        repo_summary = self._resolve_repo_context_summary(job.repo_full_name)
        repo_tokens = estimate_tokens(repo_summary)
        parsed_context = normalize_and_budget_pr_files(
            repo_full_name=job.repo_full_name,
            pr_number=job.pr_number,
            head_sha=job.head_sha,
            raw_files=session.raw_files,
            file_contents=session.file_contents,
            token_budget=self._settings.token_budget,
            reserved_overhead_tokens=self._reserved_prompt_overhead() + repo_tokens,
        )
        parsed_context.repo_context_summary = repo_summary
        session.set_parsed_context(parsed_context)

        result = await self._security_agent.analyze(parsed_context)
        session.record_agent_result(result.to_agent_review_result())

        comment_body, _ = await active_commenter.post_review(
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
        commenter: GitHubCommenter | None = None,
    ) -> MultiAgentReviewResult:
        """Concurrent single-round multi-agent team pipeline."""
        active_commenter = commenter or self._commenter
        repo_summary = self._resolve_repo_context_summary(job.repo_full_name)
        repo_tokens = estimate_tokens(repo_summary)
        shared_context_budget, reserved_overhead = self._compute_multi_agent_diff_budget(
            rounds_multiplier=1
        )
        parsed_context = normalize_and_budget_pr_files(
            repo_full_name=job.repo_full_name,
            pr_number=job.pr_number,
            head_sha=job.head_sha,
            raw_files=session.raw_files,
            file_contents=session.file_contents,
            token_budget=shared_context_budget,
            reserved_overhead_tokens=reserved_overhead + repo_tokens,
        )
        parsed_context.repo_context_summary = repo_summary
        parsed_context.budget_report.budget_limit = self._settings.token_budget
        session.set_parsed_context(parsed_context)

        agents = self.active_agents
        per_agent_semaphore = asyncio.Semaphore(len(agents))

        async def _run_agent(agent: BaseAgent[Any]) -> AgentReviewResult:
            async with per_agent_semaphore:
                per_agent_cap = (
                    agent.estimate_overhead_tokens()
                    + parsed_context.budget_report.used_tokens
                    + repo_tokens
                    + 256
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

        fulfillment = await active_commenter.post_multi_agent_review(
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

    async def _process_consensus_debate(
        self,
        job: ReviewJob,
        session: SessionMemory,
        started_at: float,
        commenter: GitHubCommenter | None = None,
        review_id: str | None = None,
        base_branch: str | None = None,
        publish_to_github: bool = True,
    ) -> ConsensusReviewResult:
        """Full Debate -> Clustering -> Weighted Voting -> MetaAgent -> Routing -> Audit pipeline."""
        assert self._debate_engine is not None
        assert self._consensus_engine is not None
        active_commenter = commenter or self._commenter
        progress = self._progress_store
        repo_summary = self._resolve_repo_context_summary(job.repo_full_name, branch=base_branch)
        repo_tokens = estimate_tokens(repo_summary)

        shared_context_budget, reserved_overhead = self._compute_multi_agent_diff_budget(
            rounds_multiplier=self._debate_engine.max_rounds
        )
        parsed_context = normalize_and_budget_pr_files(
            repo_full_name=job.repo_full_name,
            pr_number=job.pr_number,
            head_sha=job.head_sha,
            raw_files=session.raw_files,
            file_contents=session.file_contents,
            token_budget=shared_context_budget,
            reserved_overhead_tokens=reserved_overhead + repo_tokens,
        )
        parsed_context.repo_context_summary = repo_summary
        parsed_context.budget_report.budget_limit = self._settings.token_budget
        session.set_parsed_context(parsed_context)

        agent_results_map, transcript = await self._debate_engine.run_debate(
            agents=self.active_agents,
            context=parsed_context,
            progress_store=progress,
            review_id=review_id,
        )
        for res in agent_results_map.values():
            session.record_agent_result(res)
        session.debate_transcript = transcript

        if progress is not None and review_id is not None:
            progress.set_stage(
                review_id,
                ReviewStage.CONSENSUS_VOTING,
                f"Clustering {len(transcript.final_claims)} claim(s) and tallying weighted votes.",
                active_agents=[],
            )

        remaining_tokens = max(0, self._settings.token_budget - transcript.total_tokens_estimated)
        outcome = await self._consensus_engine.evaluate(
            claims=transcript.final_claims,
            responses=transcript.all_responses,
            remaining_token_budget=remaining_tokens,
        )
        session.consensus_outcome = outcome

        if progress is not None and review_id is not None:
            if outcome.meta_arbitrations_triggered > 0:
                progress.set_stage(
                    review_id,
                    ReviewStage.META_ARBITRATION,
                    f"Meta-Agent resolved {outcome.meta_arbitrations_triggered} split vote(s).",
                    active_agents=["meta_agent"],
                )
                for dec in outcome.decisions:
                    if dec.arbitration is not None:
                        progress.add_event(
                            review_id,
                            stage=ReviewStage.META_ARBITRATION,
                            speaker="meta_agent",
                            event_type="arbitration",
                            message=(
                                f"Binding verdict {dec.arbitration.verdict.upper()} "
                                f"({dec.arbitration.final_confidence:.0%}) on {dec.cluster_id}: "
                                f"{dec.arbitration.rationale}"
                            ),
                        )
            if publish_to_github:
                progress.set_stage(
                    review_id,
                    ReviewStage.POSTING_COMMENTS,
                    (
                        f"Posting consensus review to GitHub "
                        f"({len(outcome.auto_post_findings)} auto-post, "
                        f"{len(outcome.human_review_findings)} human review)."
                    ),
                    active_agents=[],
                )
            else:
                progress.set_stage(
                    review_id,
                    ReviewStage.POSTING_COMMENTS,
                    (
                        f"Dashboard-only mode: skipping GitHub comment posting "
                        f"({len(outcome.auto_post_findings)} ready_dashboard_only, "
                        f"{len(outcome.human_review_findings)} human review)."
                    ),
                    active_agents=[],
                )

        latency_seconds = time.monotonic() - started_at
        provisional_audit = build_consensus_audit_record(
            job_id=job.job_id,
            repo_full_name=job.repo_full_name,
            pr_number=job.pr_number,
            head_sha=job.head_sha,
            pr_title=job.pr_title,
            latency_seconds=latency_seconds,
            token_budget_limit=self._settings.token_budget,
            transcript=transcript,
            outcome=outcome,
            audit_id=review_id,
            agent_results=agent_results_map,
            included_files=list(parsed_context.budget_report.included_files),
            publish_to_github=publish_to_github,
        )

        if publish_to_github:
            audit_url = f"{self._settings.dashboard_base_url}/reviews/{provisional_audit.audit_id}/audit"
            fulfillment = await active_commenter.post_consensus_review(
                repo_full_name=job.repo_full_name,
                pr_number=job.pr_number,
                head_sha=job.head_sha,
                outcome=outcome,
                audit=provisional_audit,
                model_used=self._settings.llm_model,
                deterministic_seed=self._settings.llm_seed,
                parsed_context=parsed_context,
                budget_report=parsed_context.budget_report,
                audit_url=audit_url,
            )
            session.comment_body = fulfillment.summary_body
            session.inline_comments_posted = fulfillment.inline_comments_posted
            inline_posted = fulfillment.inline_comments_posted
            used_fallback = fulfillment.used_fallback
        else:
            session.comment_body = ""
            session.inline_comments_posted = 0
            inline_posted = 0
            used_fallback = False

        final_audit = provisional_audit.model_copy(
            update={
                "latency_seconds": round(time.monotonic() - started_at, 3),
                "inline_comments_posted": inline_posted,
                "used_inline_fallback": used_fallback,
            }
        )
        if self._audit_store is not None:
            self._audit_store.record_audit(final_audit)

        if progress is not None and review_id is not None:
            progress.set_stage(
                review_id,
                ReviewStage.COMPLETED,
                (
                    f"Completed in {final_audit.latency_seconds:.2f}s "
                    f"({final_audit.debate_rounds_executed} round(s), "
                    f"{final_audit.total_tokens_used:,} tokens)."
                ),
                active_agents=[],
                audit_id=final_audit.audit_id,
            )

        base_snapshot = session.build_multi_agent_result(
            model_used=self._settings.llm_model,
            deterministic_seed=self._settings.llm_seed,
        )
        return ConsensusReviewResult(
            summary=base_snapshot.summary,
            agent_results=base_snapshot.agent_results,
            findings=[dec.finding.model_copy(deep=True) for dec in outcome.auto_post_findings + outcome.human_review_findings],
            model_used=base_snapshot.model_used,
            deterministic_seed=base_snapshot.deterministic_seed,
            total_tokens_estimated=final_audit.total_tokens_used,
            truncated=base_snapshot.truncated,
            debate_transcript=transcript.model_copy(deep=True),
            consensus_outcome=outcome.model_copy(deep=True),
            audit_record=final_audit.model_copy(deep=True),
        )

    async def _fetch_python_sources(
        self,
        job: ReviewJob,
        session: SessionMemory,
        github_client: GitHubClientProtocol | None = None,
    ) -> None:
        """Fetch changed Python files at head_sha via `contents:read` for AST line enrichment."""
        client = github_client or self._github_client
        for entry in session.raw_files:
            filename = str(entry.get("filename", "")).strip()
            status = str(entry.get("status", "modified"))
            if not filename or status == "removed":
                continue
            if detect_language(filename) != "python":
                continue
            try:
                content = await client.get_file_content(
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
