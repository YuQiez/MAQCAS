"""In-memory live review progress tracker for real-time debate stage & message streaming."""

from __future__ import annotations

import threading
import time
from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field

from src.consensus.audit import scrub_diff_and_pii


class ReviewStage(str, Enum):
    """Ordered pipeline stages reported to the live dashboard progress bar."""

    QUEUED = "queued"
    PARSING_DIFF = "parsing_diff"
    ROUND_1_ANALYSIS = "round_1_analysis"
    ROUND_2_CROSS_EXAM = "round_2_cross_exam"
    ROUND_3_CROSS_EXAM = "round_3_cross_exam"
    CONSENSUS_VOTING = "consensus_voting"
    META_ARBITRATION = "meta_arbitration"
    POSTING_COMMENTS = "posting_comments"
    COMPLETED = "completed"
    FAILED = "failed"


STAGE_PROGRESS_META: dict[ReviewStage, tuple[int, int]] = {
    # (step_index 0..5, percentage 0..100)
    ReviewStage.QUEUED: (0, 5),
    ReviewStage.PARSING_DIFF: (1, 18),
    ReviewStage.ROUND_1_ANALYSIS: (2, 40),
    ReviewStage.ROUND_2_CROSS_EXAM: (3, 62),
    ReviewStage.ROUND_3_CROSS_EXAM: (3, 74),
    ReviewStage.CONSENSUS_VOTING: (4, 84),
    ReviewStage.META_ARBITRATION: (4, 90),
    ReviewStage.POSTING_COMMENTS: (4, 95),
    ReviewStage.COMPLETED: (5, 100),
    ReviewStage.FAILED: (5, 100),
}


class ProgressEvent(BaseModel):
    """Single scrubbed, timestamped live progress or partial debate message."""

    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    stage: ReviewStage
    speaker: str = Field(default="orchestrator")
    event_type: str = Field(default="stage_change")
    message: str
    metadata: dict[str, Any] = Field(default_factory=dict)


class ReviewProgressSnapshot(BaseModel):
    """Live progress payload returned by /api/v1/reviews/{review_id}/progress."""

    review_id: str
    repo_full_name: str
    pr_number: int
    stage: ReviewStage
    step_index: int = Field(default=0, ge=0, le=5)
    percentage: int = Field(default=0, ge=0, le=100)
    active_agents: list[str] = Field(default_factory=list)
    started_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    elapsed_seconds: float = Field(default=0.0, ge=0.0)
    events: list[ProgressEvent] = Field(default_factory=list)
    audit_id: str | None = None
    error: str | None = None


class _TrackedReview:
    __slots__ = ("snapshot", "started_monotonic")

    def __init__(self, snapshot: ReviewProgressSnapshot) -> None:
        self.snapshot = snapshot
        self.started_monotonic = time.monotonic()


class ReviewProgressStore:
    """Thread-safe in-memory store tracking live review progress and partial debate events."""

    def __init__(self, max_entries: int = 200) -> None:
        self._max_entries = max_entries
        self._lock = threading.RLock()
        self._by_review_id: dict[str, _TrackedReview] = {}
        self._latest_by_pr: dict[tuple[str, int], str] = {}

    def create(
        self,
        review_id: str,
        repo_full_name: str,
        pr_number: int,
        message: str = "Review queued for MACQAS multi-agent pipeline.",
    ) -> ReviewProgressSnapshot:
        now = datetime.now(timezone.utc)
        step_index, pct = STAGE_PROGRESS_META[ReviewStage.QUEUED]
        snapshot = ReviewProgressSnapshot(
            review_id=review_id,
            repo_full_name=repo_full_name,
            pr_number=pr_number,
            stage=ReviewStage.QUEUED,
            step_index=step_index,
            percentage=pct,
            active_agents=[],
            started_at=now,
            updated_at=now,
            elapsed_seconds=0.0,
            events=[
                ProgressEvent(
                    timestamp=now,
                    stage=ReviewStage.QUEUED,
                    speaker="orchestrator",
                    event_type="stage_change",
                    message=scrub_diff_and_pii(message),
                )
            ],
        )
        with self._lock:
            if len(self._by_review_id) >= self._max_entries:
                oldest_id = next(iter(self._by_review_id))
                self._by_review_id.pop(oldest_id, None)
            self._by_review_id[review_id] = _TrackedReview(snapshot)
            self._latest_by_pr[(repo_full_name.lower(), pr_number)] = review_id
        return snapshot.model_copy(deep=True)

    def set_stage(
        self,
        review_id: str,
        stage: ReviewStage,
        message: str,
        active_agents: list[str] | None = None,
        audit_id: str | None = None,
        error: str | None = None,
    ) -> ReviewProgressSnapshot | None:
        with self._lock:
            tracked = self._by_review_id.get(review_id)
            if tracked is None:
                return None
            now = datetime.now(timezone.utc)
            step_index, pct = STAGE_PROGRESS_META[stage]
            snap = tracked.snapshot
            snap.stage = stage
            snap.step_index = step_index
            snap.percentage = pct
            if active_agents is not None:
                snap.active_agents = list(active_agents)
            if audit_id is not None:
                snap.audit_id = audit_id
            if error is not None:
                snap.error = scrub_diff_and_pii(error, max_length=320)
            snap.updated_at = now
            snap.elapsed_seconds = round(max(0.0, time.monotonic() - tracked.started_monotonic), 2)
            snap.events.append(
                ProgressEvent(
                    timestamp=now,
                    stage=stage,
                    speaker="orchestrator",
                    event_type="error" if stage == ReviewStage.FAILED else "stage_change",
                    message=scrub_diff_and_pii(message, max_length=320),
                )
            )
            return snap.model_copy(deep=True)

    def add_event(
        self,
        review_id: str,
        *,
        stage: ReviewStage,
        speaker: str,
        event_type: str,
        message: str,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        with self._lock:
            tracked = self._by_review_id.get(review_id)
            if tracked is None:
                return
            now = datetime.now(timezone.utc)
            snap = tracked.snapshot
            snap.updated_at = now
            snap.elapsed_seconds = round(max(0.0, time.monotonic() - tracked.started_monotonic), 2)
            snap.events.append(
                ProgressEvent(
                    timestamp=now,
                    stage=stage,
                    speaker=speaker,
                    event_type=event_type,
                    message=scrub_diff_and_pii(message, max_length=320),
                    metadata=metadata or {},
                )
            )

    def get(self, review_id: str) -> ReviewProgressSnapshot | None:
        with self._lock:
            tracked = self._by_review_id.get(review_id)
            if tracked is None:
                return None
            snap = tracked.snapshot.model_copy(deep=True)
            if snap.stage not in (ReviewStage.COMPLETED, ReviewStage.FAILED):
                snap.elapsed_seconds = round(
                    max(0.0, time.monotonic() - tracked.started_monotonic),
                    2,
                )
            return snap

    def get_latest_for_pr(self, repo_full_name: str, pr_number: int) -> ReviewProgressSnapshot | None:
        with self._lock:
            review_id = self._latest_by_pr.get((repo_full_name.lower(), pr_number))
            if review_id is None:
                return None
            return self.get(review_id)
