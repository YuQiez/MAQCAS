"""Sanitized, non-source Repository Context Profile built strictly via GitHub REST API (CR_09)."""

from __future__ import annotations

import re
import tomllib
from datetime import datetime, timezone
from pathlib import PurePosixPath
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from src.parser.github_client import GitHubClientProtocol
from src.storage.sqlite_store import SQLiteStateStore

MAX_TRACKED_PYTHON_PATHS = 200
DEP_NAME_RE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")


def extract_dependencies_from_pyproject(toml_text: str) -> tuple[list[str], str]:
    """Extract sorted package names and `requires-python` from pyproject.toml without keeping raw text."""
    if not toml_text:
        return [], ""
    try:
        data = tomllib.loads(toml_text)
    except (tomllib.TOMLDecodeError, ValueError):
        return [], ""

    packages: set[str] = set()
    python_requires = ""

    project = data.get("project")
    if isinstance(project, dict):
        req_py = project.get("requires-python")
        if isinstance(req_py, str):
            python_requires = req_py.strip()
        for spec in project.get("dependencies") or []:
            if isinstance(spec, str):
                match = DEP_NAME_RE.match(spec)
                if match:
                    packages.add(match.group(1).lower())
        opt_deps = project.get("optional-dependencies")
        if isinstance(opt_deps, dict):
            for group_specs in opt_deps.values():
                if isinstance(group_specs, list):
                    for spec in group_specs:
                        if isinstance(spec, str):
                            match = DEP_NAME_RE.match(spec)
                            if match:
                                packages.add(match.group(1).lower())

    tool = data.get("tool")
    if isinstance(tool, dict) and isinstance(tool.get("poetry"), dict):
        poetry_deps = tool["poetry"].get("dependencies")
        if isinstance(poetry_deps, dict):
            for name, spec in poetry_deps.items():
                if name.lower() == "python":
                    if isinstance(spec, str) and not python_requires:
                        python_requires = spec.strip()
                elif isinstance(name, str) and DEP_NAME_RE.match(name):
                    packages.add(name.lower())

    return sorted(packages), python_requires


def extract_dependencies_from_requirements(req_text: str) -> list[str]:
    """Extract clean package names only from requirements.txt (strips comments, URLs, credentials)."""
    if not req_text:
        return []
    packages: set[str] = set()
    for raw_line in req_text.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line or line.startswith(("-", "git+", "http://", "https://", "file:")):
            continue
        line = line.split("@", 1)[0].strip()
        match = DEP_NAME_RE.match(line)
        if match:
            packages.add(match.group(1).lower())
    return sorted(packages)


class RepositoryContextProfile(BaseModel):
    """Sanitized repository metadata keyed by (repo_full_name, branch) — zero raw source (CR_09)."""

    repo_full_name: str = Field(..., pattern=r"^[^/]+/[^/]+$")
    branch: str = Field(default="")
    default_branch: str = Field(default="main")
    python_files: list[str] = Field(default_factory=list)
    total_python_files: int = Field(default=0, ge=0)
    top_level_packages: list[str] = Field(default_factory=list)
    dependencies: list[str] = Field(default_factory=list)
    python_requires: str = Field(default="")
    has_pyproject: bool = Field(default=False)
    has_requirements: bool = Field(default=False)
    status: Literal["initialized"] = "initialized"
    access_mode: Literal["writable", "read_only_public"] = "writable"
    is_external: bool = Field(default=False)
    webhook_ready: bool = Field(default=False)
    initialized_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    @model_validator(mode="after")
    def _sync_branch_fields(self) -> RepositoryContextProfile:
        if not self.branch:
            self.branch = self.default_branch or "main"
        if not self.default_branch:
            self.default_branch = self.branch
        return self

    def to_prompt_summary(self) -> str:
        """Render a compact, non-PII, source-free context block for MACQAS agents."""
        deps_str = ", ".join(self.dependencies[:30]) if self.dependencies else "none detected"
        pkgs_str = ", ".join(self.top_level_packages[:15]) if self.top_level_packages else "root"
        sample_paths = ", ".join(self.python_files[:25]) if self.python_files else "none"
        return (
            f"Repository: {self.repo_full_name} (branch={self.branch})\n"
            f"Python Version Spec: {self.python_requires or 'unspecified'} | "
            f"Total Python Files: {self.total_python_files}\n"
            f"Top-Level Packages/Dirs: {pkgs_str}\n"
            f"Detected Dependencies: {deps_str}\n"
            f"Sample Python File Paths: {sample_paths}"
        )


class RepositoryContextStore:
    """Repository context store supporting in-memory or persistent SQLite storage keyed by (repo, branch)."""

    def __init__(self, sqlite_store: SQLiteStateStore | None = None) -> None:
        self._sqlite = sqlite_store
        self._profiles: dict[tuple[str, str], RepositoryContextProfile] = {}

    def upsert(self, profile: RepositoryContextProfile) -> RepositoryContextProfile:
        key = (profile.repo_full_name.lower(), profile.branch)
        self._profiles[key] = profile
        if self._sqlite is not None:
            self._sqlite.upsert_repo_profile(
                repo_full_name=profile.repo_full_name,
                branch=profile.branch,
                initialized_at=profile.initialized_at.isoformat(),
                payload=profile.model_dump(mode="json"),
            )
        return profile

    def get(
        self,
        repo_full_name: str,
        branch: str | None = None,
    ) -> RepositoryContextProfile | None:
        if self._sqlite is not None:
            raw = self._sqlite.get_repo_profile(repo_full_name, branch=branch)
            return RepositoryContextProfile.model_validate(raw) if raw else None

        repo_key = repo_full_name.lower()
        if branch:
            return self._profiles.get((repo_key, branch))
        matches = [p for (rk, _), p in self._profiles.items() if rk == repo_key]
        if not matches:
            return None
        return max(matches, key=lambda p: p.initialized_at)

    def list_all(self, repo_full_name: str | None = None) -> list[RepositoryContextProfile]:
        if self._sqlite is not None:
            return [
                RepositoryContextProfile.model_validate(raw)
                for raw in self._sqlite.list_repo_profiles(repo_full_name=repo_full_name)
            ]

        items = list(self._profiles.values())
        if repo_full_name:
            rk = repo_full_name.lower()
            items = [p for p in items if p.repo_full_name.lower() == rk]
        return sorted(items, key=lambda p: p.initialized_at, reverse=True)

    def delete(self, repo_full_name: str, branch: str | None = None) -> int:
        repo_key = repo_full_name.lower()
        removed = 0
        if branch:
            if (repo_key, branch) in self._profiles:
                del self._profiles[(repo_key, branch)]
                removed = 1
        else:
            keys_to_delete = [k for k in self._profiles if k[0] == repo_key]
            for k in keys_to_delete:
                del self._profiles[k]
            removed = len(keys_to_delete)

        if self._sqlite is not None:
            sqlite_removed = self._sqlite.delete_repo_profile(repo_full_name, branch=branch)
            removed = max(removed, sqlite_removed)
        return removed


async def initialize_repository_profile(
    repo_full_name: str,
    default_branch: str,
    github_client: GitHubClientProtocol,
    webhook_ready: bool = False,
    access_mode: Literal["writable", "read_only_public"] = "writable",
    is_external: bool = False,
) -> RepositoryContextProfile:
    """Inspect repo tree and dependency manifests at `default_branch` via GitHub REST API only (CR_09)."""
    tree_entries = await github_client.get_repo_tree(repo_full_name, default_branch)

    py_paths: list[str] = []
    top_dirs: set[str] = set()
    has_pyproject = False
    has_requirements = False

    for entry in tree_entries:
        if not isinstance(entry, dict):
            continue
        path = str(entry.get("path", "")).strip()
        entry_type = str(entry.get("type", ""))
        if not path:
            continue
        posix = PurePosixPath(path)
        if len(posix.parts) > 1:
            top_dirs.add(posix.parts[0])
        if path == "pyproject.toml":
            has_pyproject = True
        elif path == "requirements.txt":
            has_requirements = True
        if entry_type == "blob" and posix.suffix.lower() == ".py":
            py_paths.append(path)

    py_paths.sort()
    dependencies: set[str] = set()
    python_requires = ""

    raw_pyproject: str | None = None
    raw_requirements: str | None = None
    try:
        if has_pyproject or not tree_entries:
            raw_pyproject = await github_client.get_file_content(
                repo_full_name, "pyproject.toml", default_branch
            )
            if raw_pyproject:
                has_pyproject = True
                deps, req_py = extract_dependencies_from_pyproject(raw_pyproject)
                dependencies.update(deps)
                if req_py:
                    python_requires = req_py

        if has_requirements or not tree_entries:
            raw_requirements = await github_client.get_file_content(
                repo_full_name, "requirements.txt", default_branch
            )
            if raw_requirements:
                has_requirements = True
                dependencies.update(extract_dependencies_from_requirements(raw_requirements))
    finally:
        raw_pyproject = None
        raw_requirements = None

    return RepositoryContextProfile(
        repo_full_name=repo_full_name,
        branch=default_branch,
        default_branch=default_branch,
        python_files=py_paths[:MAX_TRACKED_PYTHON_PATHS],
        total_python_files=len(py_paths),
        top_level_packages=sorted(top_dirs)[:30],
        dependencies=sorted(dependencies),
        python_requires=python_requires,
        has_pyproject=has_pyproject,
        has_requirements=has_requirements,
        access_mode=access_mode,
        is_external=is_external,
        webhook_ready=False if access_mode == "read_only_public" else webhook_ready,
    )
