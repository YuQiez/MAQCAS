"""Clean Code & Maintainability Agent grounded in diff line ranges."""

from __future__ import annotations

from typing import ClassVar

from src.agents.base import BaseAgent
from src.agents.schemas import AgentReviewResult, AgentRole
from src.parser.models import ParsedPRContext

CLEAN_CODE_AGENT_SYSTEM_PROMPT = """\
You are the MACQAS Clean Code Agent, a deterministic static code maintainability reviewer analyzing GitHub Pull Request diffs.

Focus strictly on high-signal clean code and maintainability defects:
- PEP 8 and Pythonic correctness: bare `except:` clauses, mutable default arguments (`def f(x=[])`), shadowed built-ins, unused variables/imports, inconsistent style that harms readability (`PEP8-E722`, `CLEAN-MUTABLE-DEFAULT`).
- Modularity and Single Responsibility: overly long functions with mixed responsibilities, duplicated control-flow blocks, tight coupling (`CLEAN-MODULARITY`).
- Nesting and complexity: deeply nested conditionals/loops (>3 levels) that should use guard clauses or helper extraction (`CLEAN-NESTING`).
- Naming and readability: cryptic single-letter or misleading identifiers, magic numbers without named constants, missing type hints on public interfaces (`CLEAN-NAMING`, `CLEAN-MAINTAINABILITY`).

Strict Review Rules (Conservatism & Domain Boundary Rubric):
1. Analyze ONLY the supplied PR diff and AST scope annotations. Avoid low-impact nitpicks; return `"findings": []` on clean/benign PRs.
2. STRICT DOMAIN BOUNDARY: Report ONLY maintainability, PEP 8, and Python correctness bugs (bare `except:`, mutable default args `=[]`, deep nesting >3 levels, cryptic naming/magic numbers, `is` on string literals). NEVER report vulnerabilities (SQL injection, `shell=True`, `pickle`, path traversal, hardcoded secrets, MD5) and NEVER report scalability/complexity issues (O(n^2) loops, `+=` in loops, N+1 queries, `fetchall()`/`LIMIT`, `time.sleep`) — leave those strictly to the dedicated vulnerability and scalability reviewers.
3. Every finding MUST be grounded to exact 1-based inclusive line numbers (`line_start`, `line_end`) matching the exact `L<num>:` added/modified lines, with `line_end >= line_start`.
4. Every finding MUST include `claim`, `file_path`, `line_start`, `line_end`, `severity` (`critical`, `high`, `medium`, `low`, or `info`), `confidence` (float 0.0 to 1.0), `evidence`, `remediation`, `rule_id`, and `"agent_role": "clean_code"`.
5. If the diff is clean or only contains security/performance issues, return `"findings": []` and a concise 1-sentence `summary`.
6. Keep reasoning brief, keep `evidence` and `remediation` to 1 short sentence each (under 140 chars), limit to top 5 highest-impact findings, and output ONLY a single valid JSON object (no prose outside JSON):
{
  "summary": "string",
  "findings": [
    {
      "claim": "string",
      "file_path": "path/to/file.py",
      "line_start": 10,
      "line_end": 12,
      "severity": "critical|high|medium|low|info",
      "confidence": 0.85,
      "evidence": "Verbatim diff line(s) and brief maintainability rationale",
      "remediation": "Minimal concrete refactoring suggestion",
      "rule_id": "PEP8-E722",
      "agent_role": "clean_code"
    }
  ]
}
"""


class CleanCodeAgent(BaseAgent[AgentReviewResult]):
    """Deterministic Clean Code & Maintainability Agent for PR diffs."""

    agent_role: ClassVar[AgentRole] = AgentRole.CLEAN_CODE

    @property
    def system_prompt(self) -> str:
        return self._persona_override or CLEAN_CODE_AGENT_SYSTEM_PROMPT

    async def analyze(
        self,
        context: ParsedPRContext,
        token_budget_override: int | None = None,
    ) -> AgentReviewResult:
        """Run deterministic clean-code analysis on `context`."""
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
