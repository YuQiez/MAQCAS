"""Ephemeral in-memory data structures for PR diff parsing and token accounting."""

from __future__ import annotations

from pydantic import BaseModel, Field


class NormalizedHunk(BaseModel):
    """Normalized unified diff hunk with exact new-file line ranges and AST context."""

    old_start: int = Field(..., ge=0)
    old_lines: int = Field(..., ge=0)
    new_start: int = Field(..., ge=0)
    new_lines: int = Field(..., ge=0)
    added_line_numbers: list[int] = Field(default_factory=list)
    right_side_line_numbers: list[int] = Field(default_factory=list)
    changed_line_ranges: list[tuple[int, int]] = Field(default_factory=list)
    enclosing_symbols: list[str] = Field(default_factory=list)
    patch_text: str = Field(default="")


class PullRequestFileDiff(BaseModel):
    """In-memory representation of a single changed file in a GitHub PR."""

    filename: str
    status: str = Field(default="modified")
    additions: int = Field(default=0, ge=0)
    deletions: int = Field(default=0, ge=0)
    changes: int = Field(default=0, ge=0)
    language: str = Field(default="unknown")
    patch: str | None = None
    hunks: list[NormalizedHunk] = Field(default_factory=list)


class TokenBudgetReport(BaseModel):
    """Accounting report enforcing the 100,000-token cap per PR review (CR_07)."""

    budget_limit: int = Field(..., ge=1)
    reserved_overhead_tokens: int = Field(..., ge=0)
    used_tokens: int = Field(..., ge=0)
    total_estimated_tokens: int = Field(..., ge=0)
    truncated: bool = Field(default=False)
    included_files: list[str] = Field(default_factory=list)
    omitted_files: list[str] = Field(default_factory=list)


class ParsedPRContext(BaseModel):
    """Ephemeral review payload kept strictly in memory and wiped on completion (CR_09)."""

    repo_full_name: str
    pr_number: int = Field(..., gt=0)
    head_sha: str
    files: list[PullRequestFileDiff] = Field(default_factory=list)
    rendered_diff: str = Field(default="")
    repo_context_summary: str = Field(default="")
    budget_report: TokenBudgetReport

    def resolve_inline_line_range(
        self,
        file_path: str,
        line_start: int,
        line_end: int,
    ) -> tuple[int, int] | None:
        """Map `(line_start, line_end)` to valid right-side diff lines within a single hunk.

        Returns `(start, end)` if the finding can be anchored as a GitHub inline review comment,
        or `None` if the lines are outside every parsed diff hunk for `file_path`.
        """
        normalized_target = file_path.lstrip("./")
        for file_diff in self.files:
            if file_diff.filename.lstrip("./") != normalized_target:
                continue
            for hunk in file_diff.hunks:
                valid_lines = hunk.right_side_line_numbers or hunk.added_line_numbers
                if not valid_lines:
                    continue
                valid_set = set(valid_lines)
                if line_end in valid_set:
                    if line_start < line_end and line_start in valid_set:
                        return (line_start, line_end)
                    return (line_end, line_end)
                overlapping = [ln for ln in valid_lines if line_start <= ln <= line_end]
                if overlapping:
                    return (min(overlapping), max(overlapping))
        return None

    def wipe(self) -> None:
        """Clear all transient PR diff text and file artifacts from memory (CR_09)."""
        for file_diff in self.files:
            file_diff.patch = None
            for hunk in file_diff.hunks:
                hunk.patch_text = ""
                hunk.added_line_numbers.clear()
                hunk.right_side_line_numbers.clear()
                hunk.changed_line_ranges.clear()
                hunk.enclosing_symbols.clear()
            file_diff.hunks.clear()
        self.files.clear()
        self.rendered_diff = ""
        self.repo_context_summary = ""
        self.budget_report.included_files.clear()
        self.budget_report.omitted_files.clear()
