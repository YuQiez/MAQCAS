"""Thesis evaluation metrics (IoU, Precision, Recall, F1, Hallucination, Kappa, ECE, Brier) and exporters."""

from __future__ import annotations

import csv
import io
import statistics
from typing import Iterable

from src.evaluation.models import (
    BenchmarkFinding,
    BenchmarkGroundTruthItem,
    BenchmarkRunRecord,
    BenchmarkSystem,
    SystemAggregateMetrics,
)

IOU_MATCH_THRESHOLD = 0.5


def compute_line_iou(start_a: int, end_a: int, start_b: int, end_b: int) -> float:
    """Compute inclusive 1-based line-range Intersection over Union (IoU)."""
    a1, a2 = min(start_a, end_a), max(start_a, end_a)
    b1, b2 = min(start_b, end_b), max(start_b, end_b)
    inter_start = max(a1, b1)
    inter_end = min(a2, b2)
    intersection = max(0, inter_end - inter_start + 1)
    union = max(a2, b2) - min(a1, b1) + 1
    return round(intersection / union, 4) if union > 0 else 0.0


def _binary_cohens_kappa(pairs: list[tuple[int, int]]) -> float | None:
    """Compute binary Cohen's kappa from `(rater_a, rater_b)` 0/1 label pairs."""
    if not pairs:
        return None
    n = len(pairs)
    n11 = sum(1 for a, b in pairs if a == 1 and b == 1)
    n10 = sum(1 for a, b in pairs if a == 1 and b == 0)
    n01 = sum(1 for a, b in pairs if a == 0 and b == 1)
    n00 = sum(1 for a, b in pairs if a == 0 and b == 0)

    po = (n11 + n00) / n
    p_a_yes = (n11 + n10) / n
    p_b_yes = (n11 + n01) / n
    p_a_no = (n01 + n00) / n
    p_b_no = (n10 + n00) / n
    pe = (p_a_yes * p_b_yes) + (p_a_no * p_b_no)
    if pe >= 1.0:
        return 1.0 if po >= 1.0 else 0.0
    kappa = (po - pe) / (1.0 - pe)
    return round(max(-1.0, min(1.0, kappa)), 4)


def _compute_ece_and_brier(samples: list[tuple[float, int]], num_bins: int = 10) -> tuple[float | None, float | None]:
    """Compute Expected Calibration Error (ECE) and Brier Score from `(confidence, y_true)` pairs."""
    if not samples:
        return None, None
    n = len(samples)
    brier = sum((conf - y) ** 2 for conf, y in samples) / n

    ece = 0.0
    for idx in range(num_bins):
        low = idx / num_bins
        high = (idx + 1) / num_bins
        if idx == num_bins - 1:
            bucket = [(c, y) for c, y in samples if low <= c <= high]
        else:
            bucket = [(c, y) for c, y in samples if low <= c < high]
        if not bucket:
            continue
        avg_conf = sum(c for c, _ in bucket) / len(bucket)
        avg_acc = sum(y for _, y in bucket) / len(bucket)
        ece += (len(bucket) / n) * abs(avg_acc - avg_conf)
    return round(ece, 4), round(brier, 4)


def evaluate_ground_truth_matches(
    findings: list[BenchmarkFinding],
    ground_truth_index: dict[str, list[BenchmarkGroundTruthItem]],
) -> None:
    """Match each finding against ground truth via Line-Level IoU >= 0.5 (mutates `matched_gt` & `iou_score`)."""
    # Group by (system, item_key) so each ground truth defect is matched at most once per system.
    by_sys_item: dict[tuple[str, str], list[BenchmarkFinding]] = {}
    for f in findings:
        by_sys_item.setdefault((f.system, f.item_key), []).append(f)

    for (_sys, item_key), sys_findings in by_sys_item.items():
        gt_items = ground_truth_index.get(item_key, [])
        used_gt: set[int] = set()
        # Process highest-confidence findings first for deterministic 1-to-1 matching.
        ordered = sorted(sys_findings, key=lambda x: (-x.confidence, x.start_line, x.finding_id))
        for finding in ordered:
            best_idx = -1
            best_iou = 0.0
            for idx, gt in enumerate(gt_items):
                if idx in used_gt:
                    continue
                iou = compute_line_iou(finding.start_line, finding.end_line, gt.start_line, gt.end_line)
                # Category compatibility: allow match if either is general or categories align.
                cat_ok = (
                    finding.category in ("general", "")
                    or gt.category in ("general", "")
                    or finding.category == gt.category
                )
                if cat_ok and iou > best_iou:
                    best_iou = iou
                    best_idx = idx
            finding.iou_score = round(best_iou, 4)
            if best_idx != -1 and best_iou >= IOU_MATCH_THRESHOLD:
                finding.matched_gt = True
                used_gt.add(best_idx)
            else:
                finding.matched_gt = False


def recompute_benchmark_metrics(run: BenchmarkRunRecord) -> BenchmarkRunRecord:
    """Recalculate all Objective 1, 2, 3 aggregate metrics for `run` (Dataset & Public Repo modes)."""
    has_ground_truth = run.mode == "dataset" and bool(run.ground_truth_index)
    if has_ground_truth:
        evaluate_ground_truth_matches(run.findings, run.ground_truth_index)

    aggregates: dict[str, SystemAggregateMetrics] = {}

    for sys_name in run.systems:
        sys_findings = [f for f in run.findings if f.system == sys_name]
        latencies: list[float] = []
        tokens_list: list[int] = []
        meta_arbs = 0
        for item in run.per_pr:
            sm = item.systems.get(sys_name)
            if sm is not None:
                latencies.append(sm.latency_seconds)
                tokens_list.append(sm.tokens_used)
                meta_arbs += sm.meta_arbitrations

        latencies_sorted = sorted(latencies)
        median_lat = round(float(statistics.median(latencies_sorted)), 3) if latencies_sorted else 0.0
        if latencies_sorted:
            p95_idx = min(len(latencies_sorted) - 1, max(0, int(round(0.95 * (len(latencies_sorted) - 1)))))
            p95_lat = round(float(latencies_sorted[p95_idx]), 3)
        else:
            p95_lat = 0.0

        avg_tok = round(sum(tokens_list) / len(tokens_list), 1) if tokens_list else 0.0
        max_tok = max(tokens_list) if tokens_list else 0
        total_rt = round(sum(latencies), 3)

        total_f = len(sys_findings)
        grounded_f = sum(1 for f in sys_findings if f.grounded_in_diff)
        grounded_rate = round(grounded_f / total_f, 4) if total_f else 1.0

        # Cross-system overlap rate (fraction of findings overlapping >= 0.5 IoU with another system on same file)
        other_findings = [f for f in run.findings if f.system != sys_name]
        if total_f and other_findings:
            overlaps = 0
            for f in sys_findings:
                if any(
                    o.item_key == f.item_key
                    and o.file_path == f.file_path
                    and compute_line_iou(f.start_line, f.end_line, o.start_line, o.end_line) >= IOU_MATCH_THRESHOLD
                    for o in other_findings
                ):
                    overlaps += 1
            peer_overlap = round(overlaps / total_f, 4)
        else:
            peer_overlap = 0.0

        precision: float | None = None
        recall: float | None = None
        f1_score: float | None = None
        mean_iou: float | None = None
        hallucination_rate: float | None = None
        kappa: float | None = None
        ece: float | None = None
        brier: float | None = None
        audited_count = sum(1 for f in sys_findings if f.audit_label is not None)

        if has_ground_truth:
            # Automatic ground-truth scoring (human audit override respected if set).
            total_gt = sum(len(v) for v in run.ground_truth_index.values())
            tp = 0
            fp = 0
            calib_pairs: list[tuple[float, int]] = []
            ious: list[float] = []
            for f in sys_findings:
                is_true = (
                    f.audit_label == "supported"
                    if f.audit_label is not None
                    else bool(f.matched_gt)
                )
                if is_true:
                    tp += 1
                else:
                    fp += 1
                calib_pairs.append((f.confidence, 1 if is_true else 0))
                if f.iou_score is not None:
                    ious.append(f.iou_score)

            precision = round(tp / (tp + fp), 4) if (tp + fp) > 0 else (1.0 if total_gt == 0 else 0.0)
            recall = round(min(1.0, tp / total_gt), 4) if total_gt > 0 else 1.0
            if (precision + recall) > 0:
                f1_score = round((2 * precision * recall) / (precision + recall), 4)
            else:
                f1_score = 0.0
            hallucination_rate = round(fp / (tp + fp), 4) if (tp + fp) > 0 else 0.0
            mean_iou = round(sum(ious) / len(ious), 4) if ious else 0.0
            ece, brier = _compute_ece_and_brier(calib_pairs)

            # Per-sample binary defect detection agreement with ground truth for Cohen's kappa
            sample_pairs: list[tuple[int, int]] = []
            for item_key, gt_list in run.ground_truth_index.items():
                gt_has_bug = 1 if len(gt_list) > 0 else 0
                sys_item_findings = [f for f in sys_findings if f.item_key == item_key]
                sys_pred = 1 if len(sys_item_findings) > 0 else 0
                sample_pairs.append((sys_pred, gt_has_bug))
            kappa = _binary_cohens_kappa(sample_pairs)
        else:
            # Public Repo Mode: score from human auditor labels (`supported` | `hallucinated`).
            audited = [f for f in sys_findings if f.audit_label is not None]
            if audited:
                supported = sum(1 for f in audited if f.audit_label == "supported")
                hallucinated = sum(1 for f in audited if f.audit_label == "hallucinated")
                precision = round(supported / len(audited), 4)
                hallucination_rate = round(hallucinated / len(audited), 4)
                calib_pairs = [
                    (f.confidence, 1 if f.audit_label == "supported" else 0) for f in audited
                ]
                ece, brier = _compute_ece_and_brier(calib_pairs)
                # Cohen's kappa between system's high-confidence assertion (>=0.70) and human auditor verdict
                rater_pairs = [
                    (1 if f.confidence >= 0.70 else 0, 1 if f.audit_label == "supported" else 0)
                    for f in audited
                ]
                kappa = _binary_cohens_kappa(rater_pairs)

        aggregates[sys_name] = SystemAggregateMetrics(
            system=sys_name,
            median_latency_seconds=median_lat,
            p95_latency_seconds=p95_lat,
            median_within_sla=median_lat <= 120.0,
            p95_within_sla=p95_lat <= 300.0,
            avg_tokens=avg_tok,
            max_tokens=max_tok,
            within_token_budget=max_tok <= 100_000,
            total_runtime_seconds=total_rt,
            total_findings=total_f,
            grounded_line_rate=grounded_rate,
            meta_arbitrations=meta_arbs,
            precision=precision,
            recall=recall,
            f1_score=f1_score,
            mean_iou=mean_iou,
            hallucination_rate=hallucination_rate,
            cohens_kappa=kappa,
            ece=ece,
            brier_score=brier,
            audited_findings_count=audited_count,
            peer_overlap_rate=peer_overlap,
        )

    # Compute Hallucination Reduction % relative to `single_llm` baseline.
    baseline = aggregates.get("single_llm")
    if baseline is not None and baseline.hallucination_rate is not None:
        base_hr = baseline.hallucination_rate
        for sys_name, metrics in aggregates.items():
            if metrics.hallucination_rate is None:
                continue
            if sys_name == "single_llm":
                metrics.hallucination_reduction_pct = 0.0
            elif base_hr > 0.0:
                reduction = ((base_hr - metrics.hallucination_rate) / base_hr) * 100.0
                metrics.hallucination_reduction_pct = round(reduction, 2)
            else:
                metrics.hallucination_reduction_pct = 0.0

    run.aggregate_metrics = aggregates
    return run


def _fmt_pct(val: float | None) -> str:
    return f"{val * 100:.1f}%" if val is not None else "N/A"


def _fmt_num(val: float | None, decimals: int = 3) -> str:
    return f"{val:.{decimals}f}" if val is not None else "N/A"


def export_benchmark_csv(run: BenchmarkRunRecord) -> str:
    """Export aggregate comparison metrics as CSV for Thesis Chapter 4 analysis."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "run_id",
            "mode",
            "target",
            "system",
            "median_latency_s",
            "p95_latency_s",
            "avg_tokens",
            "max_tokens",
            "total_findings",
            "grounded_line_rate",
            "precision",
            "recall",
            "f1_score",
            "mean_iou",
            "hallucination_rate",
            "hallucination_reduction_pct",
            "cohens_kappa",
            "ece",
            "brier_score",
            "meta_arbitrations",
        ]
    )
    target = run.dataset_name if run.mode == "dataset" else f"{run.repo_full_name}@{run.branch}"
    for sys_name in run.systems:
        m = run.aggregate_metrics.get(sys_name)
        if m is None:
            continue
        writer.writerow(
            [
                run.run_id,
                run.mode,
                target,
                sys_name,
                m.median_latency_seconds,
                m.p95_latency_seconds,
                m.avg_tokens,
                m.max_tokens,
                m.total_findings,
                m.grounded_line_rate,
                "" if m.precision is None else m.precision,
                "" if m.recall is None else m.recall,
                "" if m.f1_score is None else m.f1_score,
                "" if m.mean_iou is None else m.mean_iou,
                "" if m.hallucination_rate is None else m.hallucination_rate,
                "" if m.hallucination_reduction_pct is None else m.hallucination_reduction_pct,
                "" if m.cohens_kappa is None else m.cohens_kappa,
                "" if m.ece is None else m.ece,
                "" if m.brier_score is None else m.brier_score,
                m.meta_arbitrations,
            ]
        )
    return buf.getvalue()


def export_benchmark_markdown(run: BenchmarkRunRecord) -> str:
    """Export a clean Thesis Chapter 4 Markdown summary table."""
    target = run.dataset_name if run.mode == "dataset" else f"{run.repo_full_name} (`{run.branch}`)"
    item_count = len(run.sample_ids) if run.mode == "dataset" else len(run.pr_numbers)
    lines = [
        f"### MACQAS Benchmark Summary — {target}",
        f"- **Run ID:** `{run.run_id}` | **Mode:** `{run.mode}` | **Items Evaluated:** `{item_count}` | **Status:** `{run.status}`",
        "",
        "| System | Median Latency | P95 Latency | Avg Tokens | Findings | Grounded | Precision | Recall | F1 | Mean IoU | Hallucination Rate | Reduction vs Single-LLM | Cohen's κ | ECE | Brier |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    labels: dict[str, str] = {
        "sast": "SAST (Bandit)",
        "single_llm": "Single-LLM Baseline",
        "macqas": "MACQAS Multi-Agent",
    }
    for sys_name in run.systems:
        m = run.aggregate_metrics.get(sys_name)
        if m is None:
            continue
        red = (
            f"{m.hallucination_reduction_pct:+.1f}%"
            if m.hallucination_reduction_pct is not None
            else "N/A"
        )
        lines.append(
            f"| {labels.get(sys_name, sys_name)} "
            f"| {m.median_latency_seconds:.2f}s "
            f"| {m.p95_latency_seconds:.2f}s "
            f"| {m.avg_tokens:,.0f} "
            f"| {m.total_findings} "
            f"| {_fmt_pct(m.grounded_line_rate)} "
            f"| {_fmt_pct(m.precision)} "
            f"| {_fmt_pct(m.recall)} "
            f"| {_fmt_pct(m.f1_score)} "
            f"| {_fmt_num(m.mean_iou, 2)} "
            f"| {_fmt_pct(m.hallucination_rate)} "
            f"| {red} "
            f"| {_fmt_num(m.cohens_kappa, 3)} "
            f"| {_fmt_num(m.ece, 3)} "
            f"| {_fmt_num(m.brier_score, 3)} |"
        )
    return "\n".join(lines) + "\n"
