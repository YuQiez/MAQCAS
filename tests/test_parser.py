"""Tests for unified diff parsing, Python AST line normalization, GitHub REST client, and CR_07 budget cap."""

from __future__ import annotations

import base64

import httpx

from src.parser.diff_parser import (
    estimate_tokens,
    extract_python_enclosing_symbols,
    normalize_and_budget_pr_files,
    parse_unified_patch,
)
from src.parser.github_client import GitHubRestClient
from tests.conftest import SAMPLE_VULNERABLE_PATCH, SAMPLE_VULNERABLE_PYTHON_SOURCE


def test_parse_unified_patch_tracks_exact_added_line_ranges() -> None:
    hunks = parse_unified_patch(SAMPLE_VULNERABLE_PATCH)
    assert len(hunks) == 1
    hunk = hunks[0]
    assert hunk.new_start == 3
    assert hunk.added_line_numbers == [6, 7]
    assert hunk.changed_line_ranges == [(6, 7)]
    assert "L6: +" in hunk.patch_text
    assert "L7: +" in hunk.patch_text


def test_extract_python_enclosing_symbols_maps_class_and_method() -> None:
    symbols = extract_python_enclosing_symbols(
        source_code=SAMPLE_VULNERABLE_PYTHON_SOURCE,
        line_ranges=[(6, 7)],
    )
    assert symbols == ["UserRepository", "UserRepository.find_by_username"]


def test_extract_python_enclosing_symbols_handles_syntax_errors_safely() -> None:
    assert extract_python_enclosing_symbols("def broken(:\n    pass", [(1, 2)]) == []


def test_normalize_and_budget_enforces_100k_token_cap_cr07() -> None:
    # Build synthetic PR files totalling well over 120,000 tokens.
    huge_line = "x = 'sensitive_token_payload_0123456789'  # padding for token budget test\n"
    huge_patch = "@@ -1,1 +1,1200 @@\n" + "".join(f"+{huge_line}" for _ in range(1200))
    raw_files = [
        {
            "filename": f"src/module_{idx:02d}.py",
            "status": "added",
            "additions": 1200,
            "deletions": 0,
            "changes": 1200,
            "patch": huge_patch,
        }
        for idx in range(12)
    ]

    context = normalize_and_budget_pr_files(
        repo_full_name="acme/monorepo",
        pr_number=55,
        head_sha="abcdef1234567",
        raw_files=raw_files,
        token_budget=100_000,
        reserved_overhead_tokens=6_000,
    )

    assert context.budget_report.budget_limit == 100_000
    assert context.budget_report.truncated is True
    assert context.budget_report.total_estimated_tokens <= 100_000
    assert estimate_tokens(context.rendered_diff) + 6_000 <= 100_000
    assert len(context.budget_report.omitted_files) > 0

    # Verify ephemeral wipe clears all in-memory diff artifacts (CR_09).
    context.wipe()
    assert context.rendered_diff == ""
    assert context.files == []
    assert context.budget_report.included_files == []
    assert context.budget_report.omitted_files == []


async def test_github_rest_client_reads_files_contents_and_posts_comment() -> None:
    encoded_source = base64.b64encode(SAMPLE_VULNERABLE_PYTHON_SOURCE.encode("utf-8")).decode("ascii")
    captured_requests: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_requests.append((request.method, str(request.url)))
        if request.url.path == "/repos/acme/api/pulls/12/files":
            return httpx.Response(
                200,
                json=[{"filename": "app.py", "status": "modified", "patch": SAMPLE_VULNERABLE_PATCH}],
            )
        if request.url.path == "/repos/acme/api/contents/app.py":
            return httpx.Response(
                200,
                json={"encoding": "base64", "size": len(SAMPLE_VULNERABLE_PYTHON_SOURCE), "content": encoded_source},
            )
        if request.url.path == "/repos/acme/api/issues/12/comments":
            return httpx.Response(201, json={"id": 999, "html_url": "https://github.com/acme/api/pull/12#issuecomment-999"})
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(base_url="https://api.github.com", transport=transport) as http_client:
        client = GitHubRestClient(token="ghp_test", http_client=http_client)
        files = await client.get_pr_files("acme/api", 12)
        source = await client.get_file_content("acme/api", "app.py", "abc1234")
        comment = await client.post_pr_comment("acme/api", 12, "## MACQAS Review")

    assert len(files) == 1
    assert files[0]["filename"] == "app.py"
    assert source == SAMPLE_VULNERABLE_PYTHON_SOURCE
    assert comment["id"] == 999
    assert len(captured_requests) == 3
