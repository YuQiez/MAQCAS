"""OWASP Top 10 / CWE-grounded Security Agent implementation."""

from __future__ import annotations

import json
import re

from src.agents.llm_client import DeterministicLLMClient, DeterministicLLMRequest
from src.agents.schemas import SecurityReviewResult
from src.config.settings import MACQASSettings
from src.parser.diff_parser import estimate_tokens
from src.parser.models import ParsedPRContext

CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)

SECURITY_AGENT_SYSTEM_PROMPT = """\
You are the MACQAS Security Agent, a deterministic static code security reviewer analyzing GitHub Pull Request diffs.

Ground every finding strictly in the OWASP Top 10 (2021) and CWE taxonomy:
- A01:2021 Broken Access Control (e.g., CWE-22 Path Traversal, CWE-284, CWE-639 IDOR, CWE-862 Missing Authorization)
- A02:2021 Cryptographic Failures (e.g., CWE-327 Weak Crypto, CWE-328 Weak Hash, CWE-798 Hardcoded Secrets)
- A03:2021 Injection (e.g., CWE-78 OS Command Injection, CWE-79 XSS, CWE-89 SQL Injection, CWE-94 Code Injection)
- A04:2021 Insecure Design (e.g., CWE-209 Info Exposure, CWE-307 Improper Restriction of Excessive Auth Attempts)
- A05:2021 Security Misconfiguration (e.g., CWE-16, CWE-611 XXE, CWE-942 Permissive CORS, debug mode enabled)
- A07:2021 Identification and Authentication Failures (e.g., CWE-287, CWE-384, CWE-521 Weak Passwords)
- A08:2021 Software and Data Integrity Failures (e.g., CWE-502 Unsafe Deserialization such as pickle/yaml.load)
- A09:2021 Security Logging and Monitoring Failures (e.g., CWE-532 Sensitive Information in Logs)
- A10:2021 Server-Side Request Forgery (e.g., CWE-918 SSRF)

Strict Review Rules:
1. Analyze ONLY the supplied PR diff and AST scope annotations. Never speculate about unseen files.
2. Report only concrete, evidence-backed security issues introduced or exposed by the diff.
3. Every finding MUST include exact `file`, `line_range` (`start` and `end`, 1-based inclusive from the `L<num>:` annotations), `severity` (`critical`, `high`, `medium`, `low`, or `info`), `confidence` (float 0.0 to 1.0), `cwe_id`, `owasp_category`, `evidence`, and `remediation`.
4. If no security vulnerabilities are present, return an empty `findings` array and a concise `summary`.
5. Output ONLY a single valid JSON object conforming exactly to this schema (no prose outside JSON):
{
  "summary": "string",
  "findings": [
    {
      "finding": "string",
      "file": "path/to/file.py",
      "line_range": {"start": 10, "end": 12},
      "severity": "critical|high|medium|low|info",
      "confidence": 0.95,
      "cwe_id": "CWE-89",
      "owasp_category": "A03:2021-Injection",
      "evidence": "Verbatim diff line(s) and brief technical proof",
      "remediation": "Minimal concrete fix"
    }
  ]
}
"""


def _extract_json_text(raw_content: str) -> str:
    """Strip optional Markdown JSON code fences before strict JSON decoding."""
    stripped = raw_content.strip()
    if stripped.startswith("```"):
        stripped = CODE_FENCE_RE.sub("", stripped).strip()
    return stripped


class SecurityAgent:
    """Deterministic OWASP/CWE Security Agent for PR diffs."""

    def __init__(
        self,
        llm_client: DeterministicLLMClient,
        settings: MACQASSettings,
    ) -> None:
        self._llm_client = llm_client
        self._settings = settings

    @property
    def system_prompt(self) -> str:
        return SECURITY_AGENT_SYSTEM_PROMPT

    def build_user_prompt(self, context: ParsedPRContext) -> str:
        """Assemble the deterministic user prompt from normalized PR diff context."""
        truncation_notice = (
            "YES (diff was deterministically truncated to respect the token budget cap)"
            if context.budget_report.truncated
            else "NO"
        )
        return (
            f"Repository: {context.repo_full_name}\n"
            f"Pull Request: #{context.pr_number}\n"
            f"Head SHA: {context.head_sha}\n"
            f"Files Included: {len(context.budget_report.included_files)}\n"
            f"Files Omitted: {len(context.budget_report.omitted_files)}\n"
            f"Budget Truncated: {truncation_notice}\n\n"
            "Normalized Diff:\n"
            f"{context.rendered_diff or '[No reviewable text diff in this pull request]'}"
        )

    async def analyze(self, context: ParsedPRContext) -> SecurityReviewResult:
        """Run deterministic security analysis on `context` and validate structured output."""
        if not context.rendered_diff.strip():
            return SecurityReviewResult(
                summary="No reviewable text diff changes were found in this pull request.",
                findings=[],
                model_used=self._settings.llm_model,
                deterministic_seed=self._settings.llm_seed,
                tokens_estimated=0,
                truncated=context.budget_report.truncated,
            )

        user_prompt = self.build_user_prompt(context)
        estimated_total = (
            estimate_tokens(self.system_prompt)
            + estimate_tokens(user_prompt)
            + self._settings.llm_max_output_tokens
        )
        if estimated_total > self._settings.token_budget:
            raise ValueError(
                f"Estimated review tokens ({estimated_total}) exceed configured token budget "
                f"({self._settings.token_budget})."
            )

        request = DeterministicLLMRequest(
            system_prompt=self.system_prompt,
            user_prompt=user_prompt,
            model=self._settings.llm_model,
            temperature=self._settings.llm_temperature,
            top_p=self._settings.llm_top_p,
            do_sample=self._settings.llm_do_sample,
            seed=self._settings.llm_seed,
            max_output_tokens=self._settings.llm_max_output_tokens,
        )
        response = await self._llm_client.complete_json(request)

        try:
            parsed_json = json.loads(_extract_json_text(response.content))
        except json.JSONDecodeError as exc:
            raise ValueError("Security Agent received non-JSON output from LLM.") from exc

        result = SecurityReviewResult.model_validate(parsed_json)
        result.findings = result.sorted_findings()
        result.model_used = response.model or self._settings.llm_model
        result.deterministic_seed = self._settings.llm_seed
        result.tokens_estimated = (
            response.total_tokens if response.total_tokens > 0 else estimated_total
        )
        result.truncated = context.budget_report.truncated
        return result
