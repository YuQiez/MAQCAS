"""Single-LLM monolithic baseline runner (CR_03: temperature=0, CR_07: 100k token cap)."""

from __future__ import annotations

import time
from typing import Any

from src.agents.base import _try_parse_json_object, extract_json_text
from src.agents.llm_client import DeterministicLLMClient, DeterministicLLMRequest
from src.config.settings import MACQASSettings
from src.evaluation.models import BenchmarkFinding
from src.parser.diff_parser import estimate_tokens
from src.parser.models import ParsedPRContext

SINGLE_LLM_SYSTEM_PROMPT = """\
You are a single-pass static Python code reviewer performing a combined review of a GitHub Pull Request diff across Security (OWASP/CWE), Performance (complexity, blocking I/O, N+1, memory), and Clean Code (PEP 8, maintainability, bugs).

Rules:
1. Analyze ONLY the supplied normalized diff lines (`L<num>:`).
2. Report concrete issues with exact `file_path`, `start_line`, `end_line` (1-based inclusive), `category` (`security`, `performance`, or `clean_code`), `severity` (`critical`, `high`, `medium`, `low`, `info`), `confidence` (0.0 to 1.0), and concise `message`.
3. If no defects are present, return an empty `findings` array.
4. Output ONLY a single valid JSON object matching:
{
  "summary": "Brief plain-text summary",
  "findings": [
    {
      "file_path": "app/users.py",
      "start_line": 5,
      "end_line": 6,
      "category": "security|performance|clean_code",
      "severity": "critical|high|medium|low|info",
      "confidence": 0.9,
      "message": "Concise technical defect description"
    }
  ]
}
"""


class SingleLLMBaselineRunner:
    """Monolithic Single-LLM baseline using the exact same model and temperature=0 as MACQAS."""

    def __init__(
        self,
        llm_client: DeterministicLLMClient,
        settings: MACQASSettings,
    ) -> None:
        self._llm_client = llm_client
        self._settings = settings

    async def run(
        self,
        item_key: str,
        context: ParsedPRContext,
        valid_lines_by_file: dict[str, set[int]],
    ) -> tuple[list[BenchmarkFinding], float, int]:
        """Run single monolithic LLM call and return `(findings, latency_seconds, tokens_used)`."""
        started = time.monotonic()
        if not context.rendered_diff.strip():
            return [], round(time.monotonic() - started, 3), 0

        user_prompt = (
            f"Repository: {context.repo_full_name}\n"
            f"Item: {item_key}\n\n"
            "Normalized Diff:\n"
            f"{context.rendered_diff}\n\n"
            "Return ONLY a valid JSON object matching the required schema."
        )

        estimated = (
            estimate_tokens(SINGLE_LLM_SYSTEM_PROMPT)
            + estimate_tokens(user_prompt)
            + self._settings.llm_max_output_tokens
        )
        if estimated > self._settings.token_budget:
            raise ValueError(
                f"Single-LLM baseline tokens ({estimated}) exceed CR_07 budget ({self._settings.token_budget})."
            )

        request = DeterministicLLMRequest(
            system_prompt=SINGLE_LLM_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            model=self._settings.llm_model,
            temperature=self._settings.llm_temperature,
            top_p=self._settings.llm_top_p,
            do_sample=self._settings.llm_do_sample,
            seed=self._settings.llm_seed,
            max_output_tokens=self._settings.llm_max_output_tokens,
        )
        response = await self._llm_client.complete_json(request)
        tokens_used = response.total_tokens if response.total_tokens > 0 else estimated

        parsed = _try_parse_json_object(extract_json_text(response.content))
        if parsed is None:
            return [], round(time.monotonic() - started, 3), tokens_used

        raw_findings = parsed.get("findings", [])
        if not isinstance(raw_findings, list):
            raw_findings = []

        findings: list[BenchmarkFinding] = []
        for entry in raw_findings:
            if not isinstance(entry, dict):
                continue
            parsed_finding = self._parse_entry(item_key, entry, valid_lines_by_file)
            if parsed_finding is not None:
                findings.append(parsed_finding)

        return findings, round(time.monotonic() - started, 3), tokens_used

    @staticmethod
    def _parse_entry(
        item_key: str,
        entry: dict[str, Any],
        valid_lines_by_file: dict[str, set[int]],
    ) -> BenchmarkFinding | None:
        file_path = str(entry.get("file_path") or entry.get("file") or "").strip()
        if not file_path:
            return None

        line_range = entry.get("line_range")
        if isinstance(line_range, dict):
            start_line = int(line_range.get("start") or 1)
            end_line = int(line_range.get("end") or start_line)
        else:
            start_line = int(entry.get("start_line") or entry.get("line_start") or entry.get("line") or 1)
            end_line = int(entry.get("end_line") or entry.get("line_end") or start_line)
        start_line = max(1, start_line)
        end_line = max(start_line, end_line)

        category = str(entry.get("category") or entry.get("agent_role") or "general").strip().lower()
        severity = str(entry.get("severity") or "medium").strip().lower()
        try:
            confidence = max(0.0, min(1.0, float(entry.get("confidence", 0.75))))
        except (TypeError, ValueError):
            confidence = 0.75

        message = entry.get("message") or entry.get("claim") or entry.get("finding") or "Single-LLM finding"
        valid_lines = valid_lines_by_file.get(file_path, set())
        grounded = (
            any(ln in valid_lines for ln in range(start_line, end_line + 1))
            if valid_lines
            else False
        )

        return BenchmarkFinding(
            system="single_llm",
            item_key=item_key,
            file_path=file_path,
            start_line=start_line,
            end_line=end_line,
            category=category,
            severity=severity,
            confidence=confidence,
            message=message,
            grounded_in_diff=grounded,
        )
