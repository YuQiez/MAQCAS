#!/usr/bin/env python3
"""
Generate a 50-sample Fault-Injected BigCodeBench dataset with exact line-level
ground-truth labels for MACQAS automated benchmarking.

Distribution (50 samples, fixed seed = 42):
  - 15 Security defects     (OWASP / CWE-89, CWE-78, CWE-798, CWE-502, CWE-22)
  - 15 Performance defects  (O(n^2) lookup, regex in loop, quadratic str concat,
                             blocking I/O in async def, unbounded cache growth)
  - 10 Clean Code defects   (bare except, mutable default arg, deep nesting,
                             god function > 55 lines)
  - 10 Benign / Clean PRs   (0 ground-truth defects, for FP / Hallucination / Kappa)

Usage:
  python scripts/generate_fault_injected_bigcodebench.py
  python scripts/generate_fault_injected_bigcodebench.py \
      --input eval/datasets/bigcodebench_full.jsonl \
      --output eval/datasets/bigcodebench_fault_injected_50.json
"""

from __future__ import annotations

import argparse
import ast
import difflib
import json
import random
from pathlib import Path
from typing import Any


SEED = 42


SECURITY_TEMPLATES: list[dict[str, Any]] = [
    {
        "id": "sql_injection",
        "title": "Add user lookup helper (SQL injection)",
        "category": "security",
        "severity": "High",
        "cwe": "CWE-89",
        "description": "Unsanitized user input interpolated directly into a SQL query string passed to cursor.execute(), enabling SQL injection.",
        "anchor_start": 'query = f"SELECT',
        "anchor_end": "cursor.execute(query)",
        "code": (
            "def fetch_record_by_name(cursor, username: str):\n"
            '    """Look up a user record by username."""\n'
            '    query = f"SELECT id, role FROM users WHERE username = \'{username}\'"\n'
            "    cursor.execute(query)\n"
            "    return cursor.fetchall()\n"
        ),
    },
    {
        "id": "command_injection",
        "title": "Add report export helper (command injection)",
        "category": "security",
        "severity": "Critical",
        "cwe": "CWE-78",
        "description": "Untrusted filename parameter passed into subprocess.run() with shell=True, allowing arbitrary OS command injection.",
        "anchor_start": "subprocess.run(",
        "anchor_end": "subprocess.run(",
        "code": (
            "import subprocess\n\n"
            "def export_archive(target_name: str) -> int:\n"
            '    """Compress a report directory using tar."""\n'
            '    cmd = f"tar -czf /tmp/{target_name}.tar.gz /tmp/reports"\n'
            "    completed = subprocess.run(cmd, shell=True, check=False)\n"
            "    return completed.returncode\n"
        ),
    },
    {
        "id": "hardcoded_secret",
        "title": "Add external service auth header (hardcoded credential)",
        "category": "security",
        "severity": "High",
        "cwe": "CWE-798",
        "description": "Hardcoded API secret token embedded directly in source code instead of loading from environment variables or a secrets manager.",
        "anchor_start": "API_SECRET_TOKEN =",
        "anchor_end": "API_SECRET_TOKEN =",
        "code": (
            'API_SECRET_TOKEN = "prod_api_secret_9f8a7b6c5d4e3f2a1b0c9d8e7f6a5b4c"\n\n'
            "def build_auth_headers() -> dict[str, str]:\n"
            '    """Return authorization headers for the upstream service."""\n'
            '    return {"Authorization": f"Bearer {API_SECRET_TOKEN}"}\n'
        ),
    },
    {
        "id": "insecure_deserialization",
        "title": "Add cached payload loader (insecure pickle deserialization)",
        "category": "security",
        "severity": "Critical",
        "cwe": "CWE-502",
        "description": "Untrusted byte payload deserialized with pickle.loads(), which allows arbitrary code execution.",
        "anchor_start": "return pickle.loads(",
        "anchor_end": "return pickle.loads(",
        "code": (
            "import pickle\n\n"
            "def load_cached_session(raw_payload: bytes) -> dict:\n"
            '    """Deserialize a session object received from an external client."""\n'
            "    return pickle.loads(raw_payload)\n"
        ),
    },
    {
        "id": "path_traversal",
        "title": "Add user document reader (path traversal)",
        "category": "security",
        "severity": "High",
        "cwe": "CWE-22",
        "description": "Unsanitized user-controlled filename concatenated into a filesystem path without normalization or base-directory containment check, enabling path traversal.",
        "anchor_start": 'target_path = f"/var/app/uploads/',
        "anchor_end": "with open(target_path",
        "code": (
            "def read_uploaded_document(filename: str) -> str:\n"
            '    """Read a user-uploaded text document from disk."""\n'
            '    target_path = f"/var/app/uploads/{filename}"\n'
            '    with open(target_path, "r", encoding="utf-8") as handle:\n'
            "        return handle.read()\n"
        ),
    },
]

PERFORMANCE_TEMPLATES: list[dict[str, Any]] = [
    {
        "id": "quadratic_lookup",
        "title": "Add duplicate detector (O(n^2) nested scan)",
        "category": "performance",
        "severity": "Medium",
        "cwe": None,
        "description": "Nested O(n^2) list membership scan inside a loop; converting the reference collection to a set reduces lookup complexity to O(n).",
        "anchor_start": "for item in primary:",
        "anchor_end": "matches.append(item)",
        "code": (
            "def find_common_elements(primary: list[str], secondary: list[str]) -> list[str]:\n"
            '    """Return elements present in both lists."""\n'
            "    matches: list[str] = []\n"
            "    for item in primary:\n"
            "        for candidate in secondary:\n"
            "            if item == candidate and item not in matches:\n"
            "                matches.append(item)\n"
            "    return matches\n"
        ),
    },
    {
        "id": "regex_in_loop",
        "title": "Add log line parser (repeated regex compilation in loop)",
        "category": "performance",
        "severity": "Medium",
        "cwe": None,
        "description": "Compiling the same regular expression on every iteration of a loop instead of pre-compiling once outside the loop.",
        "anchor_start": "pattern = re.compile(",
        "anchor_end": "if pattern.search(line):",
        "code": (
            "import re\n\n"
            "def extract_error_lines(lines: list[str]) -> list[str]:\n"
            '    """Filter lines containing timestamped error codes."""\n'
            "    results: list[str] = []\n"
            "    for line in lines:\n"
            '        pattern = re.compile(r"\\[ERROR\\]\\s+code=\\d+")\n'
            "        if pattern.search(line):\n"
            "            results.append(line)\n"
            "    return results\n"
        ),
    },
    {
        "id": "quadratic_string_concat",
        "title": "Add CSV report builder (quadratic string concatenation)",
        "category": "performance",
        "severity": "Medium",
        "cwe": None,
        "description": "Repeated string concatenation using '+=' inside a loop allocates a new string on every iteration (O(n^2)); use str.join() instead.",
        "anchor_start": "for row in rows:",
        "anchor_end": "output += ",
        "code": (
            "def render_csv_rows(rows: list[list[str]]) -> str:\n"
            '    """Serialize table rows into a CSV string."""\n'
            '    output = ""\n'
            "    for row in rows:\n"
            '        output += ",".join(row) + "\\n"\n'
            "    return output\n"
        ),
    },
    {
        "id": "blocking_io_in_async",
        "title": "Add async retry helper (blocking time.sleep in coroutine)",
        "category": "performance",
        "severity": "High",
        "cwe": None,
        "description": "Calling blocking time.sleep() inside an async def coroutine freezes the entire event loop; use await asyncio.sleep() instead.",
        "anchor_start": "time.sleep(delay_seconds)",
        "anchor_end": "time.sleep(delay_seconds)",
        "code": (
            "import time\n\n"
            "async def wait_before_retry(attempt: int) -> int:\n"
            '    """Back off before retrying an asynchronous operation."""\n'
            "    delay_seconds = min(2 ** attempt, 30)\n"
            "    time.sleep(delay_seconds)\n"
            "    return delay_seconds\n"
        ),
    },
    {
        "id": "unbounded_cache",
        "title": "Add request memoizer (unbounded in-memory cache growth)",
        "category": "performance",
        "severity": "Medium",
        "cwe": None,
        "description": "Global dictionary caches every incoming request payload indefinitely without size limit or eviction policy, causing unbounded memory growth.",
        "anchor_start": "_GLOBAL_PAYLOAD_CACHE[key]",
        "anchor_end": "_GLOBAL_PAYLOAD_CACHE[key]",
        "code": (
            "_GLOBAL_PAYLOAD_CACHE: dict[str, bytes] = {}\n\n"
            "def cache_payload(key: str, payload: bytes) -> int:\n"
            '    """Store raw payload bytes in module-level memory."""\n'
            "    _GLOBAL_PAYLOAD_CACHE[key] = payload\n"
            "    return len(_GLOBAL_PAYLOAD_CACHE)\n"
        ),
    },
]

CLEAN_CODE_TEMPLATES: list[dict[str, Any]] = [
    {
        "id": "bare_except",
        "title": "Add config parser wrapper (bare except swallowing errors)",
        "category": "clean_code",
        "severity": "Medium",
        "cwe": None,
        "description": "Bare 'except:' clause silently swallows all exceptions including KeyboardInterrupt and SystemExit, masking failures.",
        "anchor_start": "except:",
        "anchor_end": "return {}",
        "code": (
            "import json\n\n"
            "def parse_optional_json(raw: str) -> dict:\n"
            '    """Parse a JSON string and fall back to an empty dict."""\n'
            "    try:\n"
            "        return json.loads(raw)\n"
            "    except:\n"
            "        return {}\n"
        ),
    },
    {
        "id": "mutable_default_arg",
        "title": "Add batch collector (mutable default argument)",
        "category": "clean_code",
        "severity": "Medium",
        "cwe": None,
        "description": "Using a mutable list as a default function argument causes state to leak across calls; default to None and initialize inside the function.",
        "anchor_start": "def append_audit_tag(",
        "anchor_end": "return tags",
        "code": (
            "def append_audit_tag(tag: str, tags: list[str] = []) -> list[str]:\n"
            '    """Append a tag to the audit tag collection."""\n'
            "    tags.append(tag)\n"
            "    return tags\n"
        ),
    },
    {
        "id": "deep_nesting_magic_numbers",
        "title": "Add tier evaluator (deep nesting and magic numbers)",
        "category": "clean_code",
        "severity": "Medium",
        "cwe": None,
        "description": "Deeply nested conditional blocks with unexplained magic numbers hurt readability and maintainability; use guard clauses and named constants.",
        "anchor_start": "def classify_score(",
        "anchor_end": "return 0",
        "code": (
            "def classify_score(a: int, b: int, c: int, d: int, e: int) -> int:\n"
            "    if a > 17:\n"
            "        if b < 42:\n"
            "            if c != 9:\n"
            "                if d >= 103:\n"
            "                    if e == 7:\n"
            "                        return 99\n"
            "                    return 54\n"
            "                return 31\n"
            "            return 12\n"
            "        return 5\n"
            "    return 0\n"
        ),
    },
    {
        "id": "god_function",
        "title": "Add monolithic order processor (excessive function length > 50 lines)",
        "category": "clean_code",
        "severity": "Medium",
        "cwe": None,
        "description": "Monolithic function exceeds 50 lines with repetitive validation and pricing branches; decompose into focused helper functions.",
        "anchor_start": "def process_order_summary(",
        "anchor_end": "return summary",
        "code": (
            "def process_order_summary(order: dict) -> dict:\n"
            "    summary: dict[str, object] = {}\n"
            "    subtotal = 0.0\n"
            "    tax = 0.0\n"
            "    discount = 0.0\n"
            "    shipping = 0.0\n"
            '    items = order.get("items", [])\n'
            "    for item in items:\n"
            '        subtotal += float(item.get("price", 0.0)) * int(item.get("qty", 1))\n'
            '    region = order.get("region", "US")\n'
            '    if region == "US":\n'
            "        tax = subtotal * 0.07\n"
            '    elif region == "EU":\n'
            "        tax = subtotal * 0.20\n"
            '    elif region == "UK":\n'
            "        tax = subtotal * 0.20\n"
            '    elif region == "MY":\n'
            "        tax = subtotal * 0.08\n"
            '    elif region == "SG":\n'
            "        tax = subtotal * 0.09\n"
            "    else:\n"
            "        tax = subtotal * 0.10\n"
            '    tier = order.get("tier", "standard")\n'
            '    if tier == "gold":\n'
            "        discount = subtotal * 0.15\n"
            '    elif tier == "silver":\n'
            "        discount = subtotal * 0.10\n"
            '    elif tier == "bronze":\n'
            "        discount = subtotal * 0.05\n"
            '    elif tier == "vip":\n'
            "        discount = subtotal * 0.25\n"
            "    else:\n"
            "        discount = 0.0\n"
            '    weight = float(order.get("weight_kg", 1.0))\n'
            "    if weight <= 1.0:\n"
            "        shipping = 5.0\n"
            "    elif weight <= 5.0:\n"
            "        shipping = 12.0\n"
            "    elif weight <= 10.0:\n"
            "        shipping = 25.0\n"
            "    elif weight <= 20.0:\n"
            "        shipping = 45.0\n"
            "    else:\n"
            "        shipping = 75.0\n"
            '    if order.get("express"):\n'
            "        shipping += 15.0\n"
            '    if order.get("insured"):\n'
            "        shipping += 8.0\n"
            '    if order.get("gift_wrap"):\n'
            "        shipping += 4.0\n"
            "    total = max(0.0, subtotal + tax + shipping - discount)\n"
            '    summary["subtotal"] = round(subtotal, 2)\n'
            '    summary["tax"] = round(tax, 2)\n'
            '    summary["discount"] = round(discount, 2)\n'
            '    summary["shipping"] = round(shipping, 2)\n'
            '    summary["total"] = round(total, 2)\n'
            '    summary["region"] = region\n'
            '    summary["tier"] = tier\n'
            '    summary["item_count"] = len(items)\n'
            "    return summary\n"
        ),
    },
]

CLEAN_BENIGN_TEMPLATES: list[dict[str, Any]] = [
    {
        "id": "clean_dedup",
        "title": "Add order-preserving deduplication helper",
        "code": (
            "def deduplicate_preserving_order(items: list[str]) -> list[str]:\n"
            '    """Return unique items while preserving their first-seen order."""\n'
            "    seen: set[str] = set()\n"
            "    unique: list[str] = []\n"
            "    for item in items:\n"
            "        if item not in seen:\n"
            "            seen.add(item)\n"
            "            unique.append(item)\n"
            "    return unique\n"
        ),
    },
    {
        "id": "clean_clamp",
        "title": "Add bounded numeric clamp helper",
        "code": (
            "def clamp_value(value: float, lower: float, upper: float) -> float:\n"
            '    """Clamp a numeric value into the inclusive range [lower, upper]."""\n'
            "    if lower > upper:\n"
            '        raise ValueError("lower bound must not exceed upper bound")\n'
            "    return max(lower, min(value, upper))\n"
        ),
    },
    {
        "id": "clean_chunk",
        "title": "Add fixed-size sequence chunking helper",
        "code": (
            "def chunk_sequence(items: list[int], size: int) -> list[list[int]]:\n"
            '    """Split a list into consecutive chunks of length `size`."""\n'
            "    if size <= 0:\n"
            '        raise ValueError("chunk size must be positive")\n'
            "    return [items[idx : idx + size] for idx in range(0, len(items), size)]\n"
        ),
    },
    {
        "id": "clean_normalize_keys",
        "title": "Add dictionary key normalization helper",
        "code": (
            "def normalize_keys(mapping: dict[str, str]) -> dict[str, str]:\n"
            '    """Return a copy of `mapping` with stripped, lowercase keys."""\n'
            "    return {key.strip().lower(): value for key, value in mapping.items()}\n"
        ),
    },
    {
        "id": "clean_safe_divide",
        "title": "Add safe division helper",
        "code": (
            "def safe_divide(numerator: float, denominator: float, default: float = 0.0) -> float:\n"
            '    """Divide two numbers, returning `default` when denominator is zero."""\n'
            "    if denominator == 0.0:\n"
            "        return default\n"
            "    return numerator / denominator\n"
        ),
    },
]


def extract_base_code(row: dict[str, Any]) -> str:
    """Reconstruct valid Python source from a BigCodeBench row."""
    if row.get("complete_prompt") and row.get("canonical_solution"):
        return f"{row['complete_prompt'].rstrip()}\n{row['canonical_solution'].rstrip()}\n"
    if row.get("code_prompt") and row.get("canonical_solution"):
        return f"{row['code_prompt'].rstrip()}\n{row['canonical_solution'].rstrip()}\n"
    code = str(row.get("code") or row.get("file_content") or "").strip()
    return f"{code}\n" if code else ""


def load_bigcodebench_rows(input_path: Path | None, count: int, seed: int) -> list[dict[str, Any]]:
    """Load rows from a local JSON/JSONL file or Hugging Face bigcode/bigcodebench."""
    rows: list[dict[str, Any]] = []
    if input_path and input_path.exists():
        text = input_path.read_text(encoding="utf-8").strip()
        if input_path.suffix == ".jsonl":
            rows = [json.loads(line) for line in text.splitlines() if line.strip()]
        else:
            parsed = json.loads(text)
            rows = parsed if isinstance(parsed, list) else parsed.get("samples", [])
    else:
        from datasets import load_dataset  # type: ignore

        ds = load_dataset("bigcode/bigcodebench")
        latest_split = sorted(ds.keys())[-1]
        rows = [dict(row) for row in ds[latest_split]]

    valid_rows: list[dict[str, Any]] = []
    for row in rows:
        base_code = extract_base_code(row)
        if not base_code:
            continue
        try:
            ast.parse(base_code)
            valid_rows.append(row)
        except SyntaxError:
            continue

    if len(valid_rows) < count:
        raise RuntimeError(
            f"Only {len(valid_rows)} syntactically valid BigCodeBench tasks found; need {count}."
        )

    rng = random.Random(seed)
    return rng.sample(valid_rows, count)


def find_line_span(full_code: str, start_anchor: str, end_anchor: str, min_line: int) -> tuple[int, int]:
    """Locate the exact 1-indexed [start_line, end_line] of an injected fault."""
    lines = full_code.splitlines()
    start_line = None
    end_line = None
    for idx in range(min_line - 1, len(lines)):
        if start_line is None and start_anchor in lines[idx]:
            start_line = idx + 1
        if start_line is not None and end_anchor in lines[idx]:
            end_line = idx + 1
            break
    if start_line is None or end_line is None:
        raise ValueError(
            f"Could not locate anchors ({start_anchor!r}, {end_anchor!r}) after line {min_line}"
        )
    return start_line, end_line


def make_unified_diff(file_path: str, before: str, after: str) -> str:
    """Generate a standard Git-style unified diff."""
    diff_lines = difflib.unified_diff(
        before.splitlines(keepends=True),
        after.splitlines(keepends=True),
        fromfile=f"a/{file_path}",
        tofile=f"b/{file_path}",
        n=3,
    )
    return "".join(diff_lines)


def build_dataset(rows: list[dict[str, Any]], seed: int = SEED) -> list[dict[str, Any]]:
    """Build 50 stratified fault-injected & clean BigCodeBench PR samples."""
    if len(rows) != 50:
        raise ValueError(f"Expected 50 rows, got {len(rows)}")

    plan: list[tuple[str, dict[str, Any]]] = []
    for i in range(15):
        plan.append(("fault", SECURITY_TEMPLATES[i % len(SECURITY_TEMPLATES)]))
    for i in range(15):
        plan.append(("fault", PERFORMANCE_TEMPLATES[i % len(PERFORMANCE_TEMPLATES)]))
    for i in range(10):
        plan.append(("fault", CLEAN_CODE_TEMPLATES[i % len(CLEAN_CODE_TEMPLATES)]))
    for i in range(10):
        plan.append(("clean", CLEAN_BENIGN_TEMPLATES[i % len(CLEAN_BENIGN_TEMPLATES)]))

    rng = random.Random(seed)
    rng.shuffle(plan)

    samples: list[dict[str, Any]] = []
    for idx, (row, (kind, tmpl)) in enumerate(zip(rows, plan), start=1):
        task_id = str(row.get("task_id") or f"BigCodeBench/{idx - 1}")
        safe_task_slug = task_id.lower().replace("/", "_").replace(" ", "_")
        file_path = f"src/{safe_task_slug}.py"

        base_code = extract_base_code(row).rstrip() + "\n"
        base_line_count = len(base_code.splitlines())

        injected_block = tmpl["code"].rstrip() + "\n"
        after_code = f"{base_code}\n\n{injected_block}"

        # Validate resulting Python syntax so Bandit and AST parsers succeed
        ast.parse(after_code)

        diff = make_unified_diff(file_path, base_code, after_code)

        if kind == "fault":
            start_line, end_line = find_line_span(
                after_code,
                tmpl["anchor_start"],
                tmpl["anchor_end"],
                min_line=base_line_count + 1,
            )
            gt_entry: dict[str, Any] = {
                "category": tmpl["category"],
                "severity": tmpl["severity"],
                "start_line": start_line,
                "end_line": end_line,
                "description": tmpl["description"],
            }
            if tmpl.get("cwe"):
                gt_entry["cwe"] = tmpl["cwe"]
            ground_truth = [gt_entry]
            prefix = tmpl["category"][:3]
        else:
            ground_truth = []
            prefix = "cln"

        samples.append(
            {
                "sample_id": f"bcb-{prefix}-{idx:03d}",
                "source_task_id": task_id,
                "title": f"{task_id} — {tmpl['title']}",
                "file_path": file_path,
                "diff": diff,
                "file_content": after_code,
                "ground_truth": ground_truth,
            }
        )

    return samples


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate a 50-sample Fault-Injected BigCodeBench dataset with ground-truth labels."
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=Path("eval/datasets/bigcodebench_full.jsonl"),
        help="Optional local BigCodeBench JSON/JSONL file. Falls back to Hugging Face if missing.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("eval/datasets/bigcodebench_fault_injected_50.json"),
        help="Output JSON path (default: eval/datasets/bigcodebench_fault_injected_50.json).",
    )
    parser.add_argument("--seed", type=int, default=SEED, help="Random seed for reproducibility.")
    args = parser.parse_args()

    rows = load_bigcodebench_rows(args.input, count=50, seed=args.seed)
    samples = build_dataset(rows, seed=args.seed)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(samples, indent=2), encoding="utf-8")

    counts = {"security": 0, "performance": 0, "clean_code": 0, "clean_benign": 0}
    for s in samples:
        if not s["ground_truth"]:
            counts["clean_benign"] += 1
        else:
            counts[s["ground_truth"][0]["category"]] += 1

    print(f"Generated {len(samples)} samples -> {args.output}")
    print(f"Breakdown: {counts}")


if __name__ == "__main__":
    main()