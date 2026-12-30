"""Bearer-protected internal REST API (/api/v1/benchmarks) for automated thesis evaluation."""

from __future__ import annotations

import asyncio
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from src.config.settings import MACQASSettings, get_settings
from src.dashboard.auth import verify_internal_bearer_token
from src.dashboard.router import _resolve_github_client
from src.evaluation.benchmark_service import BenchmarkService
from src.evaluation.dataset_loader import (
    list_builtin_datasets,
    load_builtin_dataset,
    parse_uploaded_dataset,
)
from src.evaluation.metrics import export_benchmark_csv, export_benchmark_markdown
from src.evaluation.models import (
    BenchmarkDatasetSummary,
    BenchmarkProgressSnapshot,
    BenchmarkRunRecord,
    BenchmarkSystem,
)

benchmark_router = APIRouter(
    prefix="/api/v1/benchmarks",
    tags=["benchmarks-v1"],
    dependencies=[Depends(verify_internal_bearer_token)],
)


class PublicRepoBenchmarkRequest(BaseModel):
    """Launch a strictly read-only benchmark on real public GitHub PRs (CR_09)."""

    model_config = ConfigDict(extra="forbid")

    repo_full_name: str = Field(..., pattern=r"^[^/]+/[^/]+$")
    branch: str = Field(default="main", min_length=1)
    pr_numbers: list[int] = Field(..., min_length=1, max_length=50)
    systems: list[BenchmarkSystem] = Field(
        default_factory=lambda: ["sast", "single_llm", "macqas"],
        min_length=1,
    )
    github_access_token: SecretStr | None = Field(
        default=None,
        description="Optional ephemeral user OAuth token for authenticated GitHub rate limits; never stored.",
    )


class DatasetBenchmarkRequest(BaseModel):
    """Launch an automated ground-truth benchmark on a curated or uploaded Python dataset."""

    model_config = ConfigDict(extra="forbid")

    dataset_id: str | None = Field(default=None)
    dataset_name: str | None = Field(default=None)
    uploaded_json: str | None = Field(
        default=None,
        description="Raw JSON or JSONL dataset text processed strictly in memory (never persisted).",
    )
    max_samples: int = Field(default=20, ge=1, le=200)
    systems: list[BenchmarkSystem] = Field(
        default_factory=lambda: ["sast", "single_llm", "macqas"],
        min_length=1,
    )


class FindingAuditRequest(BaseModel):
    """Human auditor ground-truth verdict for a benchmark finding."""

    model_config = ConfigDict(extra="forbid")

    label: Literal["supported", "hallucinated"]


def _get_benchmark_service(request: Request) -> BenchmarkService:
    svc: BenchmarkService | None = getattr(request.app.state, "benchmark_service", None)
    if svc is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Benchmark service is not initialized.",
        )
    return svc


@benchmark_router.get("/datasets", response_model=list[BenchmarkDatasetSummary])
async def api_v1_list_benchmark_datasets() -> list[BenchmarkDatasetSummary]:
    """List curated built-in Python evaluation datasets available for Dataset Benchmark Mode."""
    return list_builtin_datasets()


@benchmark_router.post("/run", status_code=status.HTTP_202_ACCEPTED)
async def api_v1_run_public_repo_benchmark(
    body: PublicRepoBenchmarkRequest,
    request: Request,
    settings: MACQASSettings = Depends(get_settings),
) -> dict[str, Any]:
    """Launch an async read-only benchmark across selected PRs of a public GitHub repository."""
    svc = _get_benchmark_service(request)
    dedup_systems = list(dict.fromkeys(body.systems))
    dedup_prs = list(dict.fromkeys(int(n) for n in body.pr_numbers if int(n) > 0))
    if not dedup_prs:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="At least one valid PR number is required.",
        )

    run = svc.create_public_repo_run(
        repo_full_name=body.repo_full_name,
        branch=body.branch,
        pr_numbers=dedup_prs,
        systems=dedup_systems,
    )

    github_client, should_close = _resolve_github_client(
        request=request,
        settings=settings,
        ephemeral_token=body.github_access_token,
    )

    async def _run_bg() -> None:
        try:
            await svc.execute_public_repo_run(run.run_id, github_client=github_client)
        finally:
            if should_close:
                await github_client.close()

    bg_tasks: set[asyncio.Task[Any]] = getattr(request.app.state, "background_review_tasks", None)
    if bg_tasks is None:
        bg_tasks = set()
        request.app.state.background_review_tasks = bg_tasks

    task = asyncio.create_task(_run_bg())
    bg_tasks.add(task)
    task.add_done_callback(bg_tasks.discard)

    return {
        "run_id": run.run_id,
        "status": "queued",
        "mode": "public_repo",
        "repo_full_name": run.repo_full_name,
        "total_prs": len(dedup_prs),
    }


@benchmark_router.post("/run-dataset", status_code=status.HTTP_202_ACCEPTED)
async def api_v1_run_dataset_benchmark(
    body: DatasetBenchmarkRequest,
    request: Request,
) -> dict[str, Any]:
    """Launch an async ground-truth benchmark on a built-in or uploaded Python dataset (CR_09)."""
    svc = _get_benchmark_service(request)
    dedup_systems = list(dict.fromkeys(body.systems))

    try:
        if body.uploaded_json and body.uploaded_json.strip():
            samples = parse_uploaded_dataset(body.uploaded_json)
            dataset_label = (body.dataset_name or "uploaded-dataset").strip()
        else:
            dataset_id = (body.dataset_id or "synthetic_python_prs").strip()
            samples = load_builtin_dataset(dataset_id)
            dataset_label = (body.dataset_name or dataset_id).strip()
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc

    selected_samples = samples[: body.max_samples]
    run = svc.create_dataset_run(
        dataset_name=dataset_label,
        samples=selected_samples,
        systems=dedup_systems,
    )

    async def _run_bg() -> None:
        try:
            await svc.execute_dataset_run(run.run_id, samples=selected_samples)
        finally:
            # CR_09: Explicitly drop ephemeral uploaded dataset samples from memory.
            selected_samples.clear()

    bg_tasks: set[asyncio.Task[Any]] = getattr(request.app.state, "background_review_tasks", None)
    if bg_tasks is None:
        bg_tasks = set()
        request.app.state.background_review_tasks = bg_tasks

    task = asyncio.create_task(_run_bg())
    bg_tasks.add(task)
    task.add_done_callback(bg_tasks.discard)

    return {
        "run_id": run.run_id,
        "status": "queued",
        "mode": "dataset",
        "dataset_name": dataset_label,
        "total_samples": len(selected_samples),
    }


@benchmark_router.get("")
async def api_v1_list_benchmarks(
    request: Request,
    limit: int = Query(default=30, ge=1, le=200),
) -> list[dict[str, Any]]:
    """List past and active benchmark runs."""
    svc = _get_benchmark_service(request)
    runs = svc.store.list_runs(limit=limit)
    summaries: list[dict[str, Any]] = []
    for r in runs:
        macqas_metrics = r.aggregate_metrics.get("macqas")
        summaries.append(
            {
                "run_id": r.run_id,
                "mode": r.mode,
                "repo_full_name": r.repo_full_name,
                "branch": r.branch,
                "dataset_name": r.dataset_name,
                "systems": r.systems,
                "item_count": len(r.sample_ids) if r.mode == "dataset" else len(r.pr_numbers),
                "status": r.status,
                "created_at": r.created_at.isoformat(),
                "total_runtime_seconds": r.total_runtime_seconds,
                "macqas_median_latency": macqas_metrics.median_latency_seconds if macqas_metrics else None,
                "macqas_f1": macqas_metrics.f1_score if macqas_metrics else None,
                "macqas_kappa": macqas_metrics.cohens_kappa if macqas_metrics else None,
            }
        )
    return summaries


@benchmark_router.get("/{run_id}", response_model=BenchmarkRunRecord)
async def api_v1_get_benchmark(
    run_id: str,
    request: Request,
) -> BenchmarkRunRecord:
    """Return full aggregate metrics, per-PR breakdown, and scrubbed findings for a benchmark run."""
    run = _get_benchmark_service(request).store.get_run(run_id)
    if run is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Benchmark run '{run_id}' not found.",
        )
    return run


@benchmark_router.get("/{run_id}/progress", response_model=BenchmarkProgressSnapshot)
async def api_v1_get_benchmark_progress(
    run_id: str,
    request: Request,
) -> BenchmarkProgressSnapshot:
    """Return live progress for an active or completed benchmark run."""
    progress = _get_benchmark_service(request).store.get_progress(run_id)
    if progress is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Benchmark run '{run_id}' not found.",
        )
    return progress


@benchmark_router.post("/{run_id}/pause")
async def api_v1_pause_benchmark(
    run_id: str,
    request: Request,
) -> dict[str, str]:
    """Pause an active benchmark run at the next cooperative checkpoint."""
    try:
        return _get_benchmark_service(request).pause_run(run_id)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@benchmark_router.post("/{run_id}/resume")
async def api_v1_resume_benchmark(
    run_id: str,
    request: Request,
) -> dict[str, str]:
    """Resume a paused benchmark run."""
    try:
        return _get_benchmark_service(request).resume_run(run_id)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@benchmark_router.post("/{run_id}/stop")
async def api_v1_stop_benchmark(
    run_id: str,
    request: Request,
) -> dict[str, str]:
    """Stop an active or paused benchmark run cleanly, preserving partial results (CR_09)."""
    try:
        return _get_benchmark_service(request).stop_run(run_id)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@benchmark_router.post("/{run_id}/findings/{finding_id}/audit")
async def api_v1_audit_benchmark_finding(
    run_id: str,
    finding_id: str,
    body: FindingAuditRequest,
    request: Request,
) -> dict[str, Any]:
    """Record a human auditor label (`supported` | `hallucinated`) and recompute thesis metrics."""
    updated = _get_benchmark_service(request).record_human_audit(
        run_id=run_id,
        finding_id=finding_id,
        label=body.label,
    )
    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Finding '{finding_id}' not found in benchmark run '{run_id}'.",
        )
    finding = next(f for f in updated.findings if f.finding_id == finding_id)
    return {
        "status": "audited",
        "finding": finding.model_dump(mode="json"),
        "aggregate_metrics": {
            k: v.model_dump(mode="json") for k, v in updated.aggregate_metrics.items()
        },
    }


@benchmark_router.get("/{run_id}/export")
async def api_v1_export_benchmark(
    run_id: str,
    request: Request,
    format: Literal["csv", "markdown"] = Query(default="csv"),
) -> PlainTextResponse:
    """Export aggregate benchmark results as CSV or Thesis Chapter 4 Markdown table."""
    run = _get_benchmark_service(request).store.get_run(run_id)
    if run is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Benchmark run '{run_id}' not found.",
        )
    if format == "markdown":
        content = export_benchmark_markdown(run)
        return PlainTextResponse(
            content=content,
            media_type="text/markdown; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="macqas-benchmark-{run.run_id}.md"'
            },
        )
    content = export_benchmark_csv(run)
    return PlainTextResponse(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="macqas-benchmark-{run.run_id}.csv"'
        },
    )
