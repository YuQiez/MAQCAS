"""Shared BaseAgent abstraction for deterministic, schema-validated MACQAS reviewers."""

from __future__ import annotations

import json
import logging
import re
from abc import ABC, abstractmethod
from typing import Any, ClassVar, Generic, TypeVar

from src.agents.llm_client import (
    DeterministicLLMClient,
    DeterministicLLMRequest,
    DeterministicLLMResponse,
)
from src.agents.schemas import (
    AgentFinding,
    AgentReviewResult,
    AgentRole,
    CrossExamResponseItem,
    coerce_text_field,
)
from src.config.settings import MACQASSettings
from src.parser.diff_parser import estimate_tokens
from src.parser.models import ParsedPRContext

logger = logging.getLogger(__name__)

CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)
FENCED_BLOCK_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL | re.IGNORECASE)
THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
TRAILING_COMMA_RE = re.compile(r",\s*([}\]])")

TResult = TypeVar("TResult")


def _repair_truncated_json_object(text: str) -> dict[str, Any] | None:
    """Attempt to recover a valid JSON object truncated mid-generation at max_tokens."""
    brace_idx = text.find("{")
    if brace_idx == -1:
        return None
    fragment = text[brace_idx:].strip()
    if not fragment:
        return None

    # Walk the fragment tracking string state and open delimiters so we can cleanly close them.
    in_string = False
    escaped = False
    stack: list[str] = []
    for ch in fragment:
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch in "{[":
            stack.append("}" if ch == "{" else "]")
        elif ch in "}]" and stack and stack[-1] == ch:
            stack.pop()

    # Strategy 1: Close an open string + close all open delimiters directly.
    attempts: list[str] = []
    closed_fragment = fragment
    if in_string:
        if escaped:
            closed_fragment = closed_fragment[:-1]
        closed_fragment += '"'
    # Strip trailing dangling colon / comma / incomplete key-value token before closing.
    trimmed = re.sub(r'[:,]\s*$', "", closed_fragment)
    trimmed_no_dangling_key = re.sub(r',\s*"[^"]*"\s*:\s*$', "", trimmed)
    trimmed_no_key_only = re.sub(r',\s*"[^"]*"\s*$', "", trimmed_no_dangling_key)
    closing = "".join(reversed(stack))
    for base in (closed_fragment, trimmed, trimmed_no_dangling_key, trimmed_no_key_only):
        attempts.append(TRAILING_COMMA_RE.sub(r"\1", base + closing))

    # Strategy 2: Roll back to earlier complete `}` boundaries inside a truncated list.
    last_obj_end = fragment.rfind("}")
    rollback_checks = 0
    while last_obj_end > 0 and rollback_checks < 12:
        prefix = fragment[: last_obj_end + 1]
        # Recompute remaining open stack for this prefix
        p_in_str = False
        p_esc = False
        p_stack: list[str] = []
        for ch in prefix:
            if p_in_str:
                if p_esc:
                    p_esc = False
                elif ch == "\\":
                    p_esc = True
                elif ch == '"':
                    p_in_str = False
                continue
            if ch == '"':
                p_in_str = True
            elif ch in "{[":
                p_stack.append("}" if ch == "{" else "]")
            elif ch in "}]" and p_stack and p_stack[-1] == ch:
                p_stack.pop()
        if not p_in_str:
            candidate = TRAILING_COMMA_RE.sub(r"\1", prefix + "".join(reversed(p_stack)))
            attempts.append(candidate)
            rollback_checks += 1
        last_obj_end = fragment.rfind("}", 0, last_obj_end)

    for candidate in attempts:
        try:
            obj = json.loads(candidate, strict=False)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            continue
    return None


def _try_parse_json_object(text: str) -> dict[str, Any] | None:
    """Attempt strict JSON object parsing with recovery for trailing commas and truncated JSON."""
    if not text or "{" not in text:
        return None
    candidates = [text, TRAILING_COMMA_RE.sub(r"\1", text)]
    decoder = json.JSONDecoder(strict=False)
    for candidate in candidates:
        try:
            obj = json.loads(candidate, strict=False)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            pass
        brace_idx = candidate.find("{")
        if brace_idx != -1:
            try:
                obj, _ = decoder.raw_decode(candidate, brace_idx)
                if isinstance(obj, dict):
                    return obj
            except json.JSONDecodeError:
                pass
    repaired = _repair_truncated_json_object(text)
    if repaired is not None:
        logger.warning(
            "Recovered truncated JSON object from LLM output (original len=%d, keys=%s).",
            len(text),
            list(repaired.keys()),
        )
    return repaired


def extract_json_text(raw_content: str) -> str:
    """Extract a JSON object from raw LLM output (handles <think> tags, fences, and prose wrappers)."""
    stripped = THINK_BLOCK_RE.sub("", raw_content).strip()
    if stripped.startswith("```"):
        stripped = CODE_FENCE_RE.sub("", stripped).strip()
        return stripped

    fenced_match = FENCED_BLOCK_RE.search(stripped)
    if fenced_match:
        return fenced_match.group(1).strip()

    if stripped.startswith("{"):
        return stripped

    # Handle models that prepend brief prose before a valid JSON object.
    brace_idx = stripped.find("{")
    if brace_idx != -1:
        decoder = json.JSONDecoder()
        try:
            obj, end_idx = decoder.raw_decode(stripped, brace_idx)
            if isinstance(obj, dict):
                return stripped[brace_idx:end_idx]
        except json.JSONDecodeError:
            pass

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
        self._persona_override: str | None = None

    def set_persona(self, prompt: str | None) -> None:
        """Apply a runtime persona prompt override (or reset to static default when None)."""
        self._persona_override = prompt.strip() if prompt and prompt.strip() else None

    @property
    @abstractmethod
    def system_prompt(self) -> str:
        """Role-specific system prompt grounded in domain rules and JSON output schema."""

    def estimate_overhead_tokens(self) -> int:
        """Estimate non-diff tokens needed for this agent's system prompt, metadata, and response."""
        return estimate_tokens(self.system_prompt) + 256 + self._settings.llm_max_output_tokens

    def _schema_reminder(self) -> str:
        """Compact tail reminder so large diffs never push schema instructions out of attention."""
        role_label = self.agent_role.value.replace("_", " ").title()
        if self.agent_role == AgentRole.SECURITY:
            skeleton = (
                '{"summary": "<1-sentence overview>", "findings": [{"finding": "...", '
                '"file": "path/to/file.py", "line_range": {"start": 10, "end": 12}, '
                '"severity": "critical|high|medium|low|info", "confidence": 0.9, '
                '"cwe_id": "CWE-89", "owasp_category": "A03:2021-Injection", '
                '"evidence": "...", "remediation": "..."}]}'
            )
        else:
            skeleton = (
                '{"summary": "<1-sentence overview>", "findings": [{"claim": "...", '
                '"file_path": "path/to/file.py", "line_start": 10, "line_end": 12, '
                '"severity": "critical|high|medium|low|info", "confidence": 0.9, '
                '"evidence": "...", "remediation": "...", "rule_id": "..."}]}'
            )
        return (
            f"IMPORTANT ({role_label} Agent): Do NOT echo, transcribe, or convert code/data structures "
            "from the diff into JSON. Keep reasoning brief (1-2 sentences max per claim) and return ONLY "
            'a single compact valid JSON object matching this exact schema (use "findings": [] if clean):\n'
            f"{skeleton}"
        )

    def build_user_prompt(self, context: ParsedPRContext) -> str:
        """Assemble the deterministic user prompt from normalized PR diff and optional repo profile."""
        truncation_notice = (
            "YES (diff was deterministically truncated to respect the token budget cap)"
            if context.budget_report.truncated
            else "NO"
        )
        repo_profile_block = (
            f"Repository Context Profile:\n{context.repo_context_summary}\n\n"
            if context.repo_context_summary.strip()
            else ""
        )
        return (
            f"Repository: {context.repo_full_name}\n"
            f"Pull Request: #{context.pr_number}\n"
            f"Head SHA: {context.head_sha}\n"
            f"Files Included: {len(context.budget_report.included_files)}\n"
            f"Files Omitted: {len(context.budget_report.omitted_files)}\n"
            f"Budget Truncated: {truncation_notice}\n\n"
            f"{repo_profile_block}"
            "Normalized Diff (cite exact L<num>: added/modified lines only):\n"
            f"{context.rendered_diff or '[No reviewable text diff in this pull request]'}\n\n"
            f"{self._schema_reminder()}"
        )

    @staticmethod
    def _compact_prompt_for_retry(
        user_prompt: str,
        expected_keys: tuple[str, ...],
        max_chars: int = 8_000,
    ) -> str:
        """Trim oversized prompts on deterministic retry so local models retain system instructions."""
        trimmed = user_prompt
        if len(trimmed) > max_chars:
            head_len = max_chars - 1_200
            trimmed = (
                trimmed[:head_len]
                + "\n... [DIFF COMPACTED ON RETRY TO PRESERVE MODEL CONTEXT WINDOW] ...\n"
                + trimmed[-1_000:]
            )
        keys_str = ", ".join(f'"{k}"' for k in expected_keys)
        return (
            f"{trimmed}\n\n"
            "STRICT FORMAT CORRECTION: Your previous response was non-JSON or echoed diff content "
            "instead of the review schema. Do NOT copy code/data templates from the diff. "
            f"Return ONLY one compact valid JSON object with top-level keys {keys_str} "
            "(use an empty list if no concrete defects exist)."
        )

    async def _invoke_deterministic_prompt(
        self,
        system_prompt: str,
        user_prompt: str,
        token_budget_override: int | None = None,
        max_output_tokens_override: int | None = None,
        expected_keys: tuple[str, ...] = ("summary", "findings"),
    ) -> tuple[dict[str, Any], DeterministicLLMResponse, int]:
        """Validate token budget, invoke deterministic LLM, and strictly parse a JSON object."""
        max_out = (
            min(max_output_tokens_override, self._settings.llm_max_output_tokens)
            if max_output_tokens_override is not None
            else self._settings.llm_max_output_tokens
        )
        estimated_total = (
            estimate_tokens(system_prompt)
            + estimate_tokens(user_prompt)
            + max_out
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
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            model=self._settings.llm_model,
            temperature=self._settings.llm_temperature,
            top_p=self._settings.llm_top_p,
            do_sample=self._settings.llm_do_sample,
            seed=self._settings.llm_seed,
            max_output_tokens=max_out,
        )
        response = await self._llm_client.complete_json(request)

        extracted = extract_json_text(response.content)
        parsed_json = _try_parse_json_object(extracted)
        off_schema = (
            parsed_json is not None
            and bool(expected_keys)
            and not any(k in parsed_json for k in expected_keys)
        )

        # Deterministic single-retry recovery (CR_03: temperature=0, same seed) when a local
        # model returns truncated/non-JSON output or echoes diff structures instead of the schema.
        if parsed_json is None or off_schema:
            preview = response.content[:180].replace("\n", " ")
            logger.warning(
                "%s received %s LLM output (len=%d, preview=%r); retrying once deterministically with compacted prompt.",
                self.__class__.__name__,
                "off-schema" if off_schema else "non-JSON",
                len(response.content),
                preview,
            )
            retry_prompt = self._compact_prompt_for_retry(
                user_prompt=user_prompt,
                expected_keys=expected_keys,
            )
            retry_est = estimate_tokens(system_prompt) + estimate_tokens(retry_prompt) + max_out
            if retry_est <= effective_budget:
                retry_req = request.model_copy(update={"user_prompt": retry_prompt})
                retry_response = await self._llm_client.complete_json(retry_req)
                retry_extracted = extract_json_text(retry_response.content)
                retry_parsed = _try_parse_json_object(retry_extracted)
                retry_off_schema = (
                    retry_parsed is not None
                    and bool(expected_keys)
                    and not any(k in retry_parsed for k in expected_keys)
                )
                if retry_parsed is not None and not retry_off_schema:
                    return retry_parsed, retry_response, retry_est
                response = retry_response
                parsed_json = retry_parsed
                off_schema = retry_off_schema

        if parsed_json is None:
            preview = response.content[:180].replace("\n", " ")
            logger.warning(
                "%s received non-JSON LLM output (len=%d, preview=%r)",
                self.__class__.__name__,
                len(response.content),
                preview,
            )
            raise ValueError(
                f"{self.__class__.__name__} received non-JSON output from LLM "
                f"(len={len(response.content)}, preview={preview!r})."
            )

        if off_schema:
            preview = response.content[:180].replace("\n", " ")
            raise ValueError(
                f"{self.__class__.__name__} received off-schema JSON output from LLM "
                f"(keys={list(parsed_json.keys())[:6]}, preview={preview!r})."
            )

        if not isinstance(parsed_json, dict):
            raise ValueError(
                f"{self.__class__.__name__} expected a JSON object from LLM, "
                f"got {type(parsed_json).__name__}."
            )

        return parsed_json, response, estimated_total

    async def _invoke_deterministic_json(
        self,
        context: ParsedPRContext,
        token_budget_override: int | None = None,
    ) -> tuple[dict[str, Any], DeterministicLLMResponse, int]:
        """Validate token budget, invoke deterministic LLM on diff context, and parse JSON."""
        user_prompt = self.build_user_prompt(context)
        return await self._invoke_deterministic_prompt(
            system_prompt=self.system_prompt,
            user_prompt=user_prompt,
            token_budget_override=token_budget_override,
        )

    def build_cross_exam_system_prompt(self) -> str:
        """Deterministic cross-examination prompt for Round 2+ peer review."""
        return (
            f"You are the MACQAS {self.agent_role.value.replace('_', ' ').title()} Agent "
            "participating in a structured multi-agent cross-examination round.\n"
            "Review peer claims strictly against the supplied PR diff.\n"
            "For each peer claim, issue a stance (`corroborate`, `rebut`, `refine`, or `abstain`), "
            "your `adjusted_confidence` (0.0 to 1.0), concise 1-sentence `rationale` (max 15 words), "
            "and optional `counter_evidence` referencing the exact `claim_id`.\n"
            "Rules:\n"
            "- Challenge and `rebut` weak, speculative, out-of-domain duplicate, or Low-severity style nitpicks (set `adjusted_confidence` below 0.5 so consensus discards them).\n"
            "- `corroborate` concrete, diff-grounded defects backed by the added lines.\n"
            "- Use `abstain` only if a concrete claim is outside your domain and you have no evidence to challenge it.\n"
            "- Keep `new_claims` empty unless you found a critical, previously unraised defect.\n"
            "Output ONLY compact valid JSON matching:\n"
            '{"responses": [{"claim_id": "claim-1", "stance": "corroborate|rebut|refine|abstain", '
            '"adjusted_confidence": 0.9, "rationale": "short 1-sentence rationale", "counter_evidence": ""}], '
            '"new_claims": []}'
        )

    def build_cross_exam_user_prompt(
        self,
        context: ParsedPRContext,
        peer_claims: list[AgentFinding],
        round_number: int,
    ) -> str:
        """Format peer claims and normalized diff context for Round 2+ cross-examination."""
        serialized_claims = [
            {
                "claim_id": claim.claim_id,
                "agent_role": claim.agent_role.value,
                "file_path": claim.file_path,
                "line_start": claim.line_start,
                "line_end": claim.line_end,
                "severity": claim.severity.value,
                "confidence": claim.confidence,
                "claim": claim.claim,
                "evidence": claim.evidence,
            }
            for claim in peer_claims
        ]
        return (
            f"Cross-Examination Round: {round_number}\n"
            f"Your Role: {self.agent_role.value}\n"
            f"Repository: {context.repo_full_name} PR #{context.pr_number} ({context.head_sha[:7]})\n\n"
            "Peer Claims to Cross-Examine:\n"
            f"{json.dumps(serialized_claims, indent=2)}\n\n"
            "Normalized Diff:\n"
            f"{context.rendered_diff}\n\n"
            "IMPORTANT: Do NOT echo diff code. Output ONLY one compact valid JSON object with keys "
            '{"responses": [{"claim_id": "...", "stance": "corroborate|rebut|refine|abstain", '
            '"adjusted_confidence": 0.9, "rationale": "...", "counter_evidence": ""}], "new_claims": []}.'
        )

    async def cross_examine(
        self,
        context: ParsedPRContext,
        peer_claims: list[AgentFinding],
        round_number: int,
        token_budget_override: int | None = None,
    ) -> tuple[list[CrossExamResponseItem], list[AgentFinding], int]:
        """Execute Round 2+ cross-examination against peer claims and return validated responses."""
        if not peer_claims or not context.rendered_diff.strip():
            return [], [], 0

        system_prompt = self.build_cross_exam_system_prompt()
        user_prompt = self.build_cross_exam_user_prompt(
            context=context,
            peer_claims=peer_claims,
            round_number=round_number,
        )
        parsed_json, response, estimated_total = await self._invoke_deterministic_prompt(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            token_budget_override=token_budget_override,
            max_output_tokens_override=1024,
            expected_keys=("responses", "new_claims"),
        )

        valid_claim_ids = {claim.claim_id for claim in peer_claims if claim.claim_id}
        raw_responses = parsed_json.get("responses", [])
        if not isinstance(raw_responses, list):
            raise ValueError(
                f"{self.__class__.__name__} expected 'responses' to be a JSON list."
            )

        validated_responses: list[CrossExamResponseItem] = []
        for raw_item in raw_responses:
            if not isinstance(raw_item, dict):
                raise ValueError(
                    f"{self.__class__.__name__} expected each cross-exam response to be an object."
                )
            entry = dict(raw_item)
            if "claim_id" not in entry and "target_claim_id" in entry:
                entry["claim_id"] = entry["target_claim_id"]
            if "adjusted_confidence" not in entry and "confidence" in entry:
                entry["adjusted_confidence"] = entry["confidence"]
            if "rationale" not in entry:
                entry["rationale"] = entry.get("argument") or entry.get("reason") or "Peer review response."
            entry.setdefault("reviewer_role", self.agent_role.value)
            try:
                item = CrossExamResponseItem.model_validate(entry)
            except Exception as exc:
                logger.warning(
                    "%s skipping malformed cross-exam entry %r: %s",
                    self.__class__.__name__,
                    entry,
                    exc,
                )
                continue
            if valid_claim_ids and item.claim_id not in valid_claim_ids:
                continue
            validated_responses.append(item)

        raw_new_claims = parsed_json.get("new_claims", [])
        if not isinstance(raw_new_claims, list):
            raise ValueError(
                f"{self.__class__.__name__} expected 'new_claims' to be a JSON list."
            )

        validated_new_claims: list[AgentFinding] = []
        for raw_claim in raw_new_claims:
            if not isinstance(raw_claim, dict):
                raise ValueError(
                    f"{self.__class__.__name__} expected each new_claim entry to be an object."
                )
            entry = self._normalize_finding_aliases(raw_claim)
            entry.setdefault("agent_role", self.agent_role.value)
            try:
                validated_new_claims.append(AgentFinding.model_validate(entry))
            except Exception as exc:
                logger.warning(
                    "%s skipping malformed new_claim entry %r: %s",
                    self.__class__.__name__,
                    entry,
                    exc,
                )

        tokens_used = response.total_tokens if response.total_tokens > 0 else estimated_total
        return validated_responses, validated_new_claims, tokens_used

    def _normalize_finding_aliases(self, raw_item: dict[str, Any]) -> dict[str, Any]:
        """Accept common LLM key aliases (finding/message/file/line_range/start_line/line)."""
        normalized = dict(raw_item)
        if "claim" not in normalized:
            for alias in ("finding", "message", "title", "issue", "description"):
                if normalized.get(alias):
                    normalized["claim"] = normalized[alias]
                    break
        if "file_path" not in normalized:
            for alias in ("file", "filename", "path"):
                if normalized.get(alias):
                    normalized["file_path"] = normalized[alias]
                    break
        line_range = normalized.get("line_range")
        if isinstance(line_range, dict):
            normalized.setdefault("line_start", line_range.get("start"))
            normalized.setdefault("line_end", line_range.get("end", line_range.get("start")))
        if "line_start" not in normalized:
            for alias in ("start_line", "line", "line_number"):
                if normalized.get(alias) is not None:
                    normalized["line_start"] = normalized[alias]
                    break
        if "line_end" not in normalized:
            if normalized.get("end_line") is not None:
                normalized["line_end"] = normalized["end_line"]
            elif normalized.get("line_start") is not None:
                normalized["line_end"] = normalized["line_start"]
        if not normalized.get("evidence") and normalized.get("claim"):
            normalized["evidence"] = normalized["claim"]
        return normalized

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
            normalized = self._normalize_finding_aliases(raw_item)
            normalized.setdefault("agent_role", self.agent_role.value)
            finding = AgentFinding.model_validate(normalized)
            if finding.agent_role != self.agent_role:
                raise ValueError(
                    f"{self.__class__.__name__} received finding with mismatched agent_role "
                    f"'{finding.agent_role.value}' (expected '{self.agent_role.value}')."
                )
            validated_findings.append(finding)

        default_summary = f"{self.agent_role.value.replace('_', ' ').title()} review completed."
        result = AgentReviewResult(
            agent_role=self.agent_role,
            summary=coerce_text_field(parsed_json.get("summary"), default=default_summary),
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
