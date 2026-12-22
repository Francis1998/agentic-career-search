"""API tests for interview rounds (``/applications/{id}/interviews``, ``/interviews``)."""

from __future__ import annotations

import csv
import io
import json
import re
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, delete
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from autoapply_agent.api.deps import get_clock
from autoapply_agent.core.time import utc_now
from autoapply_agent.db.models import Application, Contact, Interview, InterviewInterviewer
from autoapply_agent.services import interviews as interview_service
from autoapply_agent.services.interview_export import INTERVIEW_CSV_COLUMNS
from tests.integration import test_applications_api as tracker_tests
from tests.integration.test_applications_api import CONCURRENT_UPDATE, RivalWrite, rival_event
from tests.integration.test_jobs_match_api import HOSTILE_JOBS, MATCH_JOBS, client_for

rival = tracker_tests.rival  # the tracker tests' deterministic lost-race fixture
ACME, HOOLI, INITECH, GLOBEX = 1, 2, 3, 4
HOSTILE = 7
LA = "America/Los_Angeles"
# 2026-10-29 12:00 PDT: daylight saving time ends in Los Angeles on Sunday 2026-11-01.
BEFORE_FALL_BACK = datetime(2026, 10, 29, 19, 0, tzinfo=UTC)


@pytest.fixture()
def client(sqlite_database_url: str) -> Iterator[TestClient]:
    """Client over the match fixtures plus a job with a hostile title."""

    yield from client_for(sqlite_database_url, (*MATCH_JOBS, *HOSTILE_JOBS))


@pytest.fixture()
def pin_now(client: TestClient) -> Iterator[Callable[[datetime], None]]:
    """Pin the interview routes' clock (the injected ``get_clock`` dependency)."""

    current: list[datetime] = []

    def clock() -> datetime:
        return current[-1]

    def pin(moment: datetime) -> None:
        current.append(moment)
        client.app.dependency_overrides[get_clock] = lambda: clock

    yield pin
    client.app.dependency_overrides.pop(get_clock, None)


def track(client: TestClient, job_id: int, **body: Any) -> int:
    """Track ``job_id`` and return the application id."""

    response = client.post("/applications", json={"job_id": job_id, **body})
    assert response.status_code == 201, response.text
    application_id: int = response.json()["id"]
    return application_id


def contact(client: TestClient, name: str, **body: Any) -> int:
    """Create a contact and return its id."""

    response = client.post("/contacts", json={"name": name, **body})
    assert response.status_code == 201, response.text
    contact_id: int = response.json()["id"]
    return contact_id


def schedule(client: TestClient, application_id: int, **body: Any) -> dict[str, Any]:
    """Schedule an interview and return it."""

    payload = {"kind": "technical", "starts_at": "2026-12-10T10:00", "timezone": LA, **body}
    response = client.post(f"/applications/{application_id}/interviews", json=payload)
    assert response.status_code == 201, response.text
    created: dict[str, Any] = response.json()
    return created


def timeline(client: TestClient, application_id: int) -> list[dict[str, Any]]:
    """The application's events."""

    response = client.get(f"/applications/{application_id}/events")
    assert response.status_code == 200, response.text
    events: list[dict[str, Any]] = response.json()
    return events


def ids(response_json: list[dict[str, Any]]) -> list[int]:
    """Interview ids of a list response."""

    return [item["id"] for item in response_json]


def test_availability_subtracts_the_union_across_applications_without_writes(
    client: TestClient,
) -> None:
    first = track(client, ACME, notes="Private scratchpad")
    second = track(client, HOOLI)
    # Out of insertion order: a crossing round, a nested one and its neighbour.
    for app, at, minutes, status in [
        (second, "10:30", 15, "rescheduled"),
        (first, "08:30", 120, "scheduled"),
        (first, "09:05", 5, "scheduled"),
        (second, "11:30", 30, "scheduled"),
        (first, "12:20", 10, "scheduled"),
        (first, "13:30", 60, "scheduled"),
    ]:
        schedule(
            client,
            app,
            starts_at=f"2026-12-10T{at}:00Z",
            duration_minutes=minutes,
            status=status,
            meeting_url="https://meet.example/private",
        )
    before = [timeline(client, app) for app in (first, second)]
    query = {"start": "2026-12-10T09:00Z", "end": "2026-12-10T14:00Z", "duration_minutes": 45}
    result = client.get("/interviews/availability", params=query)
    assert result.status_code == 200, result.text
    assert result.json() == [
        {"starts_at": "2026-12-10T10:45:00Z", "ends_at": "2026-12-10T11:30:00Z"},
        {"starts_at": "2026-12-10T12:30:00Z", "ends_at": "2026-12-10T13:30:00Z"},
    ]
    assert [timeline(client, app) for app in (first, second)] == before


def test_availability_excludes_inactive_and_archived_rounds_and_tracks_cancellation(
    client: TestClient,
) -> None:
    app = track(client, ACME)
    archived = track(client, HOOLI)
    start, end = "2026-12-10T09:00:00Z", "2026-12-10T10:00:00Z"
    for status in ("cancelled", "completed", "no_show"):
        schedule(client, app, starts_at=start, status=status)
    schedule(client, archived, starts_at=start)
    assert client.post(f"/applications/{archived}/archive").is_success
    schedule(client, app, starts_at="2026-12-10T08:00Z")
    schedule(client, app, starts_at=end)
    block = schedule(client, app, starts_at="2026-12-03T10:00Z", duration_minutes=10080)
    query = {"start": start, "end": end, "duration_minutes": 60}
    assert client.get("/interviews/availability", params=query).json() == []
    assert client.patch(f"/interviews/{block['id']}", json={"status": "cancelled"}).is_success
    assert client.get("/interviews/availability", params=query).json() == [
        {"starts_at": start, "ends_at": end}
    ]
    query["duration_minutes"] = 61
    assert client.get("/interviews/availability", params=query).json() == []


def test_availability_uses_elapsed_minutes_across_the_repeated_hour(client: TestClient) -> None:
    app = track(client, ACME)
    schedule(client, app, starts_at="2026-11-01T01:45:00-07:00", duration_minutes=30)
    result = client.get(
        "/interviews/availability",
        params={
            "start": "2026-11-01T01:15:00-07:00",
            "end": "2026-11-01T01:45:00-08:00",
            "duration_minutes": 30,
        },
    )
    assert result.status_code == 200, result.text
    assert result.json() == [
        {"starts_at": "2026-11-01T08:15:00Z", "ends_at": "2026-11-01T08:45:00Z"},
        {"starts_at": "2026-11-01T09:15:00Z", "ends_at": "2026-11-01T09:45:00Z"},
    ]


def test_availability_requires_bounded_offset_aware_times_and_duration(client: TestClient) -> None:
    query = {"start": "2026-12-10T09:00Z", "end": "2026-12-10T10:00Z", "duration_minutes": 30}
    for key, value in [
        ("start", "2026-12-10T09:00"),
        ("start", "1796893200"),
        ("start", "0001-01-01T00:00+01:00"),
        ("end", "9999-12-31T23:59-02:00"),
        ("end", "2026-12-10T10:00+01:00"),
        ("end", "2026-12-10T08:59Z"),
        ("end", "2027-12-11T09:00:01Z"),
        ("duration_minutes", 0),
        ("duration_minutes", 10081),
    ]:
        error = client.get("/interviews/availability", params={**query, key: value})
        assert error.status_code == 422, error.text
        assert error.json()["detail"][0]["loc"] == ["query", key]


def test_agenda_combines_rounds_and_follow_ups_across_fall_back(
    client: TestClient, pin_now: Callable[[datetime], None]
) -> None:
    # The second 01:30 in Los Angeles. A fixed 24-hour day would miss the late round.
    pin_now(datetime(2026, 11, 1, 9, 30, tzinfo=UTC))
    app = track(
        client,
        ACME,
        stage="applied",
        next_action="Check draft",
        next_action_at="2026-11-01T01:20:00-07:00",
        notes="Private scratchpad",
    )
    track(client, HOOLI, next_action_at="2026-11-01T01:30:00-08:00")
    ended = schedule(client, app, starts_at="2026-11-01T01:30:00-07:00")
    live = schedule(
        client,
        app,
        starts_at="2026-11-01T01:25:00-08:00",
        notes="Private notes",
        meeting_url="https://meet.example/room",
    )
    late = schedule(client, app, starts_at="2026-11-01T23:59:59", status="rescheduled")
    tomorrow = schedule(client, app, starts_at="2026-11-02T00:00")
    before = timeline(client, app)

    response = client.get("/applications/agenda", params={"timezone": LA})

    assert response.status_code == 200, response.text
    agenda = response.json()
    assert agenda["window_start"] == "2026-11-01T07:00:00Z"
    assert agenda["window_end"] == "2026-11-02T08:00:00Z"
    assert agenda["total"] == 5
    items = agenda["items"]
    assert [(item["kind"], item["status"]) for item in items] == [
        ("follow_up", "overdue"),
        ("interview", "review"),
        ("interview", "in_progress"),
        ("follow_up", "due"),
        ("interview", "upcoming"),
    ]
    assert items[0]["next_action"] == "Check draft"
    assert items[0]["company"] == "Acme Robotics"
    assert items[1]["ends_at"] == agenda["as_of"] == "2026-11-01T09:30:00Z"
    assert [item["interview_id"] for item in items if item["kind"] == "interview"] == [
        ended["id"],
        live["id"],
        late["id"],
    ]
    assert "Private" not in response.text and "meet.example" not in response.text
    extended = client.get("/applications/agenda", params={"timezone": LA, "days": 2}).json()
    assert extended["items"][-1]["interview_id"] == tomorrow["id"]
    assert timeline(client, app) == before
    assert client.get(f"/applications/{app}").json()["stage"] == "applied"


def test_agenda_pages_ties_before_backlog_and_reflects_manual_changes(
    client: TestClient, pin_now: Callable[[datetime], None]
) -> None:
    pin_now(datetime(2026, 11, 1, 12, tzinfo=UTC))
    at = "2026-11-01T12:00:00Z"
    app = track(client, ACME, next_action_at=at)
    first = schedule(client, app, starts_at=at)
    second = schedule(client, app, starts_at=at)
    earlier = track(client, HOOLI, next_action_at="2026-10-28T10:00:00Z")
    old = schedule(client, earlier, starts_at="2026-10-31T09:00:00Z")

    page = client.get("/applications/agenda?limit=2").json()
    assert (page["total"], page["backlog_count"]) == (5, 2)
    assert page["items"][0]["kind"] == "follow_up"
    assert page["items"][1]["interview_id"] == first["id"]
    assert page["items"][1]["status"] == "in_progress"
    rest = client.get("/applications/agenda?offset=2").json()["items"]
    assert [item.get("interview_id") for item in rest] == [second["id"], old["id"], None]
    assert rest[-1]["application_id"] == earlier

    assert client.patch(f"/applications/{app}", json={"next_action_at": None}).is_success
    assert client.patch(f"/interviews/{first['id']}", json={"status": "completed"}).is_success
    assert client.post(f"/applications/{earlier}/archive").is_success
    remaining = client.get("/applications/agenda").json()
    assert (remaining["total"], remaining["backlog_count"]) == (1, 0)
    assert remaining["items"][0]["interview_id"] == second["id"]


def test_agenda_page_and_counts_share_a_snapshot_during_rejection(
    client: TestClient, pin_now: Callable[[datetime], None], monkeypatch: pytest.MonkeyPatch
) -> None:
    pin_now(BEFORE_FALL_BACK)
    at = "2026-10-29T19:00:00Z"
    closing = track(client, ACME, stage="interview", next_action_at="2026-10-28T15:00:00Z")
    schedule(client, closing, starts_at=at)
    other = track(client, HOOLI, next_action_at=at)

    # Let another request close the application just after the first database read.
    execute = AsyncSession.execute

    async def reject_after_read(session: AsyncSession, *args: Any, **kwargs: Any) -> Any:
        result = await execute(session, *args, **kwargs)
        monkeypatch.setattr(AsyncSession, "execute", execute)
        transport = httpx.ASGITransport(app=client.app)
        async with httpx.AsyncClient(transport=transport, base_url=client.base_url) as writer:
            rejection = await writer.patch(f"/applications/{closing}", json={"stage": "rejected"})
            assert rejection.status_code == 200, rejection.text
        return result

    monkeypatch.setattr(AsyncSession, "execute", reject_after_read)
    url = "/applications/agenda?limit=2&offset=1"
    response = client.get(url)
    assert response.status_code == 200, response.text
    page = response.json()
    assert (page["total"], page["backlog_count"]) == (3, 1)
    assert [(item["application_id"], item["status"]) for item in page["items"]] == [
        (other, "due"),
        (closing, "overdue"),
    ]

    refreshed = client.get(url).json()
    assert (refreshed["total"], refreshed["backlog_count"], refreshed["items"]) == (1, 0, [])


def test_agenda_excludes_closed_work_and_rejects_invalid_windows(
    client: TestClient, pin_now: Callable[[datetime], None]
) -> None:
    pin_now(BEFORE_FALL_BACK)
    at = "2026-10-29T19:00:00Z"
    for job, stage in [(ACME, "accepted"), (HOOLI, "rejected")]:
        closed = track(client, job, stage=stage, next_action_at=at)
        schedule(client, closed, starts_at=at)
    app = track(client, INITECH, next_action="Undated")
    for status in ("cancelled", "no_show", "completed"):
        schedule(client, app, starts_at=at, status=status)

    response = client.get("/applications/agenda")
    assert response.status_code == 200, response.text
    assert response.json()["total"] == 0
    assert response.json()["items"] == []
    for key, value in [("timezone", "Invalid/Zone"), ("days", 0), ("limit", 501), ("offset", -1)]:
        error = client.get("/applications/agenda", params={key: value})
        assert error.status_code == 422
        assert error.json()["detail"][0]["loc"] == ["query", key]


# ---------------------------------------------------------------------------
# Create, read, update, delete
# ---------------------------------------------------------------------------


def test_scheduling_reads_a_naive_start_in_the_zone_and_records_the_timeline(
    client: TestClient,
) -> None:
    application = track(client, ACME, stage="applied")
    sam = contact(client, "Sam Lee", title="Engineering Manager", company="Acme Robotics")

    response = client.post(
        f"/applications/{application}/interviews",
        json={
            "kind": "technical",
            "starts_at": "2026-12-10T10:00",
            "timezone": LA,
            "duration_minutes": 90,
            "title": "System design",
            "meeting_url": "https://meet.example.com/abc-defg",
            "interviewer_contact_ids": [sam, sam],
            "notes": "Ask about on-call",
        },
    )

    assert response.status_code == 201, response.text
    created = response.json()
    assert response.headers["location"].endswith(f"/interviews/{created['id']}")
    assert created["round"] == 1
    assert created["status"] == "scheduled"
    assert created["outcome"] == "pending"
    assert created["starts_at"] == "2026-12-10T18:00:00Z"
    assert created["ends_at"] == "2026-12-10T19:30:00Z"
    assert (created["local_start"], created["local_end"]) == (
        "2026-12-10T10:00-08:00",
        "2026-12-10T11:30-08:00",
    )
    assert created["interviewer_contact_ids"] == [sam]
    assert created["interviewers"] == [
        {"id": sam, "name": "Sam Lee", "title": "Engineering Manager", "company": "Acme Robotics"}
    ]
    assert created["sequence"] == 0
    assert created["application"]["stage"] == "applied"
    assert created["application"]["job_title"] == "Senior Python Engineer"
    assert created["stage_suggestion"] == {
        "current_stage": "applied",
        "suggested_stage": "interview",
        "path": ["interview"],
    }
    assert client.get(f"/interviews/{created['id']}").json() == created
    assert client.get(f"/applications/{application}").json()["stage"] == "applied"
    event = timeline(client, application)[-1]
    assert event["event_type"] == "interview_scheduled"
    assert event["sequence"] == 2
    assert event["changes"] == {
        "interview_id": created["id"],
        "round": 1,
        "kind": "technical",
        "title": "System design",
        "starts_at": "2026-12-10T18:00:00Z",
        "timezone": LA,
        "duration_minutes": 90,
        "meeting_url": "https://meet.example.com/abc-defg",
        "status": "scheduled",
        "outcome": "pending",
        "interviewer_contact_ids": [sam],
    }


def test_rounds_default_to_one_past_the_highest_and_lists_are_chronological(
    client: TestClient,
) -> None:
    application = track(client, ACME)
    second = schedule(client, application, starts_at="2026-12-12T09:00:00Z", kind="onsite")
    first = schedule(client, application, starts_at="2026-12-08T09:00:00Z", kind="phone")
    explicit = schedule(client, application, starts_at="2026-12-15T09:00:00Z", round=7)

    assert [second["round"], first["round"], explicit["round"]] == [1, 2, 7]
    listed = client.get(f"/applications/{application}/interviews").json()
    assert ids(listed) == [first["id"], second["id"], explicit["id"]]
    assert first["stage_suggestion"]["path"] == ["applied", "interview"]


def test_a_repeated_local_time_is_its_first_occurrence_and_offsets_are_kept(
    client: TestClient,
) -> None:
    application = track(client, ACME)

    ambiguous = schedule(client, application, starts_at="2026-11-01T01:30")
    explicit = schedule(client, application, starts_at="2026-11-01T01:30:00-08:00")

    assert ambiguous["starts_at"] == "2026-11-01T08:30:00Z"
    assert ambiguous["local_start"] == "2026-11-01T01:30-07:00"
    assert explicit["starts_at"] == "2026-11-01T09:30:00Z"
    assert explicit["local_start"] == "2026-11-01T01:30-08:00"


def test_patch_reschedules_records_from_and_to_and_bumps_the_sequence(
    client: TestClient,
) -> None:
    application = track(client, ACME, stage="applied")
    sam, ana = contact(client, "Sam Lee"), contact(client, "Ana Ruiz")
    created = schedule(client, application, interviewer_contact_ids=[sam])

    response = client.patch(
        f"/interviews/{created['id']}",
        json={
            "starts_at": "2026-12-11T14:00",
            "status": "rescheduled",
            "interviewer_contact_ids": [ana, sam],
            "notes": "moved by the recruiter",
        },
    )

    assert response.status_code == 200, response.text
    updated = response.json()
    assert updated["starts_at"] == "2026-12-11T22:00:00Z"
    assert updated["status"] == "rescheduled"
    assert updated["interviewer_contact_ids"] == [ana, sam]
    assert updated["notes"] == "moved by the recruiter"
    assert updated["sequence"] == 1
    event = timeline(client, application)[-1]
    assert event["event_type"] == "interview_updated"
    assert event["changes"] == {
        "interview_id": created["id"],
        "starts_at": {"from": "2026-12-10T18:00:00Z", "to": "2026-12-11T22:00:00Z"},
        "status": {"from": "scheduled", "to": "rescheduled"},
        "interviewer_contact_ids": {"from": [sam], "to": [ana, sam]},
    }

    notes_only = client.patch(f"/interviews/{created['id']}", json={"notes": "bring questions"})
    same_time = client.patch(f"/interviews/{created['id']}", json={"starts_at": "2026-12-11T14:00"})

    assert notes_only.json()["sequence"] == same_time.json()["sequence"] == 1
    assert len(timeline(client, application)) == 3


def test_patch_with_a_new_zone_reads_the_start_in_it(client: TestClient) -> None:
    application = track(client, ACME)
    created = schedule(client, application, starts_at="2026-12-10T10:00", timezone="UTC")

    moved = client.patch(
        f"/interviews/{created['id']}",
        json={"starts_at": "2026-12-10T10:00", "timezone": "Europe/Berlin"},
    ).json()

    assert moved["starts_at"] == "2026-12-10T09:00:00Z"
    assert moved["local_start"] == "2026-12-10T10:00+01:00"


def test_recording_an_offer_suggests_the_legal_path_but_never_moves_the_stage(
    client: TestClient,
) -> None:
    application = track(client, ACME, stage="applied")
    created = schedule(client, application)

    offer = client.patch(
        f"/interviews/{created['id']}", json={"status": "completed", "outcome": "offer"}
    ).json()

    assert offer["stage_suggestion"] == {
        "current_stage": "applied",
        "suggested_stage": "offer",
        "path": ["interview", "offer"],
    }
    assert client.get(f"/applications/{application}").json()["stage"] == "applied"
    client.patch(f"/applications/{application}", json={"stage": "interview"})
    client.patch(f"/applications/{application}", json={"stage": "offer"})
    assert client.get(f"/interviews/{created['id']}").json()["stage_suggestion"] is None


def test_a_rejection_suggests_rejected_and_a_cancelled_round_suggests_nothing(
    client: TestClient,
) -> None:
    application = track(client, ACME, stage="applied")
    cancelled = schedule(client, application, status="cancelled")
    rejected = schedule(client, application, status="no_show", outcome="rejected")

    assert cancelled["stage_suggestion"] is None
    assert rejected["stage_suggestion"]["path"] == ["rejected"]


def test_delete_removes_the_interview_and_records_it(client: TestClient) -> None:
    application = track(client, ACME)
    sam = contact(client, "Sam Lee")
    created = schedule(client, application, interviewer_contact_ids=[sam])

    response = client.delete(f"/interviews/{created['id']}")

    assert response.status_code == 204
    assert client.get(f"/interviews/{created['id']}").status_code == 404
    assert client.get(f"/contacts/{sam}").json()["interview_ids"] == []
    event = timeline(client, application)[-1]
    assert event["event_type"] == "interview_deleted"
    assert event["changes"]["interview_id"] == created["id"]
    assert client.delete(f"/interviews/{created['id']}").status_code == 404


# ---------------------------------------------------------------------------
# Validation and errors
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("body", "error_type", "field"),
    [
        ({"timezone": "Mars/Olympus"}, "timezone_invalid", "timezone"),
        ({"timezone": "../etc/passwd"}, "timezone_invalid", "timezone"),
        ({"duration_minutes": 0}, "greater_than_equal", "duration_minutes"),
        ({"duration_minutes": 10_081}, "less_than_equal", "duration_minutes"),
        ({"meeting_url": "javascript:alert(1)"}, "url_invalid", "meeting_url"),
        ({"meeting_url": "ftp://files.example.com/x"}, "url_invalid", "meeting_url"),
        ({"meeting_url": "https://user:secret@meet.example.com/x"}, "url_invalid", "meeting_url"),
        ({"meeting_url": "https://meet.example.com/a b"}, "url_invalid", "meeting_url"),
        ({"kind": "lunch"}, "enum", "kind"),
        ({"round": 0}, "greater_than_equal", "round"),
        ({"location": "Main St\nFloor 3"}, "text_control_characters", "location"),
        ({"title": "x" * 201}, "string_too_long", "title"),
        ({"interviewer_contact_ids": [0]}, "greater_than_equal", "interviewer_contact_ids"),
        ({"interviewer_contact_ids": list(range(1, 22))}, "too_long", "interviewer_contact_ids"),
        ({"surprise": True}, "extra_forbidden", "surprise"),
    ],
)
def test_invalid_interview_fields_are_422(
    client: TestClient, body: dict[str, Any], error_type: str, field: str
) -> None:
    application = track(client, ACME)
    payload = {"kind": "technical", "starts_at": "2026-12-10T10:00", "timezone": LA, **body}

    response = client.post(f"/applications/{application}/interviews", json=payload)

    assert response.status_code == 422, response.text
    [error] = response.json()["detail"]
    assert error["type"] == error_type
    assert error["loc"][:2] == ["body", field]


@pytest.mark.parametrize(
    ("starts_at", "error_type"),
    [
        ("2027-03-14T02:30", "local_time_nonexistent"),
        ("1999-12-31T23:00:00Z", "starts_at_range"),
        ("2099-01-01T00:00:00Z", "starts_at_range"),
    ],
)
def test_impossible_or_out_of_range_starts_are_422(
    client: TestClient, starts_at: str, error_type: str
) -> None:
    application = track(client, ACME)

    response = client.post(
        f"/applications/{application}/interviews",
        json={"kind": "phone", "starts_at": starts_at, "timezone": LA},
    )

    assert response.status_code == 422, response.text
    [error] = response.json()["detail"]
    assert (error["type"], error["loc"]) == (error_type, ["body", "starts_at"])
    if error_type == "local_time_nonexistent":
        assert "does not exist in America/Los_Angeles" in error["msg"]


def test_an_outcome_needs_a_matching_status(client: TestClient) -> None:
    application = track(client, ACME)

    created = client.post(
        f"/applications/{application}/interviews",
        json={"kind": "phone", "starts_at": "2026-12-10T10:00:00Z", "outcome": "advanced"},
    )
    interview = schedule(client, application)
    patched = client.patch(f"/interviews/{interview['id']}", json={"outcome": "offer"})

    assert created.status_code == 422
    assert created.json()["detail"][0]["type"] == "interview_outcome_status"
    assert patched.status_code == 422, patched.text
    assert patched.json()["detail"][0]["msg"] == (
        "outcome offer needs status completed (the interview is scheduled)"
    )
    assert client.get(f"/interviews/{interview['id']}").json()["outcome"] == "pending"


@pytest.mark.parametrize(
    ("body", "error_type"),
    [
        ({}, "update_empty"),
        ({"timezone": "Europe/Berlin"}, "timezone_without_start"),
        ({"kind": None}, "field_not_nullable"),
        ({"interviewer_contact_ids": None}, "field_not_nullable"),
        ({"starts_at": None}, "field_not_nullable"),
    ],
)
def test_invalid_patches_are_422(client: TestClient, body: dict[str, Any], error_type: str) -> None:
    interview = schedule(client, track(client, ACME))

    response = client.patch(f"/interviews/{interview['id']}", json=body)

    assert response.status_code == 422, response.text
    assert response.json()["detail"][0]["type"] == error_type


def test_unknown_ids_are_404(client: TestClient) -> None:
    application = track(client, ACME)
    interview = schedule(client, application)
    body = {"kind": "phone", "starts_at": "2026-12-10T10:00:00Z"}

    missing_application = client.post("/applications/99/interviews", json=body)
    missing_interviewer = client.post(
        f"/applications/{application}/interviews", json={**body, "interviewer_contact_ids": [42]}
    )
    patch_interviewer = client.patch(
        f"/interviews/{interview['id']}", json={"interviewer_contact_ids": [42]}
    )

    assert missing_application.status_code == 404
    assert missing_application.json() == {"detail": "application not found"}
    assert missing_interviewer.status_code == 404
    assert missing_interviewer.json() == {"detail": "interviewer contact 42 not found"}
    assert patch_interviewer.json() == {"detail": "interviewer contact 42 not found"}
    assert client.get("/applications/99/interviews").status_code == 404
    assert client.get("/interviews/99").json() == {"detail": "interview not found"}
    assert client.patch("/interviews/99", json={"notes": "x"}).status_code == 404
    assert client.get("/interviews/0").status_code == 422
    assert len(client.get(f"/applications/{application}/interviews").json()) == 1


def test_list_filters_validate_their_time_zone(client: TestClient) -> None:
    response = client.get("/interviews", params={"timezone": "Nowhere/City", "days": 3})

    assert response.status_code == 422
    assert response.json()["detail"][0]["type"] == "timezone_invalid"
    assert response.json()["detail"][0]["loc"] == ["query", "timezone"]


# ---------------------------------------------------------------------------
# Lost races
# ---------------------------------------------------------------------------


def test_scheduling_that_loses_a_race_is_409_and_records_nothing(
    client: TestClient, rival: Callable[[RivalWrite], None]
) -> None:
    application = track(client, ACME)

    rival(lambda other: other.add(rival_event(application, 2, "note_added", note="theirs")))
    response = client.post(
        f"/applications/{application}/interviews",
        json={"kind": "phone", "starts_at": "2026-12-10T10:00:00Z"},
    )

    assert response.status_code == 409, response.text
    assert response.json() == CONCURRENT_UPDATE
    assert client.get(f"/applications/{application}/interviews").json() == []
    assert [event["event_type"] for event in timeline(client, application)] == [
        "tracked",
        "note_added",
    ]
    schedule(client, application)


BeforeWrite = Callable[[Any, RivalWrite], None]


@pytest.fixture()
def before_write(
    sqlite_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> Iterator[BeforeWrite]:
    """Commit a rival write after the route loaded its rows, before the service writes.

    ``before_write(module, write)`` wraps the ``begin_application_write`` that ``module``
    (a tracker service) calls: ``write`` runs and commits in a session of its own first,
    as another request that finished in between would.
    """

    engine = create_engine(sqlite_database_url.replace("+aiosqlite", ""))

    def arm(module: Any, write: RivalWrite) -> None:
        original = module.begin_application_write

        async def rival_first(session: AsyncSession, application: Application) -> int:
            monkeypatch.setattr(module, "begin_application_write", original)
            with Session(engine) as other, other.begin():
                write(other)
            revision: int = await original(session, application)
            return revision

        monkeypatch.setattr(module, "begin_application_write", rival_first)

    yield arm
    engine.dispose()


def delete_interview_row(application_id: int, interview_id: int, sequence: int) -> RivalWrite:
    """Another request's ``DELETE /interviews/{id}`` (rows and its timeline event)."""

    def write(other: Session) -> None:
        other.execute(
            delete(InterviewInterviewer).where(InterviewInterviewer.interview_id == interview_id)
        )
        other.execute(delete(Interview).where(Interview.id == interview_id))
        changes = {"interview_id": interview_id}
        other.add(rival_event(application_id, sequence, "interview_deleted", changes=changes))

    return write


def test_deleting_an_interview_another_request_just_deleted_is_404_and_recorded_once(
    client: TestClient, before_write: BeforeWrite
) -> None:
    application = track(client, ACME)
    interview = schedule(client, application)

    before_write(interview_service, delete_interview_row(application, interview["id"], 3))
    response = client.delete(f"/interviews/{interview['id']}")

    assert response.status_code == 404, response.text
    assert response.json() == {"detail": "interview not found"}
    assert [event["event_type"] for event in timeline(client, application)] == [
        "tracked",
        "interview_scheduled",
        "interview_deleted",
    ]


def test_updating_an_interview_another_request_just_deleted_is_404(
    client: TestClient, before_write: BeforeWrite
) -> None:
    application = track(client, ACME)
    interview = schedule(client, application)

    before_write(interview_service, delete_interview_row(application, interview["id"], 3))
    response = client.patch(f"/interviews/{interview['id']}", json={"status": "completed"})

    assert response.status_code == 404, response.text
    assert response.json() == {"detail": "interview not found"}
    assert timeline(client, application)[-1]["event_type"] == "interview_deleted"


def test_an_update_that_loses_a_race_is_409_and_changes_nothing(
    client: TestClient, rival: Callable[[RivalWrite], None]
) -> None:
    application = track(client, ACME)
    interview = schedule(client, application)

    def note(other: Session) -> None:
        other.add(rival_event(application, 3, "note_added", note="theirs"))

    rival(note)
    response = client.patch(
        f"/interviews/{interview['id']}", json={"status": "completed", "outcome": "advanced"}
    )

    assert response.status_code == 409, response.text
    assert response.json() == CONCURRENT_UPDATE
    current = client.get(f"/interviews/{interview['id']}").json()
    assert (current["status"], current["sequence"]) == ("scheduled", 0)


# ---------------------------------------------------------------------------
# Upcoming / past windows with an injected clock across a DST change
# ---------------------------------------------------------------------------


def test_upcoming_window_counts_local_calendar_days_across_the_fall_back(
    client: TestClient, pin_now: Callable[[datetime], None]
) -> None:
    pin_now(BEFORE_FALL_BACK)
    application = track(client, ACME)
    other = track(client, HOOLI)
    earlier = schedule(client, application, starts_at="2026-10-29T11:00")
    first = schedule(client, application, starts_at="2026-10-30T09:00")
    after_change = schedule(client, other, starts_at="2026-11-03T09:00")
    late_last_day = schedule(client, application, starts_at="2026-11-04T23:30")
    next_day = schedule(client, application, starts_at="2026-11-05T00:30")
    cancelled = schedule(client, other, starts_at="2026-11-02T09:00", status="cancelled")

    week = client.get("/interviews", params={"days": 7, "timezone": LA})
    unbounded = client.get("/interviews")

    assert week.status_code == 200, week.text
    assert ids(week.json()) == [first["id"], after_change["id"], late_last_day["id"]]
    assert week.headers["x-total-count"] == "3"
    assert week.headers["x-window-start"] == "2026-10-29T19:00:00Z"
    # Midnight after seven local days is PST (UTC-8): 08:00Z, not the 07:00Z of 7 x 24 h.
    assert week.headers["x-window-end"] == "2026-11-05T08:00:00Z"
    assert [item["local_start"] for item in week.json()] == [
        "2026-10-30T09:00-07:00",
        "2026-11-03T09:00-08:00",
        "2026-11-04T23:30-08:00",
    ]
    assert ids(unbounded.json()) == [
        first["id"],
        after_change["id"],
        late_last_day["id"],
        next_day["id"],
    ]
    assert "x-window-end" not in unbounded.headers
    assert cancelled["id"] not in ids(unbounded.json())
    assert earlier["id"] not in ids(unbounded.json())


def test_past_and_all_windows_and_filters(
    client: TestClient, pin_now: Callable[[datetime], None]
) -> None:
    pin_now(BEFORE_FALL_BACK)
    application = track(client, ACME)
    other = track(client, HOOLI)
    sam = contact(client, "Sam Lee")
    old = schedule(client, application, starts_at="2026-10-20T09:00", status="completed")
    yesterday = schedule(client, other, starts_at="2026-10-28T09:00", kind="phone")
    upcoming = schedule(client, other, starts_at="2026-11-02T09:00", interviewer_contact_ids=[sam])
    cancelled = schedule(client, application, starts_at="2026-11-03T09:00", status="cancelled")

    past = client.get("/interviews", params={"when": "past"}).json()
    past_two_days = client.get("/interviews", params={"when": "past", "days": 2, "timezone": LA})
    everything = client.get("/interviews", params={"when": "all"}).json()
    by_status = client.get("/interviews", params={"when": "all", "status": "cancelled"}).json()
    by_kind = client.get("/interviews", params={"when": "all", "kind": "phone"}).json()
    by_contact = client.get("/interviews", params={"when": "all", "contact_id": sam}).json()
    by_application = client.get(
        "/interviews", params={"when": "all", "application_id": application}
    ).json()
    upcoming_cancelled = client.get("/interviews", params={"status": "cancelled"}).json()

    assert ids(past) == [yesterday["id"], old["id"]]
    assert ids(past_two_days.json()) == [yesterday["id"]]
    assert past_two_days.headers["x-window-start"] == "2026-10-28T07:00:00Z"
    assert ids(everything) == [old["id"], yesterday["id"], upcoming["id"], cancelled["id"]]
    assert ids(by_status) == [cancelled["id"]]
    assert ids(by_kind) == [yesterday["id"]]
    assert ids(by_contact) == [upcoming["id"]]
    assert ids(by_application) == [old["id"], cancelled["id"]]
    assert upcoming_cancelled == []


def test_archived_applications_are_hidden_unless_asked_for_and_paging_works(
    client: TestClient, pin_now: Callable[[datetime], None]
) -> None:
    pin_now(BEFORE_FALL_BACK)
    application = track(client, ACME)
    archived = track(client, HOOLI)
    kept = [schedule(client, application, starts_at=f"2026-11-0{day}T09:00") for day in (2, 3, 4)]
    hidden = schedule(client, archived, starts_at="2026-11-02T10:00")
    client.post(f"/applications/{archived}/archive")

    default = client.get("/interviews", params={"limit": 2, "offset": 1})
    included = client.get("/interviews", params={"include_archived": "true"}).json()

    assert default.headers["x-total-count"] == "3"
    assert ids(default.json()) == [kept[1]["id"], kept[2]["id"]]
    assert hidden["id"] in ids(included)
    assert client.get("/interviews", params={"limit": 501}).status_code == 422


# ---------------------------------------------------------------------------
# Exports and the calendar feed
# ---------------------------------------------------------------------------


def test_csv_export_is_injection_safe_and_json_matches_the_api(client: TestClient) -> None:
    application = track(client, HOSTILE)
    sam = contact(client, "@Sam Lee", title="=cmd|' /C calc'!A0")
    created = schedule(
        client,
        application,
        title="+SUM(1,2)",
        location="-1 Main St",
        notes='=HYPERLINK("https://evil.example")',
        interviewer_contact_ids=[sam],
    )

    response = client.get("/interviews/export")
    as_json = client.get("/interviews/export", params={"format": "json"})

    assert response.status_code == 200
    assert response.headers["content-type"] == "text/csv; charset=utf-8"
    assert response.headers["x-total-count"] == "1"
    assert response.headers["content-disposition"].startswith('attachment; filename="interviews-')
    header, row = list(csv.reader(io.StringIO(response.text)))
    assert tuple(header) == INTERVIEW_CSV_COLUMNS
    record = dict(zip(header, row, strict=True))
    assert record["job_title"].startswith("'=HYPERLINK")
    assert record["title"] == "'+SUM(1,2)"
    assert record["location"] == "'-1 Main St"
    assert record["notes"].startswith("'=HYPERLINK")
    assert record["interviewers"] == "'@Sam Lee (=cmd|' /C calc'!A0)"
    assert record["local_start"] == "2026-12-10T10:00-08:00"
    assert '"=' not in response.text and '"+' not in response.text
    assert as_json.headers["content-type"] == "application/json"
    assert json.loads(as_json.text) == [client.get(f"/interviews/{created['id']}").json()]


def unfold(body: str) -> str:
    """Undo RFC 5545 line folding."""

    return body.replace("\r\n ", "")


def uids_by_interview(body: str) -> dict[int, str]:
    """Each event's UID keyed by the interview its description links to (order-free)."""

    uids: dict[int, str] = {}
    for event in unfold(body).split("BEGIN:VEVENT")[1:]:
        uid = next(line for line in event.split("\r\n") if line.startswith("UID:"))
        link = re.search(r"Interview: http://testserver/interviews/(\d+)", event)
        assert link is not None
        uids[int(link.group(1))] = uid
    return uids


def test_calendar_feed_folds_escapes_and_keeps_uids_stable(
    client: TestClient, pin_now: Callable[[datetime], None]
) -> None:
    # Between the two rounds: the reschedule below moves the first one from past to
    # upcoming, so the nearest-first feed lists the events in another order afterwards.
    pin_now(datetime(2026, 12, 10, 19, 0, tzinfo=UTC))
    application = track(client, ACME, notes="private application notes")
    sam = contact(client, "Sam Lee", email="sam@acme.example", phone="+1 415 867 5309")
    created = schedule(
        client,
        application,
        title="Pairing; refactor, review",
        location="Acme HQ, Room 4; badge at desk",
        meeting_url="https://meet.example.com/abc",
        interviewer_contact_ids=[sam],
        notes="secret interview notes",
    )
    called_off = schedule(client, application, starts_at="2026-12-12T09:00", status="cancelled")

    before = client.get("/interviews/calendar.ics")
    client.patch(f"/interviews/{created['id']}", json={"starts_at": "2026-12-11T09:30"})
    after = client.get("/interviews/calendar.ics")

    assert before.status_code == 200
    assert before.headers["content-type"] == "text/calendar; charset=utf-8"
    body = after.text
    assert all(len(line.encode()) <= 75 for line in body.split("\r\n"))
    assert "\n" not in body.replace("\r\n", "")
    unfolded = unfold(body)
    events = unfolded.split("BEGIN:VEVENT")[1:]
    first = next(event for event in events if "Pairing" in event)
    cancelled = next(event for event in events if event is not first)
    assert "SUMMARY:Technical interview (round 1): Pairing\\; refactor\\, review - Senior " in first
    assert "LOCATION:Acme HQ\\, Room 4\\; badge at desk" in first
    assert "DTSTART:20261211T173000Z" in first and "DTEND:20261211T183000Z" in first
    assert "Local time: 2026-12-11T09:30-08:00 to 2026-12-11T10:30-08:00 (America/Los_Angeles)" in (
        first.replace("\\n", "\n")
    )
    assert "STATUS:CONFIRMED" in first and "TRANSP:OPAQUE" in first
    assert "SEQUENCE:1" in first
    assert "URL:https://meet.example.com/abc" in first
    assert "STATUS:CANCELLED" in cancelled and "TRANSP:TRANSPARENT" in cancelled
    for private in ("secret interview notes", "private application notes", "sam@acme", "867"):
        assert private not in unfolded
    uids = uids_by_interview(before.text)
    assert uids_by_interview(after.text) == uids
    assert set(uids) == {created["id"], called_off["id"]}
    assert len(set(uids.values())) == 2
    assert f"/interviews/{called_off['id']}" in cancelled


def test_calendar_and_export_take_the_list_filters(
    client: TestClient, pin_now: Callable[[datetime], None]
) -> None:
    pin_now(BEFORE_FALL_BACK)
    application = track(client, ACME)
    schedule(client, application, starts_at="2026-10-20T09:00", status="completed")
    schedule(client, application, starts_at="2026-11-02T09:00")

    upcoming_feed = client.get("/interviews/calendar.ics", params={"when": "upcoming"}).text
    full_feed = client.get("/interviews/calendar.ics").text
    past_export = client.get("/interviews/export", params={"when": "past", "format": "json"})

    assert upcoming_feed.count("BEGIN:VEVENT") == 1
    assert full_feed.count("BEGIN:VEVENT") == 2
    assert [item["status"] for item in past_export.json()] == ["completed"]
    assert client.get("/interviews/export", params={"format": "xml"}).status_code == 422


def test_starts_are_bounded_by_the_injected_clock(
    client: TestClient, pin_now: Callable[[datetime], None]
) -> None:
    pin_now(datetime(2026, 1, 1, tzinfo=UTC))
    application = track(client, ACME)

    too_far = client.post(
        f"/applications/{application}/interviews",
        json={"kind": "phone", "starts_at": "2028-01-02T00:00:00Z"},
    )
    pin_now(utc_now() + timedelta(days=1))
    fine = client.post(
        f"/applications/{application}/interviews",
        json={"kind": "phone", "starts_at": "2028-01-02T00:00:00Z"},
    )

    assert too_far.status_code == 422
    assert fine.status_code == 201, fine.text


def test_ids_of_deleted_interviews_are_never_reused(client: TestClient) -> None:
    application = track(client, ACME)
    schedule(client, application)
    deleted = schedule(client, application, starts_at="2026-12-11T10:00")
    link = f"http://testserver/interviews/{deleted['id']}"
    deleted_uid = f"UID:{uuid.uuid5(uuid.NAMESPACE_URL, link)}@agentic-career-search"
    assert deleted_uid in unfold(client.get("/interviews/calendar.ics").text)
    client.delete(f"/interviews/{deleted['id']}")

    replacement = schedule(client, application, starts_at="2026-12-12T10:00")

    assert replacement["id"] == deleted["id"] + 1
    assert deleted_uid not in unfold(client.get("/interviews/calendar.ics").text)


def test_a_naive_start_is_read_in_the_zone_another_request_just_set(
    client: TestClient, before_write: BeforeWrite
) -> None:
    application = track(client, ACME)
    interview = schedule(client, application)

    def move_to_berlin(other: Session) -> None:
        row = other.get(Interview, interview["id"])
        assert row is not None
        row.timezone, row.sequence = "Europe/Berlin", 1
        changes = {"timezone": {"from": LA, "to": "Europe/Berlin"}}
        other.add(rival_event(application, 3, "interview_updated", changes=changes))

    before_write(interview_service, move_to_berlin)
    response = client.patch(
        f"/interviews/{interview['id']}", json={"starts_at": "2026-12-11T09:00"}
    )

    assert response.status_code == 200, response.text
    moved = response.json()
    assert (moved["timezone"], moved["starts_at"]) == ("Europe/Berlin", "2026-12-11T08:00:00Z")
    assert moved["local_start"] == "2026-12-11T09:00+01:00"


def test_scheduling_with_an_interviewer_another_request_deletes_meanwhile_is_404(
    client: TestClient, rival: Callable[[RivalWrite], None]
) -> None:
    application = track(client, ACME)
    sam = contact(client, "Sam Lee")

    rival(lambda other: other.execute(delete(Contact).where(Contact.id == sam)))
    response = client.post(
        f"/applications/{application}/interviews",
        json={
            "kind": "phone",
            "starts_at": "2026-12-10T10:00:00Z",
            "interviewer_contact_ids": [sam],
        },
    )

    assert response.status_code == 404, response.text
    assert response.json() == {"detail": f"interviewer contact {sam} not found"}
    assert client.get(f"/applications/{application}/interviews").json() == []
    assert [event["event_type"] for event in timeline(client, application)] == ["tracked"]


def test_a_capped_calendar_keeps_upcoming_rounds_and_drops_the_oldest_history(
    client: TestClient, pin_now: Callable[[datetime], None]
) -> None:
    pin_now(BEFORE_FALL_BACK)
    application = track(client, ACME)
    oldest = schedule(client, application, starts_at="2026-09-01T09:00", status="completed")
    older = schedule(client, application, starts_at="2026-10-01T09:00", status="completed")
    upcoming = schedule(client, application, starts_at="2026-11-02T09:00")

    feed = unfold(client.get("/interviews/calendar.ics", params={"limit": 2}).text)

    assert feed.count("BEGIN:VEVENT") == 2
    assert f"/interviews/{upcoming['id']}" in feed
    assert f"/interviews/{older['id']}" in feed
    assert f"/interviews/{oldest['id']}" not in feed


def test_the_scheduling_event_records_every_initial_value(client: TestClient) -> None:
    application = track(client, ACME, stage="interview")
    created = schedule(
        client,
        application,
        kind="final",
        title="Offer chat",
        duration_minutes=30,
        location="Acme HQ",
        meeting_url="https://meet.example.com/final",
        status="completed",
        outcome="offer",
    )

    scheduled = timeline(client, application)[-1]

    assert scheduled["changes"] == {
        "interview_id": created["id"],
        "round": 1,
        "kind": "final",
        "title": "Offer chat",
        "starts_at": "2026-12-10T18:00:00Z",
        "timezone": LA,
        "duration_minutes": 30,
        "location": "Acme HQ",
        "meeting_url": "https://meet.example.com/final",
        "status": "completed",
        "outcome": "offer",
    }
    client.delete(f"/interviews/{created['id']}")
    deleted = timeline(client, application)[-1]
    assert deleted["changes"]["outcome"] == "offer"


def test_an_out_of_range_start_in_a_patch_is_422(client: TestClient) -> None:
    interview = schedule(client, track(client, ACME))

    response = client.patch(
        f"/interviews/{interview['id']}", json={"starts_at": "2099-01-01T00:00:00Z"}
    )

    assert response.status_code == 422, response.text
    [error] = response.json()["detail"]
    assert (error["type"], error["loc"]) == ("starts_at_range", ["body", "starts_at"])


def test_a_capped_calendar_keeps_the_nearest_upcoming_rounds_first(
    client: TestClient, pin_now: Callable[[datetime], None]
) -> None:
    pin_now(BEFORE_FALL_BACK)
    application = track(client, ACME)
    schedule(client, application, starts_at="2026-10-01T09:00", status="completed")
    later = schedule(client, application, starts_at="2026-11-20T09:00")
    schedule(client, application, starts_at="2026-12-20T09:00")
    tomorrow = schedule(client, application, starts_at="2026-10-30T09:00")

    feed = unfold(client.get("/interviews/calendar.ics", params={"limit": 2}).text)

    assert f"/interviews/{tomorrow['id']}" in feed
    assert f"/interviews/{later['id']}" in feed
    assert feed.count("BEGIN:VEVENT") == 2


def test_calendar_last_modified_follows_interviewer_and_stage_changes(
    client: TestClient, pin_now: Callable[[datetime], None]
) -> None:
    application = track(client, ACME, stage="applied")
    sam = contact(client, "Sam Lee", title="Engineer")
    pin_now(datetime(2027, 1, 4, 9, 0, tzinfo=UTC))
    schedule(client, application, starts_at="2027-01-20T10:00", interviewer_contact_ids=[sam])
    pin_now(datetime(2027, 1, 5, 9, 0, tzinfo=UTC))
    client.patch(f"/contacts/{sam}", json={"title": "Staff Engineer"})

    feed = unfold(client.get("/interviews/calendar.ics").text)

    assert "LAST-MODIFIED:20270105T090000Z" in feed
    assert "Interviewers: Sam Lee (Staff Engineer)" in feed.replace("\\n", "\n")


def test_automatic_rounds_stop_at_the_limit(client: TestClient) -> None:
    application = track(client, ACME)
    schedule(client, application, round=50)

    response = client.post(
        f"/applications/{application}/interviews",
        json={"kind": "phone", "starts_at": "2026-12-10T10:00:00Z"},
    )

    assert response.status_code == 422, response.text
    assert response.json()["detail"][0]["type"] == "round_limit"
    assert len(client.get(f"/applications/{application}/interviews").json()) == 1


def test_local_times_keep_the_seconds_of_the_start(client: TestClient) -> None:
    created = schedule(client, track(client, ACME), starts_at="2026-12-10T10:00:45")

    assert created["starts_at"] == "2026-12-10T18:00:45Z"
    assert (created["local_start"], created["local_end"]) == (
        "2026-12-10T10:00:45-08:00",
        "2026-12-10T11:00:45-08:00",
    )
