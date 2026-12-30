"""Pydantic v2 models for MACQAS automated benchmark runs (Public Repo & Labeled Dataset modes)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, Field, field_validator

from src.consensus.audit import sanitize_human_prose

BenchmarkSystem = Literal["sast", "single_llm", "macqas"]
BenchmarkMode = Literal["public_repo", "dataset"]
BenchmarkStatus = Literal[
    "queued",
    "loading_dataset",
    "running",
    "paused",
    "stopping",
    "stopped",
    "completed",
    "failed",
]


class BenchmarkGroundTruthItem(BaseModel):
    """Sanitized ground-truth defect coordinate and label (zero raw source code — CR_09)."""

    category: str = Field(default="security")
    severity: str = Field(default="medium")
    start_line: int = Field(..., ge=1)
    end_line: int = Field(..., ge=1)
    cwe: str | None = None
    description: str = Field(default="")

    @field_validator("category", "severity", mode="before")
    @classmethod
    def _norm_lower(cls, value: object) -> str:
        return str(value or "").strip().lower() or "security"

    @field_validator("description", mode="before")
    @classmethod
    def _clean_desc(cls, value: object) -> str:
        return sanitize_human_prose(value, max_length=240)


class BenchmarkDatasetSample(BaseModel):
    """In-memory labeled Python PR sample for Dataset Benchmark Mode (NEVER persisted in SQLite)."""

    sample_id: str = Field(..., min_length=1)
    title: str = Field(default="")
    file_path: str = Field(..., min_length=1)
    diff: str = Field(default="")
    file_content: str = Field(default="")
    ground_truth: list[BenchmarkGroundTruthItem] = Field(default_factory=list)


class BenchmarkDatasetSummary(BaseModel):
    """Metadata summary for a built-in curated benchmark dataset."""

    dataset_id: str
    name: str
    description: str
    sample_count: int
    categories: dict[str, int] = Field(default_factory=dict)
    clean_samples: int = 0


class BenchmarkFinding(BaseModel):
    """CR_09-scrubbed finding produced by SAST, Single-LLM, or MACQAS during a benchmark."""

    finding_id: str = Field(default_factory=lambda: uuid4().hex[:10])
    system: BenchmarkSystem
    item_key: str
    file_path: str
    start_line: int = Field(..., ge=1)
    end_line: int = Field(..., ge=1)
    category: str = Field(default="general")
    severity: str = Field(default="medium")
    confidence: float = Field(default=0.75, ge=0.0, le=1.0)
    message: str = Field(default="")
    grounded_in_diff: bool = True
    matched_gt: bool | None = None
    iou_score: float | None = None
    audit_label: Literal["supported", "hallucinated"] | None = None

    @field_validator("message", mode="before")
    @classmethod
    def _clean_message(cls, value: object) -> str:
        return sanitize_human_prose(value, default="Static finding reported.", max_length=260)


class SystemItemMetrics(BaseModel):
    """Per-PR / per-sample metrics recorded for one system."""

    system: BenchmarkSystem
    latency_seconds: float = 0.0
    tokens_used: int = 0
    findings_count: int = 0
    grounded_count: int = 0
    meta_arbitrations: int = 0
    error: str | None = None


class BenchmarkItemBreakdown(BaseModel):
    """Per-PR or per-dataset-sample breakdown across all evaluated systems."""

    item_key: str
    pr_number: int | None = None
    title: str = ""
    ground_truth_count: int = 0
    systems: dict[str, SystemItemMetrics] = Field(default_factory=dict)


class SystemAggregateMetrics(BaseModel):
    """Aggregate thesis metrics (Objectives 1, 2, 3) for a single evaluated system."""

    system: BenchmarkSystem
    # Objective 1: Performance & Efficiency
    median_latency_seconds: float = 0.0
    p95_latency_seconds: float = 0.0
    median_within_sla: bool = True
    p95_within_sla: bool = True
    avg_tokens: float = 0.0
    max_tokens: int = 0
    within_token_budget: bool = True
    total_runtime_seconds: float = 0.0
    # Objective 2 & 3: Quality, Calibration & Consensus
    total_findings: int = 0
    grounded_line_rate: float = 0.0
    meta_arbitrations: int = 0
    precision: float | None = None
    recall: float | None = None
    f1_score: float | None = None
    mean_iou: float | None = None
    hallucination_rate: float | None = None
    hallucination_reduction_pct: float | None = None
    cohens_kappa: float | None = None
    ece: float | None = None
    brier_score: float | None = None
    audited_findings_count: int = 0
    peer_overlap_rate: float = 0.0


class BenchmarkProgressSnapshot(BaseModel):
    """Live in-memory progress snapshot polled by Laravel every 1.5s."""

    run_id: str
    mode: BenchmarkMode = "public_repo"
    status: BenchmarkStatus = "queued"
    completed_prs: int = 0
    total_prs: int = 0
    current_pr: str = ""
    current_system: str = ""
    percentage: int = 0
    elapsed_seconds: float = 0.0
    error: str | None = None


class BenchmarkRunRecord(BaseModel):
    """Persisted, CR_09-scrubbed benchmark report stored in SQLite (`data/macqas_state.db`)."""

    run_id: str = Field(default_factory=lambda: uuid4().hex[:12])
    mode: BenchmarkMode = "public_repo"
    repo_full_name: str = ""
    branch: str = ""
    dataset_name: str = ""
    systems: list[BenchmarkSystem] = Field(default_factory=lambda: ["sast", "single_llm", "macqas"])
    pr_numbers: list[int] = Field(default_factory=list)
    sample_ids: list[str] = Field(default_factory=list)
    status: BenchmarkStatus = "queued"
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    completed_at: datetime | None = None
    total_runtime_seconds: float = 0.0
    aggregate_metrics: dict[str, SystemAggregateMetrics] = Field(default_factory=dict)
    per_pr: list[BenchmarkItemBreakdown] = Field(default_factory=list)
    findings: list[BenchmarkFinding] = Field(default_factory=list)
    ground_truth_index: dict[str, list[BenchmarkGroundTruthItem]] = Field(default_factory=dict)
    error: str | None = None
