"""FastAPI application factory and lifespan management for MACQAS."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from src.agents.clean_code_agent import CleanCodeAgent
from src.agents.llm_client import CommercialLLMClient, DeterministicLLMClient
from src.agents.performance_agent import PerformanceAgent
from src.agents.security_agent import SecurityAgent
from src.config.settings import MACQASSettings, get_settings
from src.consensus.audit import AuditStore
from src.consensus.config import ConsensusConfig
from src.consensus.engine import ConsensusEngine
from src.consensus.meta_agent import MetaAgent
from src.dashboard.benchmark_router import benchmark_router
from src.dashboard.router import dashboard_router
from src.evaluation.benchmark_service import BenchmarkService, BenchmarkStore
from src.evaluation.sast_runner import SastBanditRunner
from src.fulfillment.commenter import GitHubCommenter
from src.ingestion.queue import RedisReviewQueue, ReviewQueue
from src.ingestion.webhook import router as webhook_router
from src.orchestrator.debate import DebateEngine
from src.orchestrator.progress import ReviewProgressStore
from src.orchestrator.runner import ReviewOrchestrator
from src.parser.github_client import GitHubClientProtocol, GitHubRestClient
from src.parser.repo_context import RepositoryContextStore
from src.storage.sqlite_store import SQLiteStateStore


def create_app(
    settings: MACQASSettings | None = None,
    queue: ReviewQueue | None = None,
    orchestrator: ReviewOrchestrator | None = None,
    audit_store: AuditStore | None = None,
    consensus_config: ConsensusConfig | None = None,
    repo_store: RepositoryContextStore | None = None,
    progress_store: ReviewProgressStore | None = None,
    github_client: GitHubClientProtocol | None = None,
    benchmark_store: BenchmarkStore | None = None,
    sast_runner: SastBanditRunner | None = None,
    llm_client_override: DeterministicLLMClient | None = None,
) -> FastAPI:
    """Create and configure the MACQAS FastAPI application."""
    resolved_settings = settings or get_settings()
    resolved_consensus_config = consensus_config or ConsensusConfig.from_settings(resolved_settings)
    resolved_progress_store = progress_store or ReviewProgressStore()

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        owns_queue = queue is None
        active_queue: ReviewQueue = queue or RedisReviewQueue(
            redis_url=resolved_settings.redis_url,
            queue_key=resolved_settings.redis_queue_key,
        )

        owned_sqlite: SQLiteStateStore | None = None
        if audit_store is None or repo_store is None or benchmark_store is None:
            owned_sqlite = SQLiteStateStore(resolved_settings.macqas_state_db_path)

        active_audit_store = audit_store or AuditStore(sqlite_store=owned_sqlite)
        active_repo_store = repo_store or RepositoryContextStore(sqlite_store=owned_sqlite)
        active_benchmark_store = benchmark_store or BenchmarkStore(sqlite_store=owned_sqlite)

        application.state.review_queue = active_queue
        application.state.audit_store = active_audit_store
        application.state.repo_store = active_repo_store
        application.state.benchmark_store = active_benchmark_store
        application.state.progress_store = resolved_progress_store
        application.state.consensus_config = resolved_consensus_config
        application.state.background_review_tasks = set()

        owned_github_client: GitHubRestClient | None = None
        llm_client: CommercialLLMClient | None = None
        active_orchestrator = orchestrator

        if github_client is not None:
            application.state.github_client = github_client

        if active_orchestrator is None:
            active_github: GitHubClientProtocol
            if github_client is not None:
                active_github = github_client
            else:
                owned_github_client = GitHubRestClient(
                    token=resolved_settings.github_token.get_secret_value(),
                    api_base_url=resolved_settings.github_api_base_url,
                    timeout_seconds=resolved_settings.github_timeout_seconds,
                )
                active_github = owned_github_client
                application.state.github_client = owned_github_client

            llm_client = CommercialLLMClient(
                api_key=resolved_settings.llm_api_key.get_secret_value(),
                api_base_url=resolved_settings.llm_api_base_url,
                timeout_seconds=resolved_settings.llm_timeout_seconds,
                provider=resolved_settings.llm_provider,
            )
            security_agent = SecurityAgent(llm_client=llm_client, settings=resolved_settings)
            performance_agent = PerformanceAgent(llm_client=llm_client, settings=resolved_settings)
            clean_code_agent = CleanCodeAgent(llm_client=llm_client, settings=resolved_settings)
            commenter = GitHubCommenter(github_client=active_github)

            debate_engine: DebateEngine | None = None
            consensus_engine: ConsensusEngine | None = None
            if resolved_settings.enable_consensus_debate:
                meta_agent = MetaAgent(llm_client=llm_client, settings=resolved_settings)
                debate_engine = DebateEngine(
                    max_rounds=resolved_consensus_config.max_debate_rounds,
                    confidence_shift_threshold=resolved_consensus_config.convergence_confidence_delta,
                    token_budget=resolved_settings.token_budget,
                )
                consensus_engine = ConsensusEngine(
                    config=resolved_consensus_config,
                    meta_agent=meta_agent,
                )

            active_orchestrator = ReviewOrchestrator(
                settings=resolved_settings,
                github_client=active_github,
                security_agent=security_agent,
                performance_agent=performance_agent,
                clean_code_agent=clean_code_agent,
                debate_engine=debate_engine,
                consensus_engine=consensus_engine,
                audit_store=active_audit_store,
                repo_store=active_repo_store,
                progress_store=resolved_progress_store,
                commenter=commenter,
            )

        application.state.orchestrator = active_orchestrator

        benchmark_llm: DeterministicLLMClient
        if llm_client_override is not None:
            benchmark_llm = llm_client_override
        elif llm_client is not None:
            benchmark_llm = llm_client
        else:
            sec_llm = getattr(getattr(active_orchestrator, "_security_agent", None), "_llm_client", None)
            if sec_llm is not None:
                benchmark_llm = sec_llm
            else:
                llm_client = CommercialLLMClient(
                    api_key=resolved_settings.llm_api_key.get_secret_value(),
                    api_base_url=resolved_settings.llm_api_base_url,
                    timeout_seconds=resolved_settings.llm_timeout_seconds,
                    provider=resolved_settings.llm_provider,
                )
                benchmark_llm = llm_client

        application.state.benchmark_service = BenchmarkService(
            settings=resolved_settings,
            orchestrator=active_orchestrator,
            llm_client=benchmark_llm,
            store=active_benchmark_store,
            sast_runner=sast_runner,
        )

        stop_event = asyncio.Event()
        worker_task: asyncio.Task[None] | None = None
        if resolved_settings.enable_background_worker:
            worker_task = asyncio.create_task(
                active_orchestrator.run_worker(queue=active_queue, stop_event=stop_event)
            )

        try:
            yield
        finally:
            bg_tasks = getattr(application.state, "background_review_tasks", set())
            if bg_tasks:
                await asyncio.gather(*list(bg_tasks), return_exceptions=True)
            if worker_task is not None:
                stop_event.set()
                await worker_task
            if owned_github_client is not None:
                await owned_github_client.close()
            if llm_client is not None:
                await llm_client.close()
            if owns_queue:
                await active_queue.close()
            if owned_sqlite is not None:
                owned_sqlite.close()

    application = FastAPI(
        title=resolved_settings.app_name,
        version="1.0.0",
        description="MACQAS: Multi-Agent Code Quality Assurance System — Core Review & Consensus Microservice",
        lifespan=lifespan,
    )

    if settings is not None:
        application.dependency_overrides[get_settings] = lambda: resolved_settings

    application.include_router(webhook_router)
    application.include_router(dashboard_router)
    application.include_router(benchmark_router)

    @application.get("/health", tags=["system"])
    async def health() -> dict[str, object]:
        return {
            "status": "ok",
            "service": resolved_settings.app_name,
            "token_budget": resolved_settings.token_budget,
            "max_concurrent_reviews": resolved_settings.max_concurrent_reviews,
            "agents": ["security", "performance", "clean_code"],
            "consensus_enabled": resolved_settings.enable_consensus_debate,
        }

    return application


app = create_app()
