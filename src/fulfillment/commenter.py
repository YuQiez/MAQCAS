"""GitHub Pull Request commenting client."""

from __future__ import annotations

from typing import Any

from src.agents.schemas import SecurityReviewResult
from src.fulfillment.formatter import format_pr_review_comment
from src.parser.github_client import GitHubClientProtocol
from src.parser.models import TokenBudgetReport


class GitHubCommenter:
    """Formats Security Agent findings and posts them as a GitHub PR comment."""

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
        """Render the comment body and publish it via the GitHub REST API."""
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
