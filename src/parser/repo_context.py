"""Sanitized, non-source Repository Context Profile built strictly via GitHub REST API (CR_09)."""

from __future__ import annotations

import re
import tomllib
from datetime import datetime, timezone
from pathlib import PurePosixPath
from typing import Literal

from pydantic import BaseModel, Field

from src.parser.github_client import GitHubClientProtocol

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

    # Poetry fallback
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
        # Handle PEP 508 direct URL syntax: `pkg @ https://...` -> keep `pkg` only.
        line = line.split("@", 1)[0].strip()
        match = DEP_NAME_RE.match(line)
        if match:
            packages.add(match.group(1).lower())
    return sorted(packages)


class RepositoryContextProfile(BaseModel):
    """Sanitized repository metadata injected into agent prompts (zero raw source code — CR_09)."""

    repo_full_name: str = Field(..., pattern=r"^[^/]+/[^/]+$")
    default_branch: str = Field(default="main")
    python_files: list[str] = Field(default_factory=list)
    total_python_files: int = Field(default=0, ge=0)
    top_level_packages: list[str] = Field(default_factory=list)
    dependencies: list[str] = Field(default_factory=list)
    python_requires: str = Field(default="")
    has_pyproject: bool = Field(default=False)
    has_requirements: bool = Field(default=False)
    status: Literal["initialized"] = "initialized"
    webhook_ready: bool = Field(default=False)
    initialized_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    def to_prompt_summary(self) -> str:
        """Render a compact, non-PII, source-free context block for MACQAS agents."""
        deps_str = ", ".join(self.dependencies[:30]) if self.dependencies else "none detected"
        pkgs_str = ", ".join(self.top_level_packages[:15]) if self.top_level_packages else "root"
        sample_paths = ", ".join(self.python_files[:25]) if self.python_files else "none"
        return (
            f"Repository: {self.repo_full_name} (default_branch={self.default_branch})\n"
            f"Python Version Spec: {self.python_requires or 'unspecified'} | "
            f"Total Python Files: {self.total_python_files}\n"
            f"Top-Level Packages/Dirs: {pkgs_str}\n"
            f"Detected Dependencies: {deps_str}\n"
            f"Sample Python File Paths: {sample_paths}"
        )


class RepositoryContextStore:
    """In-memory store holding sanitized RepositoryContextProfile records (no raw code/tokens)."""

    def __init__(self) -> None:
        self._profiles: dict[str, RepositoryContextProfile] = {}

    def upsert(self, profile: RepositoryContextProfile) -> RepositoryContextProfile:
        self._profiles[profile.repo_full_name.lower()] = profile
        return profile

    def get(self, repo_full_name: str) -> RepositoryContextProfile | None:
        return self._profiles.get(repo_full_name.lower())

    def list_all(self) -> list[RepositoryContextProfile]:
        return sorted(
            self._profiles.values(),
            key=lambda p: p.initialized_at,
            reverse=True,
        )


async def initialize_repository_profile(
    repo_full_name: str,
    default_branch: str,
    github_client: GitHubClientProtocol,
    webhook_ready: bool = False,
) -> RepositoryContextProfile:
    """Inspect repo tree and dependency manifests via GitHub REST API only (CR_09)."""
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

    # Read manifest files transiently in memory, extract package names only, then discard raw text.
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
        default_branch=default_branch,
        python_files=py_paths[:MAX_TRACKED_PYTHON_PATHS],
        total_python_files=len(py_paths),
        top_level_packages=sorted(top_dirs)[:30],
        dependencies=sorted(dependencies),
        python_requires=python_requires,
        has_pyproject=has_pyproject,
        has_requirements=has_requirements,
        webhook_ready=webhook_ready,
    )
