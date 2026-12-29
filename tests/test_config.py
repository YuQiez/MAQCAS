"""Unit tests for MACQAS Pydantic v2 configuration and strict constraints."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from src.config.settings import MACQASSettings


def test_default_settings_enforce_deterministic_and_budget_caps() -> None:
    settings = MACQASSettings(_env_file=None)
    assert settings.llm_temperature == 0.0
    assert settings.llm_do_sample is False
    assert settings.llm_seed == 42
    assert settings.token_budget == 100_000
    assert settings.max_concurrent_reviews == 50


def test_rejects_nonzero_temperature() -> None:
    with pytest.raises(ValidationError):
        MACQASSettings(_env_file=None, llm_temperature=0.2)


def test_rejects_sampling_enabled() -> None:
    with pytest.raises(ValidationError):
        MACQASSettings(_env_file=None, llm_do_sample=True)


def test_rejects_token_budget_above_100k_cap() -> None:
    with pytest.raises(ValidationError):
        MACQASSettings(_env_file=None, token_budget=100_001)


def test_rejects_concurrency_above_50_cap() -> None:
    with pytest.raises(ValidationError):
        MACQASSettings(_env_file=None, max_concurrent_reviews=51)
