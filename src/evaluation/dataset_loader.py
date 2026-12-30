"""Built-in and uploadable Python benchmark dataset loader (CR_09: transient in-memory only)."""

from __future__ import annotations

import difflib
import json
from pathlib import Path
from typing import Any

from src.evaluation.models import (
    BenchmarkDatasetSample,
    BenchmarkDatasetSummary,
    BenchmarkGroundTruthItem,
)

DEFAULT_DATASETS_DIR = Path(__file__).resolve().parents[2] / "eval" / "datasets"

DATASET_CATALOG: dict[str, tuple[str, str, str]] = {
    "synthetic_python_prs": (
        "Synthetic Fault-Injected Python PRs (20 Samples)",
        "20 curated Python 3.10+ PR diffs spanning OWASP/CWE security, performance, clean code, and 4 benign clean PRs.",
        "synthetic_python_prs.json",
    ),
}


def _discover_dataset_files(root: Path) -> dict[str, Path]:
    """Discover all curated & local .json/.jsonl datasets inside `eval/datasets/`."""
    discovered: dict[str, Path] = {}
    for dataset_id, (_name, _desc, filename) in DATASET_CATALOG.items():
        path = root / filename
        if path.exists():
            discovered[dataset_id] = path
    if root.exists():
        for path in sorted(root.iterdir()):
            if not path.is_file() or path.suffix.lower() not in (".json", ".jsonl"):
                continue
            ds_id = path.stem
            discovered.setdefault(ds_id, path)
    return discovered


def list_builtin_datasets(datasets_dir: Path | None = None) -> list[BenchmarkDatasetSummary]:
    """List all available curated and local .json/.jsonl datasets with sample counts."""
    root = datasets_dir or DEFAULT_DATASETS_DIR
    summaries: list[BenchmarkDatasetSummary] = []
    for dataset_id, path in _discover_dataset_files(root).items():
        try:
            samples = load_builtin_dataset(dataset_id, datasets_dir=root)
        except Exception:
            continue
        cat_counts: dict[str, int] = {}
        clean_count = 0
        for s in samples:
            if not s.ground_truth:
                clean_count += 1
            else:
                for gt in s.ground_truth:
                    cat_counts[gt.category] = cat_counts.get(gt.category, 0) + 1
        if dataset_id in DATASET_CATALOG:
            name, desc, _ = DATASET_CATALOG[dataset_id]
        else:
            name = f"{dataset_id} ({path.name})"
            desc = f"Local {path.suffix.lstrip('.').upper()} dataset discovered in eval/datasets/{path.name}."
        summaries.append(
            BenchmarkDatasetSummary(
                dataset_id=dataset_id,
                name=name,
                description=desc,
                sample_count=len(samples),
                categories=cat_counts,
                clean_samples=clean_count,
            )
        )
    return summaries


def load_builtin_dataset(
    dataset_id: str,
    datasets_dir: Path | None = None,
) -> list[BenchmarkDatasetSample]:
    """Load and validate a bundled or discovered dataset from `eval/datasets/`."""
    root = datasets_dir or DEFAULT_DATASETS_DIR
    discovered = _discover_dataset_files(root)
    if dataset_id not in discovered:
        raise ValueError(f"Unknown built-in dataset '{dataset_id}'.")
    path = discovered[dataset_id]
    if not path.exists():
        raise FileNotFoundError(f"Dataset file not found: {path}")
    return parse_uploaded_dataset(path.read_text(encoding="utf-8"))


def _synthesize_unified_diff(file_content: str, file_path: str) -> str:
    """Create a synthetic unified diff adding all lines when an uploaded dataset omits `diff`."""
    lines = file_content.splitlines(keepends=True)
    if not lines:
        return ""
    diff_lines = list(
        difflib.unified_diff(
            [],
            lines,
            fromfile="/dev/null",
            tofile=f"b/{file_path}",
            n=0,
        )
    )
    # Strip --- / +++ headers so diff_parser sees clean @@ hunks immediately.
    hunk_lines = [ln for ln in diff_lines if not ln.startswith(("--- ", "+++ "))]
    return "".join(hunk_lines)


def _coerce_ground_truth(raw_gt: Any, default_end_line: int) -> list[BenchmarkGroundTruthItem]:
    if not raw_gt:
        return []
    items = raw_gt if isinstance(raw_gt, list) else [raw_gt]
    validated: list[BenchmarkGroundTruthItem] = []
    for entry in items:
        if not isinstance(entry, dict):
            continue
        start = int(entry.get("start_line") or entry.get("line_start") or entry.get("line") or 1)
        end = int(entry.get("end_line") or entry.get("line_end") or start)
        if end < start:
            end = start
        if start < 1:
            start = 1
            end = max(1, default_end_line)
        validated.append(
            BenchmarkGroundTruthItem(
                category=str(entry.get("category") or entry.get("type") or "security"),
                severity=str(entry.get("severity") or "medium"),
                start_line=start,
                end_line=end,
                cwe=str(entry["cwe"]) if entry.get("cwe") or entry.get("cwe_id") else None,
                description=str(entry.get("description") or entry.get("message") or ""),
            )
        )
    return validated


def parse_uploaded_dataset(raw_text: str) -> list[BenchmarkDatasetSample]:
    """Parse JSON array, `{samples: [...]}` object, or JSONL (including SecurityEval/BigCodeBench shapes)."""
    stripped = raw_text.strip()
    if not stripped:
        raise ValueError("Uploaded dataset is empty.")

    raw_records: list[dict[str, Any]] = []
    try:
        parsed = json.loads(stripped)
        if isinstance(parsed, list):
            raw_records = [r for r in parsed if isinstance(r, dict)]
        elif isinstance(parsed, dict):
            nested = parsed.get("samples") or parsed.get("items") or parsed.get("data")
            if isinstance(nested, list):
                raw_records = [r for r in nested if isinstance(r, dict)]
            else:
                raw_records = [parsed]
        else:
            raise ValueError("Dataset JSON must be an array or object.")
    except json.JSONDecodeError:
        # Try JSONL (one JSON object per line, common for SecurityEval / BigCodeBench exports).
        for idx, line in enumerate(stripped.splitlines(), start=1):
            ln = line.strip()
            if not ln:
                continue
            try:
                obj = json.loads(ln)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid JSONL on line {idx}: {exc}") from exc
            if not isinstance(obj, dict):
                raise ValueError(f"Line {idx} must be a JSON object.")
            raw_records.append(obj)

    if not raw_records:
        raise ValueError("No valid benchmark samples found in uploaded dataset.")

    samples: list[BenchmarkDatasetSample] = []
    for idx, rec in enumerate(raw_records, start=1):
        sample_id = str(rec.get("sample_id") or rec.get("id") or rec.get("task_id") or f"sample-{idx:03d}").strip()
        safe_slug = sample_id.replace("/", "_").replace(" ", "_").lower()
        file_path = str(rec.get("file_path") or rec.get("filename") or f"samples/{safe_slug}.py").strip()

        # Support canonical {file_content, diff}, SecurityEval {code}, and BigCodeBench {code_prompt + canonical_solution}
        file_content = str(rec.get("file_content") or rec.get("code") or "")
        if not file_content.strip():
            code_prompt = str(rec.get("code_prompt") or rec.get("complete_prompt") or rec.get("prompt") or "")
            canonical_sol = str(rec.get("canonical_solution") or "")
            if code_prompt.strip() and canonical_sol.strip():
                file_content = f"{code_prompt.rstrip()}\n{canonical_sol.rstrip()}\n"
            elif code_prompt.strip():
                file_content = code_prompt
            elif canonical_sol.strip():
                file_content = canonical_sol

        diff = str(rec.get("diff") or rec.get("patch") or "")
        if not diff.strip() and file_content.strip():
            diff = _synthesize_unified_diff(file_content, file_path)
        if not diff.strip():
            raise ValueError(f"Sample '{sample_id}' must include either 'diff' or 'file_content'.")

        raw_title = rec.get("title") or rec.get("name")
        if not raw_title and rec.get("instruct_prompt"):
            first_line = str(rec["instruct_prompt"]).strip().splitlines()[0]
            raw_title = f"{sample_id}: {first_line[:90]}"
        title = str(raw_title or f"Sample {sample_id}").strip()
        line_count = max(1, len(file_content.splitlines())) if file_content else 1
        ground_truth = _coerce_ground_truth(rec.get("ground_truth"), default_end_line=line_count)
        # Support flat SecurityEval-style cwe/vulnerable_line fields if ground_truth absent.
        if not ground_truth and (rec.get("cwe") or rec.get("cwe_id")):
            line_no = int(rec.get("vulnerable_line") or rec.get("start_line") or 1)
            ground_truth = [
                BenchmarkGroundTruthItem(
                    category="security",
                    severity=str(rec.get("severity") or "high"),
                    start_line=max(1, line_no),
                    end_line=max(1, int(rec.get("end_line") or line_no)),
                    cwe=str(rec.get("cwe") or rec.get("cwe_id")),
                    description=str(rec.get("description") or title),
                )
            ]

        samples.append(
            BenchmarkDatasetSample(
                sample_id=sample_id,
                title=title,
                file_path=file_path,
                diff=diff,
                file_content=file_content,
                ground_truth=ground_truth,
            )
        )
    return samples
