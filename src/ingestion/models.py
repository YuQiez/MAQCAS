"""Pydantic v2 models for GitHub Pull Request webhooks and queued review jobs."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

SUPPORTED_PR_ACTIONS: frozenset[str] = frozenset({"opened", "synchronize", "reopened"})


class PullRequestGitRef(BaseModel):
    """Git ref metadata for PR head or base commit."""

    model_config = ConfigDict(extra="ignore")

    sha: str = Field(..., min_length=7)
    ref: str = Field(default="")


class PullRequestPayload(BaseModel):
    """Subset of GitHub's `pull_request` webhook object required for reviews."""

    model_config = ConfigDict(extra="ignore")

    number: int = Field(..., gt=0)
    title: str = Field(default="")
    html_url: str = Field(default="")
    head: PullRequestGitRef
    base: PullRequestGitRef


class RepositoryPayload(BaseModel):
    """Subset of GitHub's `repository` webhook object."""

    model_config = ConfigDict(extra="ignore")

    full_name: str = Field(..., pattern=r"^[^/]+/[^/]+$")


class GitHubPullRequestWebhookPayload(BaseModel):
    """GitHub `pull_request` webhook event payload."""

    model_config = ConfigDict(extra="ignore")

    action: str
    number: int | None = None
    pull_request: PullRequestPayload
    repository: RepositoryPayload


class ReviewJob(BaseModel):
    """Serializable review job pushed to Redis for asynchronous processing."""

    model_config = ConfigDict(extra="forbid")

    job_id: str = Field(default_factory=lambda: uuid4().hex)
    delivery_id: str = Field(default="")
    repo_full_name: str = Field(..., pattern=r"^[^/]+/[^/]+$")
    pr_number: int = Field(..., gt=0)
    action: Literal["opened", "synchronize", "reopened"]
    head_sha: str = Field(..., min_length=7)
    base_sha: str = Field(..., min_length=7)
    pr_title: str = Field(default="")
    pr_url: str = Field(default="")
    enqueued_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class WebhookResponse(BaseModel):
    """Response returned by the GitHub webhook receiver."""

    status: Literal["enqueued", "ignored"]
    reason: str
    job_id: str | None = None
    delivery_id: str | None = None
