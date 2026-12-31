"""Pydantic schemas for posting lifecycles (``/jobs/lifecycle``, ``/applications/postings``)."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from autoapply_agent.services.application_stages import ApplicationStage
from autoapply_agent.services.posting_lifecycle import PostingStatus, StatusReason


class PostingRead(BaseModel):
    """One posting of a board, its status and its history. All times are UTC."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    board: str = Field(description="Address of the vendor's list, which identifies the board.")
    external_id: str = Field(description="The vendor's id of the posting.")
    title: str
    company: str | None
    location: str | None
    url: str
    status: PostingStatus
    reason: StatusReason = Field(description="What the status rests on.")
    first_seen_at: datetime
    last_seen_at: datetime
    reads_seen: int = Field(description="Complete lists of the board that had the posting.")
    missed_reads: int = Field(description="Complete lists since then without it.")
    gone_since: datetime | None = Field(
        description="First complete list without it; set only when status is gone."
    )
    checked_at: datetime | None = Field(description="Latest complete list of the board.")
    came_back: int = Field(description="Times it was gone and then listed again.")
    times_listed: int = Field(
        description="Separate periods in which this title, company and location was listed."
    )
    first_listed_at: datetime
    relisted_url: str | None = Field(
        description="Address of the posting that followed this one after it was gone."
    )


class PostingPageRead(BaseModel):
    """One page of postings, newest first."""

    model_config = ConfigDict(from_attributes=True)

    postings: list[PostingRead]
    next_before_id: int | None = Field(
        description="Pass as before_id for the next page; null at the end of the list."
    )


class TrackedPostingRead(BaseModel):
    """A tracked application and the posting behind its job."""

    model_config = ConfigDict(from_attributes=True)

    application_id: int
    stage: ApplicationStage
    job_id: int
    title: str
    company: str | None
    url: str
    status: PostingStatus
    reason: StatusReason
    posting: PostingRead | None = Field(
        description="History of the posting; null if no complete list ever had it."
    )


class TrackedPostingsRead(BaseModel):
    """Tracked applications by the status of their posting."""

    model_config = ConfigDict(from_attributes=True)

    total: int = Field(description="Unarchived applications in the requested stages.")
    checked: int = Field(description="How many of them were checked: the newest 2,000 at most.")
    counts: dict[PostingStatus, int] = Field(description="Checked applications per status.")
    applications: list[TrackedPostingRead] = Field(validation_alias="items")
