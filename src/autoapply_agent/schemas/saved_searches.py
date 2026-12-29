"""Pydantic schemas for saved searches (``/saved-searches``)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any
from urllib.parse import urlencode

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic_core import PydanticCustomError

from autoapply_agent.core.time import utc_now
from autoapply_agent.db.models import SQLITE_MAX_INTEGER, Job, SavedSearch
from autoapply_agent.schemas.jobs import JobRead
from autoapply_agent.schemas.validators import visible_text
from autoapply_agent.services.job_search import JobFilterError, as_utc, resolve_filters
from autoapply_agent.services.saved_searches import (
    MAX_SEEN_KEYS,
    SEEN_KEY_PATTERN,
    Match,
    NewMatchesPage,
    SearchMatches,
    SeenResult,
)

MAX_NAME_CHARS = 120
_BoundedId = Annotated[int, Field(ge=1, le=SQLITE_MAX_INTEGER)]
_SeenKey = Annotated[str, Field(pattern=SEEN_KEY_PATTERN)]


class SavedSearchFilters(BaseModel):
    """The filter parameters of ``GET /jobs``, with the same names, limits and meaning.

    ``sort`` and ``dedupe`` are not filters: a saved search always lists distinct jobs, newest
    first. A blank text is refused, while ``GET /jobs`` ignores it: a script that saves an empty
    ``run_id`` with ``mark_existing_seen`` would otherwise acknowledge every stored job.
    """

    model_config = ConfigDict(extra="forbid")

    q: str | None = Field(
        default=None,
        max_length=200,
        description="Space-separated terms; each must match title, company or location.",
    )
    company: str | None = Field(default=None, max_length=256, description="Company substring.")
    location: str | None = Field(default=None, max_length=256, description="Location substring.")
    remote: bool | None = Field(default=None, description="Only remote / only non-remote jobs.")
    min_score: float | None = Field(default=None, ge=0.0, le=1.0, description="Minimum score.")
    source_config_id: _BoundedId | None = Field(
        default=None, description="Only jobs captured from this source config."
    )
    run_id: str | None = Field(
        default=None, max_length=64, description="Only jobs captured by this run."
    )
    created_after: datetime | None = Field(
        default=None, description="Only jobs captured at or after this instant (naive means UTC)."
    )
    hours_old: int | None = Field(
        default=None,
        ge=1,
        le=8760,
        description="Only jobs captured within the last N hours, counted back from each read.",
    )
    min_salary: int | None = Field(
        default=None, ge=0, le=SQLITE_MAX_INTEGER, description="Annualized pay floor."
    )
    max_salary: int | None = Field(
        default=None, ge=0, le=SQLITE_MAX_INTEGER, description="Annualized pay ceiling."
    )
    salary_currency: str | None = Field(
        default=None,
        pattern="^[A-Za-z]{3}$",
        description="ISO 4217 code; required by min_salary and max_salary.",
    )
    has_salary: bool | None = Field(
        default=None, description="Only jobs with / without captured pay."
    )

    @field_validator("q", "company", "location", "run_id")
    @classmethod
    def _text(cls, value: str | None) -> str | None:
        return None if value is None else visible_text(value)

    @model_validator(mode="after")
    def _runnable(self) -> SavedSearchFilters:
        try:
            resolved = resolve_filters(now=utc_now(), **self.model_dump())
        except JobFilterError as exc:
            raise PydanticCustomError("job_filter", "{reason}", {"reason": exc.message}) from None
        self.salary_currency = resolved.salary_currency
        return self

    def to_stored(self) -> dict[str, object]:
        """The parameters that were set, JSON-ready (``created_after`` as aware UTC)."""

        stored = self.model_dump(exclude_none=True)
        if self.created_after is not None:
            stored["created_after"] = as_utc(self.created_after).isoformat()
        return stored


class SavedSearchCreate(BaseModel):
    """Save a search (``POST /saved-searches``)."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=MAX_NAME_CHARS, description="Unique name.")
    filters: SavedSearchFilters = Field(
        default_factory=SavedSearchFilters, description="GET /jobs filters; {} matches every job."
    )
    mark_existing_seen: bool = Field(
        default=False,
        description="true: acknowledge everything that matches right now, so only later "
        "matches are new. By default every current match starts as new.",
    )

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        return visible_text(value)


class SavedSearchUpdate(BaseModel):
    """Change a saved search (``PATCH /saved-searches/{id}``); omitted fields are kept.

    ``filters`` replaces the whole stored set, so a filter left out of it is removed.
    """

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=MAX_NAME_CHARS)
    filters: SavedSearchFilters | None = None

    @field_validator("name")
    @classmethod
    def _name(cls, value: str | None) -> str | None:
        return None if value is None else visible_text(value)

    @model_validator(mode="after")
    def _not_null(self) -> SavedSearchUpdate:
        for field in self.model_fields_set:
            if getattr(self, field) is None:
                raise PydanticCustomError(
                    "null_not_allowed", "{field} cannot be null", {"field": field}
                )
        return self

    def to_changes(self) -> dict[str, object]:
        """Column values to set."""

        changes: dict[str, object] = {}
        if self.name is not None:
            changes["name"] = self.name
        if self.filters is not None:
            changes["filters"] = self.filters.to_stored()
        return changes


def _jobs_url(filters: dict[str, object]) -> str:
    """The ``GET /jobs`` request with the same filters."""

    query = {
        key: str(value).lower() if isinstance(value, bool) else value
        for key, value in filters.items()
    }
    return f"/jobs?{urlencode({**query, 'dedupe': 'true'})}"


class SavedSearchRead(BaseModel):
    """A saved search with its current counts."""

    id: int
    name: str
    filters: dict[str, Any] = Field(description="The GET /jobs filters that were set.")
    jobs_url: str = Field(description="GET /jobs request with the same filters.")
    match_count: int = Field(description="Distinct jobs that match right now.")
    new_count: int = Field(description="Matching jobs that were not acknowledged yet.")
    last_seen_at: datetime | None = Field(
        description="Latest acknowledgement; null when nothing was acknowledged. Informational: "
        "what is new is decided per job, not by this time."
    )
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_record(cls, search: SavedSearch, matches: SearchMatches) -> SavedSearchRead:
        """Build the response from a stored search and its evaluation."""

        return cls(
            id=search.id,
            name=search.name,
            filters=search.filters,
            jobs_url=_jobs_url(search.filters),
            match_count=len(matches.matching),
            new_count=len(matches.new),
            last_seen_at=as_utc(search.last_seen_at) if search.last_seen_at else None,
            created_at=as_utc(search.created_at),
            updated_at=as_utc(search.updated_at),
        )


class NewMatchRead(JobRead):
    """A new match: its first matching capture and the key that acknowledges it."""

    first_seen_at: datetime = Field(
        description="First capture of a job with this title, company and location by any run."
    )
    seen_key: str = Field(description="Send it to POST /saved-searches/{id}/seen.")

    @classmethod
    def from_match(cls, job: Job, match: Match) -> NewMatchRead:
        """Build the record from a job and its match."""

        return cls(
            **JobRead.model_validate(job).model_dump(),
            first_seen_at=match.first_seen,
            seen_key=match.seen_key,
        )


class NewMatchesRead(BaseModel):
    """The newest new matches (``GET /saved-searches/{id}/new``)."""

    saved_search_id: int
    name: str
    match_count: int = Field(description="Distinct jobs that match right now.")
    new_count: int = Field(
        description="New ones among them. If it is larger than the number of jobs listed here, "
        "acknowledge these and ask again."
    )
    seen_keys: list[str] = Field(
        description="Keys of the jobs listed here: the body of POST /saved-searches/{id}/seen."
    )
    jobs: list[NewMatchRead] = Field(description="New matches, newest first.")

    @classmethod
    def from_page(cls, search: SavedSearch, page: NewMatchesPage) -> NewMatchesRead:
        """Build the response from an evaluated page."""

        return cls(
            saved_search_id=search.id,
            name=search.name,
            match_count=page.match_count,
            new_count=page.new_count,
            seen_keys=[match.seen_key for _, match in page.items],
            jobs=[NewMatchRead.from_match(job, match) for job, match in page.items],
        )


class SeenRequest(BaseModel):
    """Acknowledge jobs (``POST /saved-searches/{id}/seen``)."""

    model_config = ConfigDict(extra="forbid")

    seen_keys: list[_SeenKey] = Field(
        max_length=MAX_SEEN_KEYS,
        description="Keys of the jobs you were shown; nothing else is marked. May be empty, so "
        "a script can send back an empty list.",
    )


class SeenRead(BaseModel):
    """Outcome of an acknowledgement."""

    saved_search_id: int
    acknowledged: int = Field(description="Jobs recorded by this call.")
    already_acknowledged: int = Field(description="Jobs recorded by an earlier call.")
    not_matching: list[str] = Field(
        description="Keys that no job matching this search has; they were not recorded."
    )
    last_seen_at: datetime

    @classmethod
    def from_result(cls, search_id: int, result: SeenResult) -> SeenRead:
        """Build the response from the service result."""

        return cls(
            saved_search_id=search_id,
            acknowledged=result.acknowledged,
            already_acknowledged=result.already_acknowledged,
            not_matching=result.not_matching,
            last_seen_at=result.last_seen_at,
        )
