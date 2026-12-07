"""Pydantic schemas for interview rounds (``/interviews``, ``/applications/{id}/interviews``)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic_core import PydanticCustomError

from autoapply_agent.db.models import (
    SQLITE_MAX_INTEGER,
    Contact,
    InterviewKind,
    InterviewOutcome,
    InterviewStatus,
)
from autoapply_agent.schemas.validators import clean_text, http_url, zone_name
from autoapply_agent.services.application_stages import ApplicationStage
from autoapply_agent.services.interviews import (
    DEFAULT_DURATION_MINUTES,
    MAX_DURATION_MINUTES,
    MAX_INTERVIEW_NOTES_CHARS,
    MAX_INTERVIEWERS,
    MAX_ROUND,
    MIN_DURATION_MINUTES,
    InterviewRecord,
    ends_at,
    local_iso,
    outcome_problem,
    suggestion_for,
    zone_of,
)
from autoapply_agent.services.job_export import safe_http_url
from autoapply_agent.services.job_search import as_utc

ContactId = Annotated[int, Field(ge=1, le=SQLITE_MAX_INTEGER)]
_STARTS_AT_DESCRIPTION = (
    "Start time. With a UTC offset (2026-12-10T18:00:00Z) it is that instant; without one "
    "(2026-12-10T10:00) it is the wall-clock time in timezone. A time skipped by a "
    "daylight-saving change is refused; a repeated one is its first occurrence."
)
_NON_NULLABLE = (
    "kind",
    "starts_at",
    "timezone",
    "duration_minutes",
    "round",
    "status",
    "outcome",
    "interviewer_contact_ids",
)


def _unique_ids(values: list[int] | None) -> list[int] | None:
    """Drop repeated interviewer ids, keeping the first occurrence."""

    return None if values is None else list(dict.fromkeys(values))


class _InterviewFields(BaseModel):
    """Validation shared by create and update."""

    model_config = ConfigDict(extra="forbid")

    @field_validator("title", "location", check_fields=False)
    @classmethod
    def _one_line(cls, value: str | None) -> str | None:
        return clean_text(value, multiline=False)

    @field_validator("notes", check_fields=False)
    @classmethod
    def _multi_line(cls, value: str | None) -> str | None:
        return clean_text(value, multiline=True)

    @field_validator("meeting_url", check_fields=False)
    @classmethod
    def _meeting_url(cls, value: str | None) -> str | None:
        return http_url(value)

    @field_validator("interviewer_contact_ids", check_fields=False)
    @classmethod
    def _interviewers(cls, value: list[int] | None) -> list[int] | None:
        return _unique_ids(value)


class InterviewCreate(_InterviewFields):
    """Record an interview round (``POST /applications/{id}/interviews``)."""

    kind: InterviewKind = Field(
        description="recruiter_screen, phone, technical, take_home, onsite, panel, final, other."
    )
    starts_at: datetime = Field(description=_STARTS_AT_DESCRIPTION)
    timezone: str = Field(
        default="UTC", max_length=64, description="IANA time zone, e.g. America/Los_Angeles."
    )
    duration_minutes: int = Field(
        default=DEFAULT_DURATION_MINUTES, ge=MIN_DURATION_MINUTES, le=MAX_DURATION_MINUTES
    )
    round: int | None = Field(
        default=None, ge=1, le=MAX_ROUND, description="Round number (default: one past the last)."
    )
    title: str | None = Field(
        default=None, max_length=200, description="Label, e.g. 'System design'."
    )
    location: str | None = Field(
        default=None, max_length=300, description="Where: an address or 'Phone'."
    )
    meeting_url: str | None = Field(
        default=None, max_length=1024, description="Video-call link (absolute http/https URL)."
    )
    status: InterviewStatus = Field(default=InterviewStatus.SCHEDULED)
    outcome: InterviewOutcome = Field(default=InterviewOutcome.PENDING)
    notes: str | None = Field(default=None, max_length=MAX_INTERVIEW_NOTES_CHARS)
    interviewer_contact_ids: list[ContactId] = Field(
        default_factory=list,
        max_length=MAX_INTERVIEWERS,
        description="Contacts who interview you, in order (ids from /contacts).",
    )

    @field_validator("timezone")
    @classmethod
    def _timezone(cls, value: str) -> str:
        return zone_name(value)

    @model_validator(mode="after")
    def _consistent_outcome(self) -> InterviewCreate:
        problem = outcome_problem(self.status, self.outcome)
        if problem is not None:
            raise PydanticCustomError("interview_outcome_status", problem)
        return self


class InterviewUpdate(_InterviewFields):
    """Change an interview (``PATCH /interviews/{id}``): omitted fields are kept.

    ``null`` clears ``title``, ``location``, ``meeting_url`` and ``notes``; send ``[]`` to
    clear the interviewers. A ``timezone`` change needs ``starts_at`` in the same request.
    """

    kind: InterviewKind | None = None
    starts_at: datetime | None = Field(default=None, description=_STARTS_AT_DESCRIPTION)
    timezone: str | None = Field(default=None, max_length=64)
    duration_minutes: int | None = Field(
        default=None, ge=MIN_DURATION_MINUTES, le=MAX_DURATION_MINUTES
    )
    round: int | None = Field(default=None, ge=1, le=MAX_ROUND)
    title: str | None = Field(default=None, max_length=200)
    location: str | None = Field(default=None, max_length=300)
    meeting_url: str | None = Field(default=None, max_length=1024)
    status: InterviewStatus | None = None
    outcome: InterviewOutcome | None = None
    notes: str | None = Field(default=None, max_length=MAX_INTERVIEW_NOTES_CHARS)
    interviewer_contact_ids: list[ContactId] | None = Field(
        default=None, max_length=MAX_INTERVIEWERS
    )

    @field_validator("timezone")
    @classmethod
    def _timezone(cls, value: str | None) -> str | None:
        return None if value is None else zone_name(value)

    @model_validator(mode="after")
    def _check(self) -> InterviewUpdate:
        sent = self.model_fields_set
        if not sent:
            raise PydanticCustomError(
                "update_empty", "provide at least one interview field to change"
            )
        cleared = sorted(
            name for name in _NON_NULLABLE if name in sent and getattr(self, name) is None
        )
        if cleared:
            raise PydanticCustomError(
                "field_not_nullable", "{fields} cannot be null", {"fields": ", ".join(cleared)}
            )
        if "timezone" in sent and "starts_at" not in sent:
            raise PydanticCustomError(
                "timezone_without_start",
                "send starts_at together with timezone (the start is read in that zone)",
            )
        return self

    def values(self) -> dict[str, Any]:
        """The sent fields, enums as their values (``starts_at`` still unresolved)."""

        enums = (InterviewKind, InterviewStatus, InterviewOutcome)
        return {
            name: value.value if isinstance(value, enums) else value
            for name, value in self.model_dump(include=self.model_fields_set).items()
        }


class InterviewerRead(BaseModel):
    """An interviewer from the contacts book."""

    id: int
    name: str
    title: str | None
    company: str | None

    @classmethod
    def from_contact(cls, contact: Contact) -> InterviewerRead:
        """Summarize a contact as an interviewer."""

        return cls(id=contact.id, name=contact.name, title=contact.title, company=contact.company)


class InterviewApplicationRead(BaseModel):
    """The tracked application an interview belongs to."""

    id: int
    stage: ApplicationStage
    archived: bool
    job_id: int
    job_title: str
    company: str | None
    job_url: str | None = Field(description="Posting link; null unless it is an http(s) URL.")


class StageSuggestionRead(BaseModel):
    """A stage move the interview suggests (never performed automatically)."""

    current_stage: ApplicationStage
    suggested_stage: ApplicationStage
    path: list[ApplicationStage] = Field(
        description="Legal moves to get there, one PATCH /applications/{id} {stage} each."
    )


class InterviewRead(BaseModel):
    """An interview round with its local time, interviewers and application."""

    id: int
    application_id: int
    round: int
    kind: InterviewKind
    title: str | None
    status: InterviewStatus
    outcome: InterviewOutcome
    starts_at: datetime = Field(description="Start instant (UTC).")
    ends_at: datetime = Field(description="starts_at + duration_minutes (UTC).")
    timezone: str
    local_start: str = Field(description="Start as wall-clock time in timezone, with offset.")
    local_end: str
    duration_minutes: int
    location: str | None
    meeting_url: str | None
    notes: str | None
    interviewer_contact_ids: list[int]
    interviewers: list[InterviewerRead]
    sequence: int = Field(description="Recorded revisions (the iCalendar SEQUENCE).")
    created_at: datetime
    updated_at: datetime
    application: InterviewApplicationRead
    stage_suggestion: StageSuggestionRead | None = Field(
        description="Where this interview suggests the application's stage should be, if "
        "it is not there yet. Apply it yourself with PATCH /applications/{id}."
    )

    @classmethod
    def from_record(cls, record: InterviewRecord) -> InterviewRead:
        """Build the API view of a loaded interview."""

        interview, application, job = record.interview, record.application, record.job
        zone = zone_of(interview)
        end = ends_at(interview)
        suggestion = suggestion_for(record)
        return cls(
            id=interview.id,
            application_id=interview.application_id,
            round=interview.round,
            kind=InterviewKind(interview.kind),
            title=interview.title,
            status=InterviewStatus(interview.status),
            outcome=InterviewOutcome(interview.outcome),
            starts_at=as_utc(interview.starts_at),
            ends_at=end,
            timezone=interview.timezone,
            local_start=local_iso(interview.starts_at, zone),
            local_end=local_iso(end, zone),
            duration_minutes=interview.duration_minutes,
            location=interview.location,
            meeting_url=interview.meeting_url,
            notes=interview.notes,
            interviewer_contact_ids=[contact.id for contact in record.interviewers],
            interviewers=[InterviewerRead.from_contact(contact) for contact in record.interviewers],
            sequence=interview.sequence,
            created_at=as_utc(interview.created_at),
            updated_at=as_utc(interview.updated_at),
            application=InterviewApplicationRead(
                id=application.id,
                stage=ApplicationStage(application.stage),
                archived=application.archived,
                job_id=job.id,
                job_title=job.title,
                company=job.company,
                job_url=safe_http_url(job.url),
            ),
            stage_suggestion=(
                None
                if suggestion is None
                else StageSuggestionRead(
                    current_stage=suggestion.current_stage,
                    suggested_stage=suggestion.suggested_stage,
                    path=list(suggestion.path),
                )
            ),
        )
