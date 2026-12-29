"""GitHub Pull Request commenting and inline review fulfillment client."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from src.agents.schemas import MultiAgentReviewResult, SecurityReviewResult
from src.consensus.audit import ConsensusAuditRecord
from src.consensus.engine import ConsensusOutcome
from src.fulfillment.formatter import (
    build_consensus_inline_comments,
    build_inline_review_comments,
    format_consensus_summary_comment,
    format_multi_agent_summary_comment,
    format_pr_review_comment,
)
from src.parser.github_client import GitHubClientProtocol
from src.parser.models import ParsedPRContext, TokenBudgetReport

logger = logging.getLogger(__name__)


@dataclass
class FulfillmentResult:
    """Outcome of publishing a multi-agent PR review to GitHub."""

    summary_body: str
    inline_comments_attempted: int
    inline_comments_posted: int
    used_fallback: bool
    api_response: dict[str, Any]


class GitHubCommenter:
    """Formats MACQAS findings and publishes summary and inline line-level PR reviews."""

    def __init__(self, github_client: GitHubClientProtocol) -> None:
        self._github_client = github_client

    async def post_review(
        self,
        repo_full_name: str,
        pr_number: int,
        head_sha: str,
        result: SecurityReviewResult,
        budget_report: TokenBudgetReport | None = None,
    ) -> tuple[str, dict[str, Any]]:
        """Render the Iteration 1 security summary comment and publish via REST API."""
        body = format_pr_review_comment(
            result=result,
            head_sha=head_sha,
            budget_report=budget_report,
        )
        response = await self._github_client.post_pr_comment(
            repo_full_name=repo_full_name,
            pr_number=pr_number,
            body=body,
        )
        return body, response

    async def post_multi_agent_review(
        self,
        repo_full_name: str,
        pr_number: int,
        head_sha: str,
        result: MultiAgentReviewResult,
        parsed_context: ParsedPRContext | None = None,
        budget_report: TokenBudgetReport | None = None,
    ) -> FulfillmentResult:
        """Publish combined categorized summary plus inline diff comments with safe fallback.

        If GitHub rejects the inline review payload (e.g., 422 Unprocessable Entity on a
        diff line position), safely falls back to posting the complete categorized summary
        via the PR issue comment endpoint so no review output is lost.
        """
        effective_budget = budget_report or (
            parsed_context.budget_report if parsed_context is not None else None
        )
        ordered_findings = result.sorted_findings()
        inline_comments, _ = build_inline_review_comments(
            findings=ordered_findings,
            parsed_context=parsed_context,
        )
        summary_body = format_multi_agent_summary_comment(
            result=result,
            head_sha=head_sha,
            budget_report=effective_budget,
        )

        supports_inline = callable(getattr(self._github_client, "post_pr_review", None))
        if inline_comments and supports_inline:
            try:
                api_response = await self._github_client.post_pr_review(
                    repo_full_name=repo_full_name,
                    pr_number=pr_number,
                    commit_id=head_sha,
                    body=summary_body,
                    comments=inline_comments,
                    event="COMMENT",
                )
                return FulfillmentResult(
                    summary_body=summary_body,
                    inline_comments_attempted=len(inline_comments),
                    inline_comments_posted=len(inline_comments),
                    used_fallback=False,
                    api_response=api_response,
                )
            except Exception:
                logger.warning(
                    "GitHub rejected inline PR review for %s#%s (%d comment(s)); "
                    "falling back to general PR summary comment.",
                    repo_full_name,
                    pr_number,
                    len(inline_comments),
                    exc_info=True,
                )
                fallback_body = format_multi_agent_summary_comment(
                    result=result,
                    head_sha=head_sha,
                    budget_report=effective_budget,
                    inline_fallback_notice=True,
                )
                api_response = await self._github_client.post_pr_comment(
                    repo_full_name=repo_full_name,
                    pr_number=pr_number,
                    body=fallback_body,
                )
                return FulfillmentResult(
                    summary_body=fallback_body,
                    inline_comments_attempted=len(inline_comments),
                    inline_comments_posted=0,
                    used_fallback=True,
                    api_response=api_response,
                )

        api_response = await self._github_client.post_pr_comment(
            repo_full_name=repo_full_name,
            pr_number=pr_number,
            body=summary_body,
        )
        return FulfillmentResult(
            summary_body=summary_body,
            inline_comments_attempted=len(inline_comments),
            inline_comments_posted=0,
            used_fallback=bool(inline_comments and not supports_inline),
            api_response=api_response,
        )

    async def post_consensus_review(
        self,
        repo_full_name: str,
        pr_number: int,
        head_sha: str,
        outcome: ConsensusOutcome,
        audit: ConsensusAuditRecord,
        model_used: str = "",
        deterministic_seed: int = 42,
        parsed_context: ParsedPRContext | None = None,
        budget_report: TokenBudgetReport | None = None,
        audit_url: str | None = None,
    ) -> FulfillmentResult:
        """Publish consensus summary + inline comments for >= 0.8 findings with safe fallback."""
        effective_budget = budget_report or (
            parsed_context.budget_report if parsed_context is not None else None
        )
        inline_comments, _ = build_consensus_inline_comments(
            decisions=outcome.auto_post_findings,
            parsed_context=parsed_context,
            audit_url=audit_url,
        )
        summary_body = format_consensus_summary_comment(
            outcome=outcome,
            audit=audit,
            model_used=model_used,
            deterministic_seed=deterministic_seed,
            budget_report=effective_budget,
            audit_url=audit_url,
        )

        supports_inline = callable(getattr(self._github_client, "post_pr_review", None))
        if inline_comments and supports_inline:
            try:
                api_response = await self._github_client.post_pr_review(
                    repo_full_name=repo_full_name,
                    pr_number=pr_number,
                    commit_id=head_sha,
                    body=summary_body,
                    comments=inline_comments,
                    event="COMMENT",
                )
                return FulfillmentResult(
                    summary_body=summary_body,
                    inline_comments_attempted=len(inline_comments),
                    inline_comments_posted=len(inline_comments),
                    used_fallback=False,
                    api_response=api_response,
                )
            except Exception:
                logger.warning(
                    "GitHub rejected consensus inline PR review for %s#%s; "
                    "falling back to general PR summary comment.",
                    repo_full_name,
                    pr_number,
                    exc_info=True,
                )
                fallback_body = format_consensus_summary_comment(
                    outcome=outcome,
                    audit=audit,
                    model_used=model_used,
                    deterministic_seed=deterministic_seed,
                    budget_report=effective_budget,
                    inline_fallback_notice=True,
                    audit_url=audit_url,
                )
                api_response = await self._github_client.post_pr_comment(
                    repo_full_name=repo_full_name,
                    pr_number=pr_number,
                    body=fallback_body,
                )
                return FulfillmentResult(
                    summary_body=fallback_body,
                    inline_comments_attempted=len(inline_comments),
                    inline_comments_posted=0,
                    used_fallback=True,
                    api_response=api_response,
                )

        api_response = await self._github_client.post_pr_comment(
            repo_full_name=repo_full_name,
            pr_number=pr_number,
            body=summary_body,
        )
        return FulfillmentResult(
            summary_body=summary_body,
            inline_comments_attempted=len(inline_comments),
            inline_comments_posted=0,
            used_fallback=bool(inline_comments and not supports_inline),
            api_response=api_response,
        )
