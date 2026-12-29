"""GitHub diff retrieval, AST/line-range normalization, and token budgeting."""

from src.parser.diff_parser import (
    estimate_tokens,
    extract_python_enclosing_symbols,
    normalize_and_budget_pr_files,
    parse_unified_patch,
)
from src.parser.github_client import GitHubClientProtocol, GitHubRestClient
from src.parser.models import (
    NormalizedHunk,
    ParsedPRContext,
    PullRequestFileDiff,
    TokenBudgetReport,
)

__all__ = [
    "GitHubClientProtocol",
    "GitHubRestClient",
    "NormalizedHunk",
    "ParsedPRContext",
    "PullRequestFileDiff",
    "TokenBudgetReport",
    "estimate_tokens",
    "extract_python_enclosing_symbols",
    "normalize_and_budget_pr_files",
    "parse_unified_patch",
]
