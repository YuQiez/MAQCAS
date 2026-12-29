"""Least-privilege async GitHub REST API client using HTTPX (no local git cloning)."""

from __future__ import annotations

import base64
from typing import Any, Protocol, runtime_checkable

import httpx

MAX_CONTENT_BYTES = 512 * 1024  # 512 KiB safety ceiling for AST enrichment reads


@runtime_checkable
class GitHubClientProtocol(Protocol):
    """Protocol for GitHub PR REST operations (contents:read, pull_requests:write)."""

    async def get_pr_files(self, repo_full_name: str, pr_number: int) -> list[dict[str, Any]]:
        """Retrieve changed files and unified patches for a Pull Request."""
        ...

    async def get_pr_details(self, repo_full_name: str, pr_number: int) -> dict[str, Any]:
        """Retrieve Pull Request metadata (head/base SHAs, title, state, html_url)."""
        ...

    async def get_repo_tree(self, repo_full_name: str, ref: str) -> list[dict[str, Any]]:
        """Retrieve recursive repository file path entries via Git Trees REST API (no git clone)."""
        ...

    async def get_pr_details(self, repo_full_name: str, pr_number: int) -> dict[str, Any]:
        """Fetch single Pull Request metadata via GitHub REST API."""
        response = await self._client.get(f"/repos/{repo_full_name}/pulls/{pr_number}")
        response.raise_for_status()
        data = response.json()
        return data if isinstance(data, dict) else {}

    async def get_repo_tree(self, repo_full_name: str, ref: str) -> list[dict[str, Any]]:
        """Fetch recursive repository file paths via Git Trees REST API (no git clone)."""
        response = await self._client.get(
            f"/repos/{repo_full_name}/git/trees/{ref}",
            params={"recursive": "1"},
        )
        if response.status_code in (404, 409):
            return []
        response.raise_for_status()
        payload = response.json()
        tree = payload.get("tree") if isinstance(payload, dict) else None
        return tree if isinstance(tree, list) else []

    async def get_file_content(
        self,
        repo_full_name: str,
        file_path: str,
        ref: str,
    ) -> str | None:
        """Retrieve UTF-8 file contents at a specific commit SHA for static AST normalization."""
        ...

    async def post_pr_comment(
        self,
        repo_full_name: str,
        pr_number: int,
        body: str,
    ) -> dict[str, Any]:
        """Post a comment on a Pull Request via the GitHub Issues Comments API."""
        ...

    async def post_pr_review(
        self,
        repo_full_name: str,
        pr_number: int,
        commit_id: str,
        body: str,
        comments: list[dict[str, Any]],
        event: str = "COMMENT",
    ) -> dict[str, Any]:
        """Post a Pull Request review containing a summary body and inline line comments."""
        ...

    async def close(self) -> None:
        """Close the underlying HTTP transport."""
        ...


class GitHubRestClient:
    """Async HTTPX implementation of GitHub REST API calls for MACQAS."""

    def __init__(
        self,
        token: str,
        api_base_url: str = "https://api.github.com",
        timeout_seconds: float = 30.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._api_base_url = api_base_url.rstrip("/")
        self._owns_client = http_client is None
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "MACQAS/0.1.0",
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self._client = http_client or httpx.AsyncClient(
            base_url=self._api_base_url,
            headers=headers,
            timeout=httpx.Timeout(timeout_seconds),
        )

    async def get_pr_files(self, repo_full_name: str, pr_number: int) -> list[dict[str, Any]]:
        """Fetch paginated PR file metadata and unified diff patches."""
        files: list[dict[str, Any]] = []
        page = 1
        while True:
            response = await self._client.get(
                f"/repos/{repo_full_name}/pulls/{pr_number}/files",
                params={"per_page": 100, "page": page},
            )
            response.raise_for_status()
            batch = response.json()
            if not isinstance(batch, list) or not batch:
                break
            files.extend(batch)
            if len(batch) < 100:
                break
            page += 1
        return files

    async def get_pr_details(self, repo_full_name: str, pr_number: int) -> dict[str, Any]:
        """Fetch single Pull Request metadata via GitHub REST API."""
        response = await self._client.get(f"/repos/{repo_full_name}/pulls/{pr_number}")
        response.raise_for_status()
        data = response.json()
        return data if isinstance(data, dict) else {}

    async def get_repo_tree(self, repo_full_name: str, ref: str) -> list[dict[str, Any]]:
        """Fetch recursive repository file paths via Git Trees REST API (no git clone)."""
        response = await self._client.get(
            f"/repos/{repo_full_name}/git/trees/{ref}",
            params={"recursive": "1"},
        )
        if response.status_code in (404, 409):
            return []
        response.raise_for_status()
        payload = response.json()
        tree = payload.get("tree") if isinstance(payload, dict) else None
        return tree if isinstance(tree, list) else []

    async def get_file_content(
        self,
        repo_full_name: str,
        file_path: str,
        ref: str,
    ) -> str | None:
        """Fetch UTF-8 source text at `ref` using `contents:read` permission."""
        response = await self._client.get(
            f"/repos/{repo_full_name}/contents/{file_path}",
            params={"ref": ref},
        )
        if response.status_code == 404:
            return None
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict) or payload.get("encoding") != "base64":
            return None
        size = payload.get("size", 0)
        if isinstance(size, int) and size > MAX_CONTENT_BYTES:
            return None
        encoded = payload.get("content", "")
        if not isinstance(encoded, str) or not encoded:
            return None
        try:
            raw_bytes = base64.b64decode(encoded)
            return raw_bytes.decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            return None

    async def post_pr_comment(
        self,
        repo_full_name: str,
        pr_number: int,
        body: str,
    ) -> dict[str, Any]:
        """Post a Markdown review summary to a Pull Request (`pull_requests:write`)."""
        response = await self._client.post(
            f"/repos/{repo_full_name}/issues/{pr_number}/comments",
            json={"body": body},
        )
        response.raise_for_status()
        data = response.json()
        return data if isinstance(data, dict) else {"status": "posted"}

    async def post_pr_review(
        self,
        repo_full_name: str,
        pr_number: int,
        commit_id: str,
        body: str,
        comments: list[dict[str, Any]],
        event: str = "COMMENT",
    ) -> dict[str, Any]:
        """Post a Pull Request review with inline diff comments (`pull_requests:write`)."""
        payload: dict[str, Any] = {
            "commit_id": commit_id,
            "body": body,
            "event": event,
            "comments": comments,
        }
        response = await self._client.post(
            f"/repos/{repo_full_name}/pulls/{pr_number}/reviews",
            json=payload,
        )
        response.raise_for_status()
        data = response.json()
        return data if isinstance(data, dict) else {"status": "reviewed"}

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()
