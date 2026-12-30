"""Benchmark orchestration service supporting Public Repo Mode and Labeled Dataset Mode (CR_09)."""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal
from uuid import uuid4

from src.agents.llm_client import DeterministicLLMClient
from src.config.settings import MACQASSettings
from src.consensus.engine import RoutingAction
from src.evaluation.metrics import recompute_benchmark_metrics
from src.evaluation.models import (
    BenchmarkDatasetSample,
    BenchmarkFinding,
    BenchmarkItemBreakdown,
    BenchmarkProgressSnapshot,
    BenchmarkRunRecord,
    BenchmarkStatus,
    BenchmarkSystem,
    SystemItemMetrics,
)

TERMINAL_BENCHMARK_STATUSES: frozenset[str] = frozenset({"completed", "stopped", "failed"})


@dataclass
class _RunControl:
    """Cooperative in-memory pause/stop signaling handles for an active benchmark run."""

    pause_event: asyncio.Event = field(default_factory=asyncio.Event)
    stop_event: asyncio.Event = field(default_factory=asyncio.Event)

    def __post_init__(self) -> None:
        # Set = running; cleared = paused.
        self.pause_event.set()
from src.evaluation.sast_runner import SastBanditRunner
from src.evaluation.single_llm_runner import SingleLLMBaselineRunner
from src.ingestion.models import ReviewJob
from src.orchestrator.runner import ConsensusReviewResult, ReviewOrchestrator
from src.parser.diff_parser import detect_language, normalize_and_budget_pr_files
from src.parser.github_client import GitHubClientProtocol
from src.storage.sqlite_store import SQLiteStateStore

logger = logging.getLogger(__name__)


class _DatasetInMemoryGitHubClient:
    """Ephemeral in-memory GitHubClientProtocol adapter for Dataset Benchmark Mode (CR_09)."""

    def __init__(self, sample: BenchmarkDatasetSample) -> None:
        self._sample = sample

    async def get_pr_files(self, repo_full_name: str, pr_number: int) -> list[dict[str, Any]]:
        return [
            {
                "filename": self._sample.file_path,
                "status": "modified",
                "additions": len(self._sample.diff.splitlines()),
                "deletions": 0,
                "changes": len(self._sample.diff.splitlines()),
                "patch": self._sample.diff,
            }
        ]

    async def get_file_content(
        self,
        repo_full_name: str,
        file_path: str,
        ref: str,
    ) -> str | None:
        if file_path == self._sample.file_path and self._sample.file_content:
            return self._sample.file_content
        return None

    async def get_repo_tree(self, repo_full_name: str, ref: str) -> list[dict[str, Any]]:
        return [{"path": self._sample.file_path, "type": "blob"}]

    async def get_pr_details(self, repo_full_name: str, pr_number: int) -> dict[str, Any]:
        return {
            "number": pr_number,
            "title": self._sample.title,
            "state": "open",
            "head": {"sha": "dataset0000000", "ref": "dataset"},
            "base": {"sha": "dataset0000000", "ref": "main"},
        }

    async def post_pr_comment(self, repo_full_name: str, pr_number: int, body: str) -> dict[str, Any]:
        raise RuntimeError("Dataset Benchmark Mode must never post comments to GitHub (CR_09).")

    async def post_pr_review(
        self,
        repo_full_name: str,
        pr_number: int,
        commit_id: str,
        body: str,
        comments: list[dict[str, Any]],
        event: str = "COMMENT",
    ) -> dict[str, Any]:
        raise RuntimeError("Dataset Benchmark Mode must never post reviews to GitHub (CR_09).")

    async def close(self) -> None:
        return None


class BenchmarkStore:
    """SQLite-backed (or in-memory) store for CR_09-scrubbed benchmark reports and live progress."""

    def __init__(self, sqlite_store: SQLiteStateStore | None = None) -> None:
        self._sqlite = sqlite_store
        self._lock = threading.RLock()
        self._runs: dict[str, BenchmarkRunRecord] = {}
        self._progress: dict[str, BenchmarkProgressSnapshot] = {}
        self._started_mono: dict[str, float] = {}

    def save_run(self, run: BenchmarkRunRecord) -> BenchmarkRunRecord:
        with self._lock:
            self._runs[run.run_id] = run
            if self._sqlite is not None:
                self._sqlite.upsert_benchmark_run(
                    run_id=run.run_id,
                    mode=run.mode,
                    repo_full_name=run.repo_full_name or run.dataset_name,
                    created_at=run.created_at.isoformat(),
                    payload=run.model_dump(mode="json"),
                )
            return run

    def get_run(self, run_id: str) -> BenchmarkRunRecord | None:
        with self._lock:
            if self._sqlite is not None:
                raw = self._sqlite.get_benchmark_run(run_id)
                if raw is not None:
                    return BenchmarkRunRecord.model_validate(raw)
            return self._runs.get(run_id)

    def list_runs(self, limit: int = 50) -> list[BenchmarkRunRecord]:
        with self._lock:
            if self._sqlite is not None:
                return [
                    BenchmarkRunRecord.model_validate(raw)
                    for raw in self._sqlite.list_benchmark_runs(limit=limit)
                ]
            return sorted(self._runs.values(), key=lambda r: r.created_at, reverse=True)[:limit]

    def init_progress(self, run_id: str, mode: Literal["public_repo", "dataset"], total_items: int) -> BenchmarkProgressSnapshot:
        with self._lock:
            self._started_mono[run_id] = time.monotonic()
            snap = BenchmarkProgressSnapshot(
                run_id=run_id,
                mode=mode,
                status="queued",
                completed_prs=0,
                total_prs=total_items,
                percentage=5,
                elapsed_seconds=0.0,
            )
            self._progress[run_id] = snap
            return snap

    def update_progress(
        self,
        run_id: str,
        *,
        status: BenchmarkStatus | None = None,
        completed_prs: int | None = None,
        current_pr: str | None = None,
        current_system: str | None = None,
        error: str | None = None,
    ) -> BenchmarkProgressSnapshot | None:
        with self._lock:
            snap = self._progress.get(run_id)
            if snap is None:
                return None
            if status is not None:
                snap.status = status
            if completed_prs is not None:
                snap.completed_prs = completed_prs
            if current_pr is not None:
                snap.current_pr = current_pr
            if current_system is not None:
                snap.current_system = current_system
            if error is not None:
                snap.error = error
            started = self._started_mono.get(run_id, time.monotonic())
            snap.elapsed_seconds = round(max(0.0, time.monotonic() - started), 2)
            if snap.status in ("completed", "stopped", "failed"):
                snap.percentage = (
                    100
                    if snap.status in ("completed", "failed")
                    else (
                        min(100, int(round((snap.completed_prs / snap.total_prs) * 100)))
                        if snap.total_prs > 0
                        else 100
                    )
                )
            elif snap.total_prs > 0:
                snap.percentage = min(95, max(5, int(round((snap.completed_prs / snap.total_prs) * 95))))
            return snap.model_copy(deep=True)

    def get_progress(self, run_id: str) -> BenchmarkProgressSnapshot | None:
        with self._lock:
            snap = self._progress.get(run_id)
            if snap is not None:
                if snap.status not in TERMINAL_BENCHMARK_STATUSES:
                    started = self._started_mono.get(run_id, time.monotonic())
                    snap.elapsed_seconds = round(max(0.0, time.monotonic() - started), 2)
                return snap.model_copy(deep=True)
        # Fallback to persisted run status after a server restart
        run = self.get_run(run_id)
        if run is None:
            return None
        total = len(run.sample_ids) if run.mode == "dataset" else len(run.pr_numbers)
        completed = total if run.status == "completed" else len(run.per_pr)
        pct = 100 if run.status in ("completed", "failed") else (
            min(100, int(round((completed / total) * 100))) if total > 0 else 0
        )
        return BenchmarkProgressSnapshot(
            run_id=run.run_id,
            mode=run.mode,
            status=run.status,
            completed_prs=completed,
            total_prs=total,
            percentage=pct,
            elapsed_seconds=run.total_runtime_seconds,
            error=run.error,
        )


class BenchmarkService:
    """Executes Public Repo and Labeled Dataset benchmarks in strictly read-only mode (CR_09)."""

    def __init__(
        self,
        settings: MACQASSettings,
        orchestrator: ReviewOrchestrator,
        llm_client: DeterministicLLMClient,
        store: BenchmarkStore,
        sast_runner: SastBanditRunner | None = None,
    ) -> None:
        self._settings = settings
        self._orchestrator = orchestrator
        self._llm_client = llm_client
        self._store = store
        self._sast_runner = sast_runner or SastBanditRunner()
        self._single_llm_runner = SingleLLMBaselineRunner(
            llm_client=llm_client,
            settings=settings,
        )
        self._controls: dict[str, _RunControl] = {}

    @property
    def store(self) -> BenchmarkStore:
        return self._store

    def _get_or_create_control(self, run_id: str) -> _RunControl:
        ctrl = self._controls.get(run_id)
        if ctrl is None:
            ctrl = _RunControl()
            self._controls[run_id] = ctrl
        return ctrl

    def pause_run(self, run_id: str) -> dict[str, str]:
        """Request cooperative pause of an active benchmark run."""
        run = self._store.get_run(run_id)
        if run is None:
            raise LookupError(f"Benchmark run '{run_id}' not found.")
        if run.status in TERMINAL_BENCHMARK_STATUSES:
            raise RuntimeError(f"Benchmark run '{run_id}' is already {run.status} and cannot be paused.")
        ctrl = self._get_or_create_control(run_id)
        ctrl.pause_event.clear()
        run.status = "paused"
        self._store.save_run(run)
        self._store.update_progress(run_id, status="paused")
        return {"run_id": run_id, "status": "paused"}

    def resume_run(self, run_id: str) -> dict[str, str]:
        """Resume a paused benchmark run."""
        run = self._store.get_run(run_id)
        if run is None:
            raise LookupError(f"Benchmark run '{run_id}' not found.")
        if run.status in TERMINAL_BENCHMARK_STATUSES:
            raise RuntimeError(f"Benchmark run '{run_id}' is already {run.status} and cannot be resumed.")
        ctrl = self._get_or_create_control(run_id)
        ctrl.pause_event.set()
        run.status = "running"
        self._store.save_run(run)
        self._store.update_progress(run_id, status="running")
        return {"run_id": run_id, "status": "running"}

    def stop_run(self, run_id: str) -> dict[str, str]:
        """Request immediate cooperative stop (waking a paused loop so it exits cleanly)."""
        run = self._store.get_run(run_id)
        if run is None:
            raise LookupError(f"Benchmark run '{run_id}' not found.")
        if run.status in TERMINAL_BENCHMARK_STATUSES:
            raise RuntimeError(f"Benchmark run '{run_id}' is already {run.status} and cannot be stopped.")
        ctrl = self._get_or_create_control(run_id)
        ctrl.stop_event.set()
        # Wake paused worker immediately so it exits cleanly instead of hanging.
        ctrl.pause_event.set()
        run.status = "stopping"
        self._store.save_run(run)
        self._store.update_progress(run_id, status="stopping")
        return {"run_id": run_id, "status": "stopped"}

    async def _check_pause_or_stop(self, run_id: str, run: BenchmarkRunRecord) -> bool:
        """Cooperative checkpoint before each item & between systems. Returns True if stop requested."""
        ctrl = self._get_or_create_control(run_id)
        if ctrl.stop_event.is_set():
            return True

        if not ctrl.pause_event.is_set():
            run.status = "paused"
            recompute_benchmark_metrics(run)
            self._store.save_run(run)
            self._store.update_progress(run_id, status="paused")

            pause_task = asyncio.create_task(ctrl.pause_event.wait())
            stop_task = asyncio.create_task(ctrl.stop_event.wait())
            try:
                _done, pending = await asyncio.wait(
                    {pause_task, stop_task},
                    return_when=asyncio.FIRST_COMPLETED,
                )
                for task in pending:
                    task.cancel()
            finally:
                await asyncio.gather(pause_task, stop_task, return_exceptions=True)

            if ctrl.stop_event.is_set():
                return True

            run.status = "running"
            self._store.save_run(run)
            self._store.update_progress(run_id, status="running")

        return ctrl.stop_event.is_set()

    def _finalize_stopped_run(
        self,
        run: BenchmarkRunRecord,
        started_all: float,
    ) -> BenchmarkRunRecord:
        """Compute accurate partial aggregate metrics for completed items and mark status=stopped."""
        completed_keys = {item.item_key for item in run.per_pr}
        # Trim findings & ground_truth_index to completed items so Recall/Kappa/Precision match completed work.
        run.findings = [f for f in run.findings if f.item_key in completed_keys]
        if run.mode == "dataset" and run.ground_truth_index:
            run.ground_truth_index = {
                k: v for k, v in run.ground_truth_index.items() if k in completed_keys
            }
        run.status = "stopped"
        run.completed_at = datetime.now(timezone.utc)
        run.total_runtime_seconds = round(time.monotonic() - started_all, 3)
        recompute_benchmark_metrics(run)
        self._store.save_run(run)
        self._store.update_progress(
            run.run_id,
            status="stopped",
            completed_prs=len(run.per_pr),
            current_system="stopped",
        )
        return run

    def create_public_repo_run(
        self,
        repo_full_name: str,
        branch: str,
        pr_numbers: list[int],
        systems: list[BenchmarkSystem],
    ) -> BenchmarkRunRecord:
        run_id = f"bench-{uuid4().hex[:10]}"
        run = BenchmarkRunRecord(
            run_id=run_id,
            mode="public_repo",
            repo_full_name=repo_full_name,
            branch=branch,
            systems=systems,
            pr_numbers=pr_numbers,
            status="queued",
        )
        self._store.save_run(run)
        self._store.init_progress(run_id, mode="public_repo", total_items=len(pr_numbers))
        self._get_or_create_control(run_id)
        return run

    def create_dataset_run(
        self,
        dataset_name: str,
        samples: list[BenchmarkDatasetSample],
        systems: list[BenchmarkSystem],
    ) -> BenchmarkRunRecord:
        run_id = f"bench-{uuid4().hex[:10]}"
        gt_index = {s.sample_id: list(s.ground_truth) for s in samples}
        run = BenchmarkRunRecord(
            run_id=run_id,
            mode="dataset",
            dataset_name=dataset_name,
            systems=systems,
            sample_ids=[s.sample_id for s in samples],
            ground_truth_index=gt_index,
            status="queued",
        )
        self._store.save_run(run)
        self._store.init_progress(run_id, mode="dataset", total_items=len(samples))
        self._get_or_create_control(run_id)
        return run

    async def execute_public_repo_run(
        self,
        run_id: str,
        github_client: GitHubClientProtocol,
    ) -> BenchmarkRunRecord:
        """Run selected systems across real public GitHub PRs with publish_to_github=False (CR_09)."""
        run = self._store.get_run(run_id)
        if run is None:
            raise ValueError(f"Benchmark run '{run_id}' not found.")

        started_all = time.monotonic()
        self._get_or_create_control(run_id)
        run.status = "running"
        self._store.save_run(run)
        self._store.update_progress(run_id, status="running", completed_prs=0)

        try:
            for idx, pr_number in enumerate(run.pr_numbers):
                if await self._check_pause_or_stop(run_id, run):
                    return self._finalize_stopped_run(run, started_all)

                item_key = f"PR #{pr_number}"
                self._store.update_progress(
                    run_id,
                    completed_prs=idx,
                    current_pr=item_key,
                    current_system="fetching_pr",
                )
                raw_files: list[dict[str, Any]] = []
                file_contents: dict[str, str] = {}
                stopped_mid_item = False
                try:
                    pr_meta = await github_client.get_pr_details(run.repo_full_name, pr_number)
                    head_sha = str((pr_meta.get("head") or {}).get("sha") or "0000000")
                    base_sha = str((pr_meta.get("base") or {}).get("sha") or "0000000")
                    pr_title = str(pr_meta.get("title") or item_key)
                    pr_url = str(
                        pr_meta.get("html_url")
                        or f"https://github.com/{run.repo_full_name}/pull/{pr_number}"
                    )

                    raw_files = await github_client.get_pr_files(run.repo_full_name, pr_number)
                    for entry in raw_files:
                        fname = str(entry.get("filename") or "").strip()
                        if fname and str(entry.get("status", "")) != "removed" and detect_language(fname) == "python":
                            content = await github_client.get_file_content(run.repo_full_name, fname, head_sha)
                            if content is not None:
                                file_contents[fname] = content

                    parsed_context = normalize_and_budget_pr_files(
                        repo_full_name=run.repo_full_name,
                        pr_number=pr_number,
                        head_sha=head_sha,
                        raw_files=raw_files,
                        file_contents=file_contents,
                        token_budget=self._settings.token_budget,
                    )
                    valid_lines = self._extract_valid_lines(parsed_context)

                    breakdown = BenchmarkItemBreakdown(
                        item_key=item_key,
                        pr_number=pr_number,
                        title=pr_title,
                        ground_truth_count=0,
                    )

                    stopped_mid_item = await self._run_systems_for_item(
                        run=run,
                        breakdown=breakdown,
                        item_key=item_key,
                        repo_full_name=run.repo_full_name,
                        pr_number=pr_number,
                        head_sha=head_sha,
                        base_sha=base_sha,
                        pr_title=pr_title,
                        pr_url=pr_url,
                        parsed_context=parsed_context,
                        file_contents=file_contents,
                        valid_lines=valid_lines,
                        github_client=github_client,
                    )
                    if not stopped_mid_item:
                        run.per_pr.append(breakdown)
                        recompute_benchmark_metrics(run)
                        self._store.save_run(run)
                finally:
                    # CR_09: Explicitly drop transient PR diffs & source contents after each PR.
                    raw_files.clear()
                    file_contents.clear()

                if stopped_mid_item:
                    return self._finalize_stopped_run(run, started_all)

                self._store.update_progress(run_id, completed_prs=idx + 1, current_pr=item_key)

            run.status = "completed"
            run.completed_at = datetime.now(timezone.utc)
            run.total_runtime_seconds = round(time.monotonic() - started_all, 3)
            recompute_benchmark_metrics(run)
            self._store.save_run(run)
            self._store.update_progress(
                run_id,
                status="completed",
                completed_prs=len(run.pr_numbers),
                current_system="done",
            )
            return run
        except Exception as exc:
            logger.exception("Public repo benchmark %s failed", run_id)
            run.status = "failed"
            run.error = f"{type(exc).__name__}: {exc}"
            run.total_runtime_seconds = round(time.monotonic() - started_all, 3)
            recompute_benchmark_metrics(run)
            self._store.save_run(run)
            self._store.update_progress(run_id, status="failed", error=run.error)
            return run
        finally:
            self._controls.pop(run_id, None)

    async def execute_dataset_run(
        self,
        run_id: str,
        samples: list[BenchmarkDatasetSample],
    ) -> BenchmarkRunRecord:
        """Run selected systems across in-memory labeled dataset samples (CR_09: never persists raw code)."""
        run = self._store.get_run(run_id)
        if run is None:
            raise ValueError(f"Benchmark run '{run_id}' not found.")

        started_all = time.monotonic()
        self._get_or_create_control(run_id)
        run.status = "running"
        self._store.save_run(run)
        self._store.update_progress(run_id, status="running", completed_prs=0)

        try:
            for idx, sample in enumerate(samples):
                if await self._check_pause_or_stop(run_id, run):
                    return self._finalize_stopped_run(run, started_all)

                item_key = sample.sample_id
                self._store.update_progress(
                    run_id,
                    completed_prs=idx,
                    current_pr=item_key,
                    current_system="preparing_sample",
                )
                file_contents: dict[str, str] = {}
                raw_files: list[dict[str, Any]] = []
                stopped_mid_item = False
                try:
                    raw_files = [
                        {
                            "filename": sample.file_path,
                            "status": "modified",
                            "patch": sample.diff,
                        }
                    ]
                    if sample.file_content:
                        file_contents[sample.file_path] = sample.file_content

                    parsed_context = normalize_and_budget_pr_files(
                        repo_full_name=f"dataset/{run.dataset_name}",
                        pr_number=idx + 1,
                        head_sha="dataset0000000",
                        raw_files=raw_files,
                        file_contents=file_contents,
                        token_budget=self._settings.token_budget,
                    )
                    valid_lines = self._extract_valid_lines(parsed_context)

                    breakdown = BenchmarkItemBreakdown(
                        item_key=item_key,
                        pr_number=idx + 1,
                        title=sample.title,
                        ground_truth_count=len(sample.ground_truth),
                    )
                    ds_client = _DatasetInMemoryGitHubClient(sample)

                    stopped_mid_item = await self._run_systems_for_item(
                        run=run,
                        breakdown=breakdown,
                        item_key=item_key,
                        repo_full_name=f"dataset/{run.dataset_name}",
                        pr_number=idx + 1,
                        head_sha="dataset0000000",
                        base_sha="dataset0000000",
                        pr_title=sample.title,
                        pr_url="",
                        parsed_context=parsed_context,
                        file_contents=file_contents,
                        valid_lines=valid_lines,
                        github_client=ds_client,
                    )
                    if not stopped_mid_item:
                        run.per_pr.append(breakdown)
                        recompute_benchmark_metrics(run)
                        self._store.save_run(run)
                finally:
                    # CR_09: Wipe ephemeral dataset sample source/diff references immediately.
                    raw_files.clear()
                    file_contents.clear()

                if stopped_mid_item:
                    return self._finalize_stopped_run(run, started_all)

                self._store.update_progress(run_id, completed_prs=idx + 1, current_pr=item_key)

            run.status = "completed"
            run.completed_at = datetime.now(timezone.utc)
            run.total_runtime_seconds = round(time.monotonic() - started_all, 3)
            recompute_benchmark_metrics(run)
            self._store.save_run(run)
            self._store.update_progress(
                run_id,
                status="completed",
                completed_prs=len(samples),
                current_system="done",
            )
            return run
        except Exception as exc:
            logger.exception("Dataset benchmark %s failed", run_id)
            run.status = "failed"
            run.error = f"{type(exc).__name__}: {exc}"
            run.total_runtime_seconds = round(time.monotonic() - started_all, 3)
            recompute_benchmark_metrics(run)
            self._store.save_run(run)
            self._store.update_progress(run_id, status="failed", error=run.error)
            return run
        finally:
            # CR_09: Release control handles & clear transient dataset samples on any exit path.
            self._controls.pop(run_id, None)
            samples.clear()

    def record_human_audit(
        self,
        run_id: str,
        finding_id: str,
        label: Literal["supported", "hallucinated"],
    ) -> BenchmarkRunRecord | None:
        """Save an auditor's `supported` | `hallucinated` label and immediately recalculate thesis metrics."""
        run = self._store.get_run(run_id)
        if run is None:
            return None
        found = False
        for f in run.findings:
            if f.finding_id == finding_id:
                f.audit_label = label
                found = True
                break
        if not found:
            return None
        recompute_benchmark_metrics(run)
        return self._store.save_run(run)

    async def _run_systems_for_item(
        self,
        *,
        run: BenchmarkRunRecord,
        breakdown: BenchmarkItemBreakdown,
        item_key: str,
        repo_full_name: str,
        pr_number: int,
        head_sha: str,
        base_sha: str,
        pr_title: str,
        pr_url: str,
        parsed_context: Any,
        file_contents: dict[str, str],
        valid_lines: dict[str, set[int]],
        github_client: GitHubClientProtocol,
    ) -> bool:
        """Run all selected systems for one item, checking pause/stop between systems. Returns True if stopped."""
        for sys_name in run.systems:
            if await self._check_pause_or_stop(run.run_id, run):
                return True
            self._store.update_progress(
                run.run_id,
                current_pr=item_key,
                current_system=sys_name,
            )
            if sys_name == "sast":
                try:
                    findings, lat = await self._sast_runner.run(
                        item_key=item_key,
                        file_contents=file_contents,
                        valid_lines_by_file=valid_lines,
                    )
                    run.findings.extend(findings)
                    breakdown.systems["sast"] = SystemItemMetrics(
                        system="sast",
                        latency_seconds=lat,
                        tokens_used=0,
                        findings_count=len(findings),
                        grounded_count=sum(1 for f in findings if f.grounded_in_diff),
                    )
                except Exception as exc:
                    breakdown.systems["sast"] = SystemItemMetrics(
                        system="sast",
                        error=f"{type(exc).__name__}: {exc}",
                    )
            elif sys_name == "single_llm":
                try:
                    findings, lat, tokens = await self._single_llm_runner.run(
                        item_key=item_key,
                        context=parsed_context,
                        valid_lines_by_file=valid_lines,
                    )
                    run.findings.extend(findings)
                    breakdown.systems["single_llm"] = SystemItemMetrics(
                        system="single_llm",
                        latency_seconds=lat,
                        tokens_used=tokens,
                        findings_count=len(findings),
                        grounded_count=sum(1 for f in findings if f.grounded_in_diff),
                    )
                except Exception as exc:
                    breakdown.systems["single_llm"] = SystemItemMetrics(
                        system="single_llm",
                        error=f"{type(exc).__name__}: {exc}",
                    )
            elif sys_name == "macqas":
                t0 = time.monotonic()
                try:
                    job = ReviewJob(
                        delivery_id=f"bench-{run.run_id}-{item_key}",
                        repo_full_name=repo_full_name,
                        pr_number=pr_number,
                        action="synchronize",
                        head_sha=head_sha,
                        base_sha=base_sha,
                        pr_title=pr_title,
                        pr_url=pr_url,
                    )
                    res = await self._orchestrator.process_job(
                        job,
                        github_client_override=github_client,
                        base_branch=run.branch or None,
                        publish_to_github=False,
                    )
                    lat = round(time.monotonic() - t0, 3)
                    macqas_findings: list[BenchmarkFinding] = []
                    tokens_used = 0
                    meta_arbs = 0

                    if isinstance(res, ConsensusReviewResult):
                        tokens_used = res.total_tokens_estimated
                        meta_arbs = res.consensus_outcome.meta_arbitrations_triggered
                        for dec in res.consensus_outcome.decisions:
                            if (
                                dec.final_verdict != "accept"
                                or dec.consensus_confidence < 0.5
                                or dec.routing not in (RoutingAction.AUTO_POST_INLINE, RoutingAction.HUMAN_REVIEW)
                            ):
                                continue
                            f_lines = valid_lines.get(dec.finding.file_path, set())
                            grounded = (
                                any(ln in f_lines for ln in range(dec.finding.line_start, dec.finding.line_end + 1))
                                if f_lines
                                else True
                            )
                            macqas_findings.append(
                                BenchmarkFinding(
                                    system="macqas",
                                    item_key=item_key,
                                    file_path=dec.finding.file_path,
                                    start_line=dec.finding.line_start,
                                    end_line=dec.finding.line_end,
                                    category=dec.finding.agent_role.value,
                                    severity=dec.finding.severity.value,
                                    confidence=dec.consensus_confidence,
                                    message=dec.finding.claim,
                                    grounded_in_diff=grounded,
                                )
                            )
                    run.findings.extend(macqas_findings)
                    breakdown.systems["macqas"] = SystemItemMetrics(
                        system="macqas",
                        latency_seconds=lat,
                        tokens_used=tokens_used,
                        findings_count=len(macqas_findings),
                        grounded_count=sum(1 for f in macqas_findings if f.grounded_in_diff),
                        meta_arbitrations=meta_arbs,
                    )
                except Exception as exc:
                    breakdown.systems["macqas"] = SystemItemMetrics(
                        system="macqas",
                        latency_seconds=round(time.monotonic() - t0, 3),
                        error=f"{type(exc).__name__}: {exc}",
                    )
        return False

    @staticmethod
    def _extract_valid_lines(parsed_context: Any) -> dict[str, set[int]]:
        valid: dict[str, set[int]] = {}
        for f in getattr(parsed_context, "files", []):
            lines_set: set[int] = set()
            for hunk in getattr(f, "hunks", []):
                lines_set.update(getattr(hunk, "added_line_numbers", []))
                lines_set.update(getattr(hunk, "right_side_line_numbers", []))
            fname = getattr(f, "filename", None) or getattr(f, "file_path", "")
            if fname:
                valid[fname] = lines_set
        return valid
