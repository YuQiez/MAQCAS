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
from src.parser.repo_context import (
    RepositoryContextProfile,
    RepositoryContextStore,
    extract_dependencies_from_pyproject,
    extract_dependencies_from_requirements,
    initialize_repository_profile,
)

__all__ = [
    "GitHubClientProtocol",
    "GitHubRestClient",
    "NormalizedHunk",
    "ParsedPRContext",
    "PullRequestFileDiff",
    "RepositoryContextProfile",
    "RepositoryContextStore",
    "TokenBudgetReport",
    "estimate_tokens",
    "extract_dependencies_from_pyproject",
    "extract_dependencies_from_requirements",
    "extract_python_enclosing_symbols",
    "initialize_repository_profile",
    "normalize_and_budget_pr_files",
    "parse_unified_patch",
]
