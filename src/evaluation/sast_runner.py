"""SAST (Bandit) benchmark runner with strict ephemeral temp-file cleanup (CR_09)."""

from __future__ import annotations

import ast
import asyncio
import json
import re
import shutil
import sys
import tempfile
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from src.evaluation.models import BenchmarkFinding

BanditExecutor = Callable[[Path], Awaitable[list[dict[str, Any]]]]

_BANDIT_CONFIDENCE_MAP = {
    "HIGH": 0.90,
    "MEDIUM": 0.70,
    "LOW": 0.45,
}
_SECRET_LITERAL_RE = re.compile(
    r"(?:prod_api_secret_|billing_api_secret_|hardcoded_secret|sk_live_|ghp_|github_pat_|AKIA[0-9A-Z]{16})"
)
_SQL_KEYWORDS_RE = re.compile(r"\b(?:SELECT|INSERT|UPDATE|DELETE)\b", re.IGNORECASE)


def _ast_bandit_equivalent_scan(source: str, rel_path: str) -> list[dict[str, Any]]:
    """Deterministic Python AST security fallback used only when the `bandit` binary is unavailable."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []

    issues: list[dict[str, Any]] = []
    for node in ast.walk(tree):
        lineno = int(getattr(node, "lineno", 1) or 1)
        end_lineno = int(getattr(node, "end_lineno", lineno) or lineno)

        if isinstance(node, ast.Call):
            func_name = _resolve_call_name(node.func)
            # B602: subprocess with shell=True
            if func_name.startswith(("subprocess.", "os.system", "os.popen")):
                has_shell_true = any(
                    kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True
                    for kw in node.keywords
                )
                if has_shell_true or func_name in ("os.system", "os.popen"):
                    issues.append(
                        {
                            "test_id": "B602",
                            "issue_severity": "HIGH",
                            "issue_confidence": "HIGH",
                            "line_number": lineno,
                            "end_col_offset": end_lineno,
                            "line_range": list(range(lineno, end_lineno + 1)),
                            "issue_text": f"Subprocess call ({func_name}) with shell=True identified (CWE-78).",
                            "filename": rel_path,
                        }
                    )
            # B301: pickle.loads / pickle.load
            elif func_name in ("pickle.loads", "pickle.load", "yaml.load"):
                issues.append(
                    {
                        "test_id": "B301",
                        "issue_severity": "HIGH",
                        "issue_confidence": "HIGH",
                        "line_number": lineno,
                        "line_range": list(range(lineno, end_lineno + 1)),
                        "issue_text": f"Unsafe deserialization via {func_name} (CWE-502).",
                        "filename": rel_path,
                    }
                )
            # B324: hashlib.md5 / sha1
            elif func_name in ("hashlib.md5", "hashlib.sha1"):
                issues.append(
                    {
                        "test_id": "B324",
                        "issue_severity": "HIGH",
                        "issue_confidence": "HIGH",
                        "line_number": lineno,
                        "line_range": list(range(lineno, end_lineno + 1)),
                        "issue_text": f"Use of weak cryptographic hash {func_name} (CWE-328).",
                        "filename": rel_path,
                    }
                )
        # B608: SQL string interpolation via f-string
        elif isinstance(node, ast.JoinedStr):
            literal_text = " ".join(
                str(v.value) for v in node.values if isinstance(v, ast.Constant) and isinstance(v.value, str)
            )
            if _SQL_KEYWORDS_RE.search(literal_text):
                issues.append(
                    {
                        "test_id": "B608",
                        "issue_severity": "MEDIUM",
                        "issue_confidence": "MEDIUM",
                        "line_number": lineno,
                        "line_range": list(range(lineno, end_lineno + 1)),
                        "issue_text": "Possible SQL injection vector through string-based query construction (CWE-89).",
                        "filename": rel_path,
                    }
                )
        # B105: Hardcoded secret token
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if _SECRET_LITERAL_RE.search(node.value):
                issues.append(
                    {
                        "test_id": "B105",
                        "issue_severity": "HIGH",
                        "issue_confidence": "MEDIUM",
                        "line_number": lineno,
                        "line_range": list(range(lineno, end_lineno + 1)),
                        "issue_text": "Possible hardcoded secret credential detected (CWE-798).",
                        "filename": rel_path,
                    }
                )
    return issues


def _resolve_call_name(func: ast.AST) -> str:
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        parent = _resolve_call_name(func.value)
        return f"{parent}.{func.attr}" if parent else func.attr
    return ""


async def _run_bandit_subprocess(target_dir: Path) -> list[dict[str, Any]]:
    """Invoke Bandit CLI in JSON mode against an ephemeral temp directory."""
    bandit_bin = shutil.which("bandit")
    if bandit_bin:
        cmd = [bandit_bin, "-r", "-f", "json", "-q", str(target_dir)]
    else:
        # Check if bandit is installed as a Python module in the current interpreter.
        probe = await asyncio.create_subprocess_exec(
            sys.executable,
            "-c",
            "import bandit",
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        await probe.wait()
        if probe.returncode != 0:
            raise FileNotFoundError("bandit binary/module is not installed in this environment.")
        cmd = [sys.executable, "-m", "bandit", "-r", "-f", "json", "-q", str(target_dir)]

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout_bytes, _ = await proc.communicate()
    raw_out = stdout_bytes.decode("utf-8", errors="replace").strip()
    if not raw_out:
        return []
    try:
        parsed = json.loads(raw_out)
    except json.JSONDecodeError:
        return []
    results = parsed.get("results", [])
    return results if isinstance(results, list) else []


class SastBanditRunner:
    """Runs Bandit SAST on changed Python files in a temp directory deleted in `finally` (CR_09)."""

    def __init__(self, executor: BanditExecutor | None = None) -> None:
        self._executor = executor

    async def run(
        self,
        item_key: str,
        file_contents: dict[str, str],
        valid_lines_by_file: dict[str, set[int]],
    ) -> tuple[list[BenchmarkFinding], float]:
        """Run Bandit on changed `.py` files and return `(findings, latency_seconds)`."""
        started = time.monotonic()
        py_files = {
            path: content
            for path, content in file_contents.items()
            if path.lower().endswith(".py") and content.strip()
        }
        if not py_files:
            return [], round(time.monotonic() - started, 3)

        raw_results: list[dict[str, Any]] = []
        tmp_dir = Path(tempfile.mkdtemp(prefix="macqas_sast_"))
        path_map: dict[str, str] = {}
        try:
            for rel_path, content in py_files.items():
                safe_rel = Path(rel_path.lstrip("/"))
                dest = (tmp_dir / safe_rel).resolve()
                if not str(dest).startswith(str(tmp_dir.resolve())):
                    continue
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_text(content, encoding="utf-8")
                path_map[str(dest)] = rel_path

            if self._executor is not None:
                raw_results = await self._executor(tmp_dir)
            else:
                try:
                    raw_results = await _run_bandit_subprocess(tmp_dir)
                except FileNotFoundError:
                    for rel_path, content in py_files.items():
                        raw_results.extend(_ast_bandit_equivalent_scan(content, rel_path))
        finally:
            # CR_09: Always remove ephemeral source copies immediately after Bandit finishes.
            shutil.rmtree(tmp_dir, ignore_errors=True)

        findings: list[BenchmarkFinding] = []
        for entry in raw_results:
            if not isinstance(entry, dict):
                continue
            raw_fname = str(entry.get("filename") or "")
            resolved_rel = path_map.get(str(Path(raw_fname).resolve()), raw_fname)
            if resolved_rel not in py_files:
                # Try suffix matching for mocked filenames
                matched_key = next(
                    (k for k in py_files if raw_fname.endswith(k) or k.endswith(raw_fname)),
                    None,
                )
                resolved_rel = matched_key or resolved_rel

            line_range = entry.get("line_range")
            if isinstance(line_range, list) and line_range:
                start_line = max(1, int(min(line_range)))
                end_line = max(start_line, int(max(line_range)))
            else:
                start_line = max(1, int(entry.get("line_number") or 1))
                end_line = start_line

            valid_lines = valid_lines_by_file.get(resolved_rel, set())
            grounded = (
                any(ln in valid_lines for ln in range(start_line, end_line + 1))
                if valid_lines
                else True
            )
            sev = str(entry.get("issue_severity") or "medium").strip().lower()
            conf_key = str(entry.get("issue_confidence") or "MEDIUM").strip().upper()
            conf = _BANDIT_CONFIDENCE_MAP.get(conf_key, 0.70)
            test_id = str(entry.get("test_id") or "").strip()
            msg = str(entry.get("issue_text") or "Bandit security finding").strip()
            if test_id and test_id not in msg:
                msg = f"[{test_id}] {msg}"

            findings.append(
                BenchmarkFinding(
                    system="sast",
                    item_key=item_key,
                    file_path=resolved_rel,
                    start_line=start_line,
                    end_line=end_line,
                    category="security",
                    severity=sev,
                    confidence=conf,
                    message=msg,
                    grounded_in_diff=grounded,
                )
            )

        return findings, round(time.monotonic() - started, 3)
