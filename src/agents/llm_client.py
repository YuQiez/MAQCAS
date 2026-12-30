"""Deterministic LLM adapter supporting OpenAI-compatible cloud APIs and local Ollama endpoints."""

from __future__ import annotations

import logging
from typing import Any, Literal, Protocol, runtime_checkable

import httpx
from pydantic import BaseModel, Field, field_validator

logger = logging.getLogger(__name__)


class _EmptyLLMContentError(ValueError):
    """Internal marker raised when a reasoning model exhausts max_tokens leaving content empty."""

    def __init__(self, message: str, finish_reason: str = "") -> None:
        super().__init__(message)
        self.finish_reason = finish_reason


class DeterministicLLMRequest(BaseModel):
    """Validated request parameters enforcing deterministic inference."""

    system_prompt: str = Field(..., min_length=1)
    user_prompt: str = Field(..., min_length=1)
    model: str = Field(..., min_length=1)
    temperature: float = Field(default=0.0, ge=0.0, le=0.0)
    top_p: float = Field(default=1.0, ge=0.0, le=1.0)
    do_sample: bool = Field(default=False)
    seed: int = Field(default=42, ge=0)
    max_output_tokens: int = Field(default=4096, ge=256, le=32_768)

    @field_validator("do_sample")
    @classmethod
    def _reject_sampling(cls, value: bool) -> bool:
        if value:
            raise ValueError("Sampling must remain disabled (do_sample=False).")
        return value


class DeterministicLLMResponse(BaseModel):
    """Structured response wrapper from a deterministic LLM call."""

    content: str
    model: str
    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    finish_reason: str = Field(default="")


@runtime_checkable
class DeterministicLLMClient(Protocol):
    """Injectable protocol for deterministic JSON completions."""

    async def complete_json(self, request: DeterministicLLMRequest) -> DeterministicLLMResponse:
        """Execute a deterministic JSON completion request."""
        ...

    async def close(self) -> None:
        """Release underlying HTTP resources."""
        ...


class CommercialLLMClient:
    """Async HTTPX adapter for OpenAI-compatible cloud APIs and local Ollama endpoints."""

    def __init__(
        self,
        api_key: str = "",
        api_base_url: str = "https://api.openai.com/v1",
        timeout_seconds: float = 60.0,
        http_client: httpx.AsyncClient | None = None,
        provider: Literal["openai_compatible", "ollama"] = "openai_compatible",
    ) -> None:
        self._api_base_url = api_base_url.rstrip("/")
        self._provider = provider
        self._owns_client = http_client is None
        headers = {
            "Content-Type": "application/json",
        }
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        self._client = http_client or httpx.AsyncClient(
            base_url=self._api_base_url,
            headers=headers,
            timeout=httpx.Timeout(timeout_seconds),
        )

    @property
    def provider(self) -> Literal["openai_compatible", "ollama"]:
        return self._provider

    def build_payload(self, request: DeterministicLLMRequest) -> dict[str, Any]:
        """Construct a strictly deterministic request payload for cloud APIs or Ollama."""
        if request.temperature != 0.0 or request.do_sample:
            raise ValueError("CommercialLLMClient requires temperature=0.0 and do_sample=False.")

        messages = [
            {"role": "system", "content": request.system_prompt},
            {"role": "user", "content": request.user_prompt},
        ]

        if self._provider == "ollama":
            return {
                "model": request.model,
                "stream": False,
                "format": "json",
                "messages": messages,
                "options": {
                    "temperature": 0.0,
                    "top_p": request.top_p,
                    "seed": request.seed,
                    "num_predict": request.max_output_tokens,
                },
            }

        return {
            "model": request.model,
            "temperature": 0.0,
            "top_p": request.top_p,
            "seed": request.seed,
            "max_tokens": request.max_output_tokens,
            "response_format": {"type": "json_object"},
            "messages": messages,
        }

    async def complete_json(self, request: DeterministicLLMRequest) -> DeterministicLLMResponse:
        endpoint = "/api/chat" if self._provider == "ollama" else "/chat/completions"
        try:
            res = await self._send_once(endpoint, request)
        except _EmptyLLMContentError as exc:
            # Reasoning models (e.g. qwen3.5) can exhaust max_tokens inside reasoning_content,
            # leaving message.content empty. Retry once deterministically (CR_03: temp=0, same seed)
            # with a larger output cap and explicit concise-JSON instruction.
            bumped_tokens = min(max(request.max_output_tokens * 2, 3072), 4096)
            logger.warning(
                "LLM returned empty content (finish_reason=%r, model=%s); retrying once "
                "deterministically with max_output_tokens=%d.",
                exc.finish_reason,
                request.model,
                bumped_tokens,
            )
            retry_req = request.model_copy(
                update={
                    "max_output_tokens": bumped_tokens,
                    "user_prompt": (
                        f"{request.user_prompt}\n\n"
                        "IMPORTANT: Keep internal reasoning very brief (under 150 words) "
                        "and output ONLY the single compact JSON object immediately."
                    ),
                }
            )
            return await self._send_once(endpoint, retry_req)

        # If a response was truncated mid-JSON (finish_reason == "length" without closing brace),
        # retry once deterministically with expanded max_output_tokens before falling back to repair.
        if res.finish_reason == "length" and not res.content.rstrip().endswith("}"):
            bumped_tokens = min(max(request.max_output_tokens * 2, 3072), 4096)
            if bumped_tokens > request.max_output_tokens:
                logger.warning(
                    "LLM output truncated at max_tokens=%d (model=%s); retrying once "
                    "deterministically with max_output_tokens=%d.",
                    request.max_output_tokens,
                    request.model,
                    bumped_tokens,
                )
                retry_req = request.model_copy(
                    update={
                        "max_output_tokens": bumped_tokens,
                        "user_prompt": (
                            f"{request.user_prompt}\n\n"
                            "IMPORTANT: Keep rationale concise and return the complete valid JSON object."
                        ),
                    }
                )
                try:
                    return await self._send_once(endpoint, retry_req)
                except _EmptyLLMContentError:
                    return res
        return res

    async def _send_once(
        self,
        endpoint: str,
        request: DeterministicLLMRequest,
    ) -> DeterministicLLMResponse:
        payload = self.build_payload(request)
        response = await self._client.post(endpoint, json=payload)
        response.raise_for_status()
        data = response.json()

        if self._provider == "ollama":
            return self._parse_ollama_response(data, request.model)
        return self._parse_openai_response(data, request.model)

    @staticmethod
    def _extract_json_from_reasoning(reasoning: object) -> str | None:
        """If a reasoning model placed its JSON object inside reasoning_content, salvage it."""
        if not isinstance(reasoning, str) or "{" not in reasoning:
            return None
        start = reasoning.find("{")
        end = reasoning.rfind("}")
        if start != -1 and end > start:
            candidate = reasoning[start : end + 1].strip()
            if '"findings"' in candidate or '"responses"' in candidate or '"verdict"' in candidate:
                return candidate
        return None

    @staticmethod
    def _parse_openai_response(
        data: dict[str, Any],
        default_model: str,
    ) -> DeterministicLLMResponse:
        choices = data.get("choices") or []
        if not choices or not isinstance(choices[0], dict):
            raise ValueError("LLM response contained no choices.")
        finish_reason = str(choices[0].get("finish_reason") or "")
        message = choices[0].get("message") or {}
        content = message.get("content")
        if not isinstance(content, str) or not content.strip():
            salvaged = CommercialLLMClient._extract_json_from_reasoning(
                message.get("reasoning_content") or message.get("thinking")
            )
            if salvaged:
                content = salvaged
            else:
                raise _EmptyLLMContentError(
                    "LLM response choice contained empty content.",
                    finish_reason=finish_reason,
                )

        usage = data.get("usage") or {}
        return DeterministicLLMResponse(
            content=content,
            model=str(data.get("model") or default_model),
            prompt_tokens=int(usage.get("prompt_tokens", 0) or 0),
            completion_tokens=int(usage.get("completion_tokens", 0) or 0),
            total_tokens=int(usage.get("total_tokens", 0) or 0),
            finish_reason=finish_reason,
        )

    @staticmethod
    def _parse_ollama_response(
        data: dict[str, Any],
        default_model: str,
    ) -> DeterministicLLMResponse:
        message = data.get("message") or {}
        finish_reason = str(data.get("done_reason") or "")
        content = message.get("content")
        if not isinstance(content, str) or not content.strip():
            salvaged = CommercialLLMClient._extract_json_from_reasoning(
                message.get("thinking") or message.get("reasoning_content")
            )
            if salvaged:
                content = salvaged
            else:
                raise _EmptyLLMContentError(
                    "Ollama LLM response contained empty message content.",
                    finish_reason=finish_reason,
                )

        prompt_tokens = int(data.get("prompt_eval_count", 0) or 0)
        completion_tokens = int(data.get("eval_count", 0) or 0)
        return DeterministicLLMResponse(
            content=content,
            model=str(data.get("model") or default_model),
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
            finish_reason=finish_reason,
        )

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()
