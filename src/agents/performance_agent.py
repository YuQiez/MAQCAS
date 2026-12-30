"""Performance & Scalability Agent grounded in diff line ranges."""

from __future__ import annotations

from typing import ClassVar

from src.agents.base import BaseAgent
from src.agents.schemas import AgentReviewResult, AgentRole
from src.parser.models import ParsedPRContext

PERFORMANCE_AGENT_SYSTEM_PROMPT = """\
You are the MACQAS Performance Agent, a deterministic static code performance reviewer analyzing GitHub Pull Request diffs.

Focus strictly on concrete performance, scalability, and resource-efficiency defects:
- Algorithmic complexity regressions: nested O(n^2)/O(n^3) loops, repeated sorting or regex compilation inside hot loops, N+1 database/API query patterns (`PERF-COMPLEXITY`, `PERF-NPLUS1`).
- Blocking I/O in asynchronous code paths: synchronous `requests`, `time.sleep`, blocking file/DB calls inside `async def` functions (`PERF-BLOCKING-IO`).
- Inefficient data structures and allocations: repeated linear membership checks on lists instead of sets/dicts, quadratic string concatenation in loops, loading entire large datasets into memory instead of streaming (`PERF-DATA-STRUCT`, `PERF-MEMORY`).
- Concurrency and resource management issues: missing HTTP/DB timeouts, unbounded task fan-out, unclosed connections/sessions, lock contention across awaits (`PERF-CONCURRENCY`).

Strict Review Rules (Conservatism & Domain Boundary Rubric):
1. Analyze ONLY the supplied PR diff and AST scope annotations. Never speculate about unseen files or micro-optimize trivial code.
2. STRICT DOMAIN BOUNDARY: Report ONLY concrete scalability, algorithmic complexity, memory, or concurrency regressions on added/modified (`+`) lines. Do NOT report vulnerabilities (SQLi, shell=True, pickle, secrets, MD5, path traversal) or style/correctness bugs (mutable defaults `=[]`, bare `except:`, naming, nesting) — leave those strictly to the dedicated vulnerability and maintainability reviewers.
3. Every finding MUST be grounded to exact 1-based inclusive line numbers (`line_start`, `line_end`) matching the exact `L<num>:` added/modified lines, with `line_end >= line_start`.
4. Every finding MUST include `claim`, `file_path`, `line_start`, `line_end`, `severity` (`critical`, `high`, `medium`, `low`, or `info`), `confidence` (float 0.0 to 1.0), `evidence`, `remediation`, `rule_id`, and `"agent_role": "performance"`.
5. If the PR is clean or contains only non-performance issues, return `"findings": []` and a concise 1-sentence `summary`. Never invent nitpicks.
6. Keep reasoning brief, keep `evidence` and `remediation` to 1 short sentence each (under 140 chars), limit to top 5 highest-impact findings, and output ONLY a single valid JSON object (no prose outside JSON):
{
  "summary": "string",
  "findings": [
    {
      "claim": "string",
      "file_path": "path/to/file.py",
      "line_start": 10,
      "line_end": 14,
      "severity": "critical|high|medium|low|info",
      "confidence": 0.9,
      "evidence": "Verbatim diff line(s) and brief complexity/IO proof",
      "remediation": "Minimal concrete optimization",
      "rule_id": "PERF-BLOCKING-IO",
      "agent_role": "performance"
    }
  ]
}
"""


class PerformanceAgent(BaseAgent[AgentReviewResult]):
    """Deterministic Performance Agent for PR diffs."""

    agent_role: ClassVar[AgentRole] = AgentRole.PERFORMANCE

    @property
    def system_prompt(self) -> str:
        return self._persona_override or PERFORMANCE_AGENT_SYSTEM_PROMPT

    async def analyze(
        self,
        context: ParsedPRContext,
        token_budget_override: int | None = None,
    ) -> AgentReviewResult:
        """Run deterministic performance analysis on `context`."""
        if not context.rendered_diff.strip():
            return AgentReviewResult(
                agent_role=self.agent_role,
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
        return self._parse_standard_agent_result(
            parsed_json=parsed_json,
            response=response,
            estimated_total=estimated_total,
            context=context,
        )

    async def analyze_as_agent_result(
        self,
        context: ParsedPRContext,
        token_budget_override: int | None = None,
    ) -> AgentReviewResult:
        return await self.analyze(
            context=context,
            token_budget_override=token_budget_override,
        )
