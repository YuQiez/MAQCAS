"""OWASP Top 10 / CWE-grounded Security Agent implementation."""

from __future__ import annotations

from typing import Any, ClassVar

from src.agents.base import BaseAgent
from src.agents.schemas import AgentReviewResult, AgentRole, SecurityReviewResult
from src.parser.models import ParsedPRContext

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

Strict Review Rules (Conservatism Rubric):
1. Analyze ONLY the supplied PR diff and AST scope annotations. Never speculate about unseen files.
2. Report only concrete, evidence-backed security issues introduced or exposed by the diff.
3. Every finding MUST include exact `file`, `line_range` (`start` and `end`, 1-based inclusive from the `L<num>:` annotations), `severity` (`critical`, `high`, `medium`, `low`, or `info`), `confidence` (float 0.0 to 1.0), `cwe_id`, `owasp_category`, `evidence`, and `remediation`.
4. If no security vulnerabilities are present, return an empty `findings` array and a concise `summary`.
5. Limit output to at most the top 8 highest-severity findings, keep `evidence` under 140 characters with properly JSON-escaped quotes, and output ONLY a single valid JSON object conforming exactly to this schema (no prose outside JSON):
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


def _normalize_security_payload(parsed_json: dict[str, Any]) -> dict[str, Any]:
    """Accept either Iteration 1 (`finding`/`file`/`line_range`) or Iteration 2 (`claim`/`file_path`/`line_start`/`line_end`) finding keys."""
    normalized_payload = dict(parsed_json)
    if not str(normalized_payload.get("summary") or "").strip():
        normalized_payload["summary"] = "Security review completed."
    raw_findings = normalized_payload.get("findings")
    if not isinstance(raw_findings, list):
        return normalized_payload

    normalized_findings: list[Any] = []
    for item in raw_findings:
        if not isinstance(item, dict):
            normalized_findings.append(item)
            continue
        entry = dict(item)
        if "finding" not in entry and "claim" in entry:
            entry["finding"] = entry["claim"]
        if "file" not in entry and "file_path" in entry:
            entry["file"] = entry["file_path"]
        if "line_range" not in entry and "line_start" in entry and "line_end" in entry:
            entry["line_range"] = {
                "start": entry["line_start"],
                "end": entry["line_end"],
            }
        normalized_findings.append(entry)

    normalized_payload["findings"] = normalized_findings
    return normalized_payload


class SecurityAgent(BaseAgent[SecurityReviewResult]):
    """Deterministic OWASP/CWE Security Agent for PR diffs."""

    agent_role: ClassVar[AgentRole] = AgentRole.SECURITY

    @property
    def system_prompt(self) -> str:
        return self._persona_override or SECURITY_AGENT_SYSTEM_PROMPT

    async def analyze(
        self,
        context: ParsedPRContext,
        token_budget_override: int | None = None,
    ) -> SecurityReviewResult:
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

        parsed_json, response, estimated_total = await self._invoke_deterministic_json(
            context=context,
            token_budget_override=token_budget_override,
        )

        normalized_payload = _normalize_security_payload(parsed_json)
        result = SecurityReviewResult.model_validate(normalized_payload)
        result.findings = result.sorted_findings()
        result.model_used = response.model or self._settings.llm_model
        result.deterministic_seed = self._settings.llm_seed
        result.tokens_estimated = (
            response.total_tokens if response.total_tokens > 0 else estimated_total
        )
        result.truncated = context.budget_report.truncated
        return result

    async def analyze_as_agent_result(
        self,
        context: ParsedPRContext,
        token_budget_override: int | None = None,
    ) -> AgentReviewResult:
        """Run security analysis and return the unified Iteration 2 `AgentReviewResult`."""
        sec_result = await self.analyze(
            context=context,
            token_budget_override=token_budget_override,
        )
        return sec_result.to_agent_review_result()
