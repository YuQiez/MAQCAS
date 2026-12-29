"""FastAPI application factory and lifespan management for MACQAS."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from src.agents.clean_code_agent import CleanCodeAgent
from src.agents.llm_client import CommercialLLMClient
from src.agents.performance_agent import PerformanceAgent
from src.agents.security_agent import SecurityAgent
from src.config.settings import MACQASSettings, get_settings
from src.fulfillment.commenter import GitHubCommenter
from src.ingestion.queue import RedisReviewQueue, ReviewQueue
from src.ingestion.webhook import router as webhook_router
from src.orchestrator.runner import ReviewOrchestrator
from src.parser.github_client import GitHubRestClient


def create_app(
    settings: MACQASSettings | None = None,
    queue: ReviewQueue | None = None,
    orchestrator: ReviewOrchestrator | None = None,
) -> FastAPI:
    """Create and configure the MACQAS FastAPI application."""
    resolved_settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        owns_queue = queue is None
        active_queue: ReviewQueue = queue or RedisReviewQueue(
            redis_url=resolved_settings.redis_url,
            queue_key=resolved_settings.redis_queue_key,
        )
        application.state.review_queue = active_queue

        github_client: GitHubRestClient | None = None
        llm_client: CommercialLLMClient | None = None
        active_orchestrator = orchestrator

        if active_orchestrator is None:
            github_client = GitHubRestClient(
                token=resolved_settings.github_token.get_secret_value(),
                api_base_url=resolved_settings.github_api_base_url,
                timeout_seconds=resolved_settings.github_timeout_seconds,
            )
            llm_client = CommercialLLMClient(
                api_key=resolved_settings.llm_api_key.get_secret_value(),
                api_base_url=resolved_settings.llm_api_base_url,
                timeout_seconds=resolved_settings.llm_timeout_seconds,
                provider=resolved_settings.llm_provider,
            )
            security_agent = SecurityAgent(llm_client=llm_client, settings=resolved_settings)
            performance_agent = PerformanceAgent(llm_client=llm_client, settings=resolved_settings)
            clean_code_agent = CleanCodeAgent(llm_client=llm_client, settings=resolved_settings)
            commenter = GitHubCommenter(github_client=github_client)
            active_orchestrator = ReviewOrchestrator(
                settings=resolved_settings,
                github_client=github_client,
                security_agent=security_agent,
                performance_agent=performance_agent,
                clean_code_agent=clean_code_agent,
                commenter=commenter,
            )

        application.state.orchestrator = active_orchestrator

        stop_event = asyncio.Event()
        worker_task: asyncio.Task[None] | None = None
        if resolved_settings.enable_background_worker:
            worker_task = asyncio.create_task(
                active_orchestrator.run_worker(queue=active_queue, stop_event=stop_event)
            )

        try:
            yield
        finally:
            if worker_task is not None:
                stop_event.set()
                await worker_task
            if github_client is not None:
                await github_client.close()
            if llm_client is not None:
                await llm_client.close()
            if owns_queue:
                await active_queue.close()

    application = FastAPI(
        title=resolved_settings.app_name,
        version="0.2.0",
        description="Multi-Agent Code Quality Assurance System (Iteration 2 - Multi-Agent Team)",
        lifespan=lifespan,
    )

    if settings is not None:
        application.dependency_overrides[get_settings] = lambda: resolved_settings

    application.include_router(webhook_router)

    @application.get("/health", tags=["system"])
    async def health() -> dict[str, object]:
        return {
            "status": "ok",
            "service": resolved_settings.app_name,
            "token_budget": resolved_settings.token_budget,
            "max_concurrent_reviews": resolved_settings.max_concurrent_reviews,
            "agents": ["security", "performance", "clean_code"],
        }

    return application


app = create_app()
