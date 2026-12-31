"""Pydantic schemas for source configuration endpoints."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl

from autoapply_agent.db.models import SourceType


class SourceConfigCreate(BaseModel):
    """Payload to create a source configuration."""

    name: str = Field(min_length=2, max_length=120)
    source_type: SourceType
    base_url: HttpUrl
    enabled: bool = True
    timeout_seconds: float | None = Field(default=None, gt=0)


class SourceConfigUpdate(BaseModel):
    """Payload to update a source configuration."""

    name: str | None = Field(default=None, min_length=2, max_length=120)
    base_url: HttpUrl | None = None
    enabled: bool | None = None
    timeout_seconds: float | None = Field(default=None, gt=0)


class SourceConfigRead(BaseModel):
    """Response model for source configuration records."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    source_type: SourceType
    base_url: str
    enabled: bool
    timeout_seconds: float | None
    created_at: datetime
    updated_at: datetime


class SourceDetectRequest(BaseModel):
    """A link to a job board, or to one job on it."""

    url: str = Field(
        description="Link to a job board or to one job, at most 2048 characters. It is read as "
        "text only: nothing is requested, and its query string is neither returned nor stored.",
        examples=["https://jobs.lever.co/acme/3681317a-0000-4000-8000-000000000001"],
    )


class DetectionEvidence(BaseModel):
    """One part of the link and what it told us."""

    model_config = ConfigDict(from_attributes=True)

    part: Literal["host", "path", "query"]
    value: str
    meaning: str


class ExistingSource(BaseModel):
    """A configured source that already reads the detected board."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    enabled: bool


class SourceCreateBody(BaseModel):
    """Body for ``POST /source-configs``."""

    name: str
    source_type: SourceType
    base_url: str


class DetectedBoard(BaseModel):
    """One job board named by the link."""

    source_type: SourceType
    system: str
    base_url: str
    suggested_name: str
    decided_by: list[DetectionEvidence]
    warning: str | None = Field(description="What to know before relying on this source.")
    existing_sources: list[ExistingSource] = Field(
        description="Configured sources that already read this board, by id."
    )
    create_body: SourceCreateBody | None = Field(
        description="Send this to POST /source-configs; null if the board is already configured."
    )


class SourceDetectResponse(BaseModel):
    """What a link says about the source to create."""

    status: Literal["detected", "ambiguous", "not_detected"]
    message: str
    candidates: list[DetectedBoard]
