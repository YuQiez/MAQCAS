"""Automated evaluation & benchmark suite for MACQAS (SAST vs. Single-LLM vs. MACQAS)."""

from src.evaluation.benchmark_service import BenchmarkService, BenchmarkStore
from src.evaluation.dataset_loader import (
    list_builtin_datasets,
    load_builtin_dataset,
    parse_uploaded_dataset,
)
from src.evaluation.metrics import (
    compute_line_iou,
    export_benchmark_csv,
    export_benchmark_markdown,
    recompute_benchmark_metrics,
)
from src.evaluation.models import (
    BenchmarkDatasetSample,
    BenchmarkDatasetSummary,
    BenchmarkFinding,
    BenchmarkGroundTruthItem,
    BenchmarkItemBreakdown,
    BenchmarkProgressSnapshot,
    BenchmarkRunRecord,
    SystemAggregateMetrics,
    SystemItemMetrics,
)
from src.evaluation.sast_runner import SastBanditRunner
from src.evaluation.single_llm_runner import SingleLLMBaselineRunner

__all__ = [
    "BenchmarkDatasetSample",
    "BenchmarkDatasetSummary",
    "BenchmarkFinding",
    "BenchmarkGroundTruthItem",
    "BenchmarkItemBreakdown",
    "BenchmarkProgressSnapshot",
    "BenchmarkRunRecord",
    "BenchmarkService",
    "BenchmarkStore",
    "SastBanditRunner",
    "SingleLLMBaselineRunner",
    "SystemAggregateMetrics",
    "SystemItemMetrics",
    "compute_line_iou",
    "export_benchmark_csv",
    "export_benchmark_markdown",
    "list_builtin_datasets",
    "load_builtin_dataset",
    "parse_uploaded_dataset",
    "recompute_benchmark_metrics",
]
