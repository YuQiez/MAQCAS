"""Shared BaseAgent abstraction for deterministic, schema-validated MACQAS reviewers."""

from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from typing import Any, ClassVar, Generic, TypeVar

from src.agents.llm_client import (
    DeterministicLLMClient,
    DeterministicLLMRequest,
    DeterministicLLMResponse,
)
from src.agents.schemas import AgentFinding, AgentReviewResult, AgentRole
from src.config.settings import MACQASSettings
from src.parser.diff_parser import estimate_tokens
from src.parser.models import ParsedPRContext

CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)

TResult = TypeVar("TResult")


def extract_json_text(raw_content: str) -> str:
    """Strip optional Markdown JSON code fences before strict JSON decoding."""
    stripped = raw_content.strip()
    if stripped.startswith("```"):
        stripped = CODE_FENCE_RE.sub("", stripped).strip()
    return stripped


class BaseAgent(ABC, Generic[TResult]):
    """Abstract base class enforcing deterministic prompting, budgeting, and JSON validation."""

    agent_role: ClassVar[AgentRole]

    def __init__(
        self,
        llm_client: DeterministicLLMClient,
        settings: MACQASSettings,
    ) -> None:
        self._llm_client = llm_client
        self._settings = settings

    @property
    @abstractmethod
    def system_prompt(self) -> str:
        """Role-specific system prompt grounded in domain rules and JSON output schema."""

    def estimate_overhead_tokens(self) -> int:
        """Estimate non-diff tokens needed for this agent's system prompt, metadata, and response."""
        return estimate_tokens(self.system_prompt) + 256 + self._settings.llm_max_output_tokens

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

    async def _invoke_deterministic_json(
        self,
        context: ParsedPRContext,
        token_budget_override: int | None = None,
    ) -> tuple[dict[str, Any], DeterministicLLMResponse, int]:
        """Validate token budget, invoke deterministic LLM, and strictly parse a JSON object."""
        user_prompt = self.build_user_prompt(context)
        estimated_total = (
            estimate_tokens(self.system_prompt)
            + estimate_tokens(user_prompt)
            + self._settings.llm_max_output_tokens
        )
        effective_budget = (
            min(token_budget_override, self._settings.token_budget)
            if token_budget_override is not None
            else self._settings.token_budget
        )
        if estimated_total > effective_budget:
            raise ValueError(
                f"Estimated review tokens ({estimated_total}) exceed configured token budget "
                f"({effective_budget})."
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
            parsed_json = json.loads(extract_json_text(response.content))
        except json.JSONDecodeError as exc:
            raise ValueError(
                f"{self.__class__.__name__} received non-JSON output from LLM."
            ) from exc

        if not isinstance(parsed_json, dict):
            raise ValueError(
                f"{self.__class__.__name__} expected a JSON object from LLM, "
                f"got {type(parsed_json).__name__}."
            )

        return parsed_json, response, estimated_total

    def _parse_standard_agent_result(
        self,
        parsed_json: dict[str, Any],
        response: DeterministicLLMResponse,
        estimated_total: int,
        context: ParsedPRContext,
    ) -> AgentReviewResult:
        """Validate a standard `{summary, findings}` JSON payload into `AgentReviewResult`."""
        raw_findings = parsed_json.get("findings", [])
        if not isinstance(raw_findings, list):
            raise ValueError(
                f"{self.__class__.__name__} expected 'findings' to be a JSON list."
            )

        validated_findings: list[AgentFinding] = []
        for raw_item in raw_findings:
            if not isinstance(raw_item, dict):
                raise ValueError(
                    f"{self.__class__.__name__} expected each finding entry to be a JSON object."
                )
            normalized = dict(raw_item)
            normalized.setdefault("agent_role", self.agent_role.value)
            finding = AgentFinding.model_validate(normalized)
            if finding.agent_role != self.agent_role:
                raise ValueError(
                    f"{self.__class__.__name__} received finding with mismatched agent_role "
                    f"'{finding.agent_role.value}' (expected '{self.agent_role.value}')."
                )
            validated_findings.append(finding)

        result = AgentReviewResult(
            agent_role=self.agent_role,
            summary=str(parsed_json.get("summary") or "").strip(),
            findings=validated_findings,
            model_used=response.model or self._settings.llm_model,
            deterministic_seed=self._settings.llm_seed,
            tokens_estimated=response.total_tokens if response.total_tokens > 0 else estimated_total,
            truncated=context.budget_report.truncated,
        )
        result.findings = result.sorted_findings()
        return result

    @abstractmethod
    async def analyze(
        self,
        context: ParsedPRContext,
        token_budget_override: int | None = None,
    ) -> TResult:
        """Run deterministic analysis on `context` and return a validated result."""

    @abstractmethod
    async def analyze_as_agent_result(
        self,
        context: ParsedPRContext,
        token_budget_override: int | None = None,
    ) -> AgentReviewResult:
        """Run deterministic analysis and return the unified `AgentReviewResult` schema."""
