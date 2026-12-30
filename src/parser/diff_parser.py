"""Unified diff parser, static Python AST line-range normalizer, and token cap enforcer."""

from __future__ import annotations

import ast
import math
import re
from pathlib import PurePosixPath
from typing import Any

from src.config.settings import MAX_TOKEN_BUDGET_CAP
from src.parser.models import (
    NormalizedHunk,
    ParsedPRContext,
    PullRequestFileDiff,
    TokenBudgetReport,
)

HUNK_HEADER_RE = re.compile(
    r"^@@ -(?P<old_start>\d+)(?:,(?P<old_lines>\d+))? \+(?P<new_start>\d+)(?:,(?P<new_lines>\d+))? @@"
)
TOKEN_SPLIT_RE = re.compile(r"\w+|[^\w\s]", re.UNICODE)

EXTENSION_LANGUAGE_MAP: dict[str, str] = {
    ".py": "python",
    ".js": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".jsx": "javascript",
    ".go": "go",
    ".java": "java",
    ".rb": "ruby",
    ".rs": "rust",
    ".php": "php",
    ".cs": "csharp",
    ".c": "c",
    ".cpp": "cpp",
    ".h": "c",
    ".hpp": "cpp",
    ".sh": "shell",
    ".sql": "sql",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".json": "json",
    ".toml": "toml",
    ".tf": "terraform",
    ".dockerfile": "dockerfile",
}


def detect_language(filename: str) -> str:
    """Infer a normalized language label from the file path."""
    path = PurePosixPath(filename)
    if path.name.lower() == "dockerfile":
        return "dockerfile"
    return EXTENSION_LANGUAGE_MAP.get(path.suffix.lower(), "unknown")


def estimate_tokens(text: str) -> int:
    """Conservatively estimate LLM tokens without external tokenizer downloads.

    Uses the maximum of regex word/punctuation count and a 3.5 chars/token floor so
    budget checks never underestimate and violate the 100,000-token ceiling (CR_07).
    """
    if not text:
        return 0
    char_estimate = math.ceil(len(text) / 3.5)
    piece_estimate = len(TOKEN_SPLIT_RE.findall(text))
    return max(char_estimate, piece_estimate)


def collapse_line_ranges(line_numbers: list[int]) -> list[tuple[int, int]]:
    """Collapse sorted positive line numbers into contiguous inclusive `(start, end)` ranges."""
    if not line_numbers:
        return []
    unique_sorted = sorted(set(line_numbers))
    ranges: list[tuple[int, int]] = []
    start = prev = unique_sorted[0]
    for line_no in unique_sorted[1:]:
        if line_no == prev + 1:
            prev = line_no
        else:
            ranges.append((start, prev))
            start = prev = line_no
    ranges.append((start, prev))
    return ranges


def parse_unified_patch(patch: str | None) -> list[NormalizedHunk]:
    """Parse a GitHub unified diff patch into normalized hunks with new-file line numbers."""
    if not patch:
        return []

    hunks: list[NormalizedHunk] = []
    current_meta: dict[str, int] | None = None
    current_lines: list[str] = []
    current_added: list[int] = []
    current_right_side: list[int] = []
    new_line_cursor = 0

    def _flush() -> None:
        if current_meta is None:
            return
        ranges = collapse_line_ranges(current_added)
        if not ranges and current_meta["new_lines"] > 0:
            end_line = current_meta["new_start"] + current_meta["new_lines"] - 1
            ranges = [(current_meta["new_start"], end_line)]
        hunks.append(
            NormalizedHunk(
                old_start=current_meta["old_start"],
                old_lines=current_meta["old_lines"],
                new_start=current_meta["new_start"],
                new_lines=current_meta["new_lines"],
                added_line_numbers=list(current_added),
                right_side_line_numbers=list(current_right_side),
                changed_line_ranges=ranges,
                patch_text="\n".join(current_lines),
            )
        )

    for raw_line in patch.splitlines():
        header_match = HUNK_HEADER_RE.match(raw_line)
        if header_match:
            _flush()
            old_start = int(header_match.group("old_start"))
            old_lines = int(header_match.group("old_lines") or "1")
            new_start = int(header_match.group("new_start"))
            new_lines = int(header_match.group("new_lines") or "1")
            current_meta = {
                "old_start": old_start,
                "old_lines": old_lines,
                "new_start": new_start,
                "new_lines": new_lines,
            }
            current_lines = [raw_line]
            current_added = []
            current_right_side = []
            new_line_cursor = new_start
            continue

        if current_meta is None:
            continue

        if raw_line.startswith("+") and not raw_line.startswith("+++"):
            current_added.append(new_line_cursor)
            current_right_side.append(new_line_cursor)
            current_lines.append(f"L{new_line_cursor}: {raw_line}")
            new_line_cursor += 1
        elif raw_line.startswith("-") and not raw_line.startswith("---"):
            current_lines.append(f"   : {raw_line}")
        elif raw_line.startswith("\\"):
            current_lines.append(raw_line)
        else:
            current_right_side.append(new_line_cursor)
            current_lines.append(f"L{new_line_cursor}: {raw_line}")
            new_line_cursor += 1

    _flush()
    return hunks


def extract_python_enclosing_symbols(
    source_code: str,
    line_ranges: list[tuple[int, int]],
) -> list[str]:
    """Statically map changed line ranges to enclosing Python classes/functions via `ast`.

    Never executes user code; returns an empty list if parsing fails.
    """
    if not source_code or not line_ranges:
        return []
    try:
        tree = ast.parse(source_code)
    except SyntaxError:
        return []

    symbols: set[str] = set()

    def _overlaps(start: int, end: int) -> bool:
        return any(not (end < r_start or start > r_end) for r_start, r_end in line_ranges)

    def _visit(node: ast.AST, scope: list[str]) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                start_line = getattr(child, "lineno", 0)
                end_line = getattr(child, "end_lineno", start_line) or start_line
                qualified = [*scope, child.name]
                if start_line > 0 and _overlaps(start_line, end_line):
                    symbols.add(".".join(qualified))
                _visit(child, qualified)
            else:
                _visit(child, scope)

    _visit(tree, [])
    return sorted(symbols)


def _format_file_section(file_diff: PullRequestFileDiff) -> str:
    """Render a normalized file diff with explicit line numbers and AST scope headers."""
    lines = [
        f"=== FILE: {file_diff.filename} (status={file_diff.status}, lang={file_diff.language}) ==="
    ]
    if not file_diff.hunks:
        lines.append("[No text patch available (binary, renamed without changes, or empty diff)]")
        return "\n".join(lines)

    for hunk in file_diff.hunks:
        ranges_str = ", ".join(f"L{s}-L{e}" for s, e in hunk.changed_line_ranges) or "none"
        symbols_str = ", ".join(hunk.enclosing_symbols) if hunk.enclosing_symbols else "module"
        lines.append(f"-- Changed Lines: {ranges_str} | AST Scope: {symbols_str} --")
        lines.append(hunk.patch_text)
    return "\n".join(lines)


def _truncate_text_to_tokens(text: str, max_tokens: int) -> str:
    """Deterministically truncate text along line boundaries to fit within `max_tokens`."""
    if max_tokens <= 0:
        return ""
    marker = "\n... [TRUNCATED TO ENFORCE TOKEN BUDGET]"
    marker_tokens = estimate_tokens(marker)
    if max_tokens <= marker_tokens:
        return ""

    kept_lines: list[str] = []
    used = 0
    allowed = max_tokens - marker_tokens
    for line in text.splitlines():
        line_tokens = estimate_tokens(line + "\n")
        if used + line_tokens > allowed:
            break
        kept_lines.append(line)
        used += line_tokens

    if not kept_lines:
        return ""
    return "\n".join(kept_lines) + marker


def _file_priority_key(entry: dict[str, Any]) -> tuple[int, str]:
    """Prioritize high-risk executable Python source files ahead of scripts/tests/docs/config (Ch. 3.2)."""
    filename = str(entry.get("filename", "")).strip()
    lower = filename.lower()
    is_test = lower.startswith("tests/") or "/tests/" in lower or PurePosixPath(lower).name.startswith("test_")
    is_aux = lower.startswith(("scripts/", "eval/", "benchmarks/", "examples/", "fixtures/"))
    lang = detect_language(filename)
    if lang == "python" and not is_test and not is_aux:
        tier = 0
    elif lang in ("sql", "shell", "dockerfile", "terraform", "javascript", "typescript", "php", "go", "java") and not is_aux:
        tier = 1
    elif lang == "python" and (is_test or is_aux):
        tier = 2
    else:
        tier = 3
    return (tier, filename)


def normalize_and_budget_pr_files(
    repo_full_name: str,
    pr_number: int,
    head_sha: str,
    raw_files: list[dict[str, Any]],
    file_contents: dict[str, str] | None = None,
    token_budget: int = MAX_TOKEN_BUDGET_CAP,
    reserved_overhead_tokens: int = 6_000,
) -> ParsedPRContext:
    """Normalize PR files, annotate Python AST scopes, and strictly enforce token budget (CR_07)."""
    effective_budget = min(token_budget, MAX_TOKEN_BUDGET_CAP)
    if reserved_overhead_tokens >= effective_budget:
        raise ValueError(
            f"reserved_overhead_tokens ({reserved_overhead_tokens}) must be less than "
            f"token_budget ({effective_budget})."
        )
    available_diff_tokens = effective_budget - reserved_overhead_tokens
    contents_map = file_contents or {}

    sorted_raw = sorted(raw_files, key=_file_priority_key)
    included_files_models: list[PullRequestFileDiff] = []
    included_names: list[str] = []
    omitted_names: list[str] = []
    rendered_sections: list[str] = []
    used_diff_tokens = 0
    truncated = False

    for entry in sorted_raw:
        filename = str(entry.get("filename", "")).strip()
        if not filename:
            continue
        language = detect_language(filename)
        patch = entry.get("patch") if isinstance(entry.get("patch"), str) else None
        hunks = parse_unified_patch(patch)

        if language == "python" and filename in contents_map and hunks:
            source_code = contents_map[filename]
            for hunk in hunks:
                hunk.enclosing_symbols = extract_python_enclosing_symbols(
                    source_code=source_code,
                    line_ranges=hunk.changed_line_ranges,
                )

        file_model = PullRequestFileDiff(
            filename=filename,
            status=str(entry.get("status", "modified")),
            additions=int(entry.get("additions", 0) or 0),
            deletions=int(entry.get("deletions", 0) or 0),
            changes=int(entry.get("changes", 0) or 0),
            language=language,
            patch=patch,
            hunks=hunks,
        )

        section_text = _format_file_section(file_model)
        separator_tokens = 2 if rendered_sections else 0
        section_tokens = estimate_tokens(section_text) + separator_tokens

        if used_diff_tokens + section_tokens <= available_diff_tokens:
            rendered_sections.append(section_text)
            used_diff_tokens += section_tokens
            included_files_models.append(file_model)
            included_names.append(filename)
            continue

        # Attempt a clean line-boundary truncation if significant budget remains.
        remaining_tokens = available_diff_tokens - used_diff_tokens - separator_tokens
        truncated = True
        if remaining_tokens > 40:
            clipped = _truncate_text_to_tokens(section_text, remaining_tokens)
            if clipped:
                clipped_tokens = estimate_tokens(clipped) + separator_tokens
                if used_diff_tokens + clipped_tokens <= available_diff_tokens:
                    rendered_sections.append(clipped)
                    used_diff_tokens += clipped_tokens
                    included_files_models.append(file_model)
                    included_names.append(filename)
                    continue
        omitted_names.append(filename)

    rendered_diff = "\n\n".join(rendered_sections)
    actual_rendered_tokens = estimate_tokens(rendered_diff)
    if actual_rendered_tokens > available_diff_tokens:
        rendered_diff = _truncate_text_to_tokens(rendered_diff, available_diff_tokens)
        actual_rendered_tokens = estimate_tokens(rendered_diff)
        truncated = True

    total_estimated = reserved_overhead_tokens + actual_rendered_tokens
    budget_report = TokenBudgetReport(
        budget_limit=effective_budget,
        reserved_overhead_tokens=reserved_overhead_tokens,
        used_tokens=actual_rendered_tokens,
        total_estimated_tokens=total_estimated,
        truncated=truncated,
        included_files=included_names,
        omitted_files=omitted_names,
    )

    return ParsedPRContext(
        repo_full_name=repo_full_name,
        pr_number=pr_number,
        head_sha=head_sha,
        files=included_files_models,
        rendered_diff=rendered_diff,
        budget_report=budget_report,
    )
