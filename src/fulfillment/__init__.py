"""GitHub PR review formatting, inline comment mapping, consensus summaries, and commenting."""

from src.fulfillment.commenter import FulfillmentResult, GitHubCommenter
from src.fulfillment.formatter import (
    build_consensus_inline_comments,
    build_inline_review_comments,
    format_consensus_inline_comment,
    format_consensus_summary_comment,
    format_inline_finding_comment,
    format_multi_agent_summary_comment,
    format_pr_review_comment,
)

__all__ = [
    "FulfillmentResult",
    "GitHubCommenter",
    "build_consensus_inline_comments",
    "build_inline_review_comments",
    "format_consensus_inline_comment",
    "format_consensus_summary_comment",
    "format_inline_finding_comment",
    "format_multi_agent_summary_comment",
    "format_pr_review_comment",
]
