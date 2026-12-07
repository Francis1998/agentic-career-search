"""Unit tests for interview time handling, stage suggestions and the calendar renderer."""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from autoapply_agent.db.models import (
    Application,
    Contact,
    Interview,
    InterviewOutcome,
    InterviewStatus,
    Job,
)
from autoapply_agent.services.application_export import render_follow_up_calendar
from autoapply_agent.services.application_stages import ApplicationStage
from autoapply_agent.services.interview_export import render_interview_calendar
from autoapply_agent.services.interviews import (
    InterviewRecord,
    InterviewWhen,
    LocalTimeError,
    StageSuggestion,
    interview_window,
    outcome_problem,
    resolve_start,
    stage_suggestion,
)

LA = ZoneInfo("America/Los_Angeles")
BERLIN = ZoneInfo("Europe/Berlin")
CREATED = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


def test_resolve_start_reads_naive_times_in_the_zone() -> None:
    assert resolve_start(datetime(2026, 12, 10, 10, 0), LA) == datetime(
        2026, 12, 10, 18, 0, tzinfo=UTC
    )
    assert resolve_start(datetime(2026, 7, 10, 10, 0), LA) == datetime(
        2026, 7, 10, 17, 0, tzinfo=UTC
    )
    aware = datetime(2026, 12, 10, 10, 0, tzinfo=BERLIN)
    assert resolve_start(aware, LA) == datetime(2026, 12, 10, 9, 0, tzinfo=UTC)


def test_resolve_start_refuses_the_spring_forward_gap_and_takes_the_first_repeat() -> None:
    with pytest.raises(
        LocalTimeError, match="2027-03-14T02:30 does not exist in America/Los_Angeles"
    ):
        resolve_start(datetime(2027, 3, 14, 2, 30), LA)
    with pytest.raises(LocalTimeError):
        resolve_start(datetime(2027, 3, 28, 2, 15), BERLIN)
    repeated = resolve_start(datetime(2026, 11, 1, 1, 30), LA)
    assert repeated == datetime(2026, 11, 1, 8, 30, tzinfo=UTC)


@pytest.mark.parametrize(
    ("now", "when", "days", "expected"),
    [
        # Fall back: seven local days from Thursday 2026-10-29 end at PST midnight (08:00Z).
        (
            datetime(2026, 10, 29, 19, 0, tzinfo=UTC),
            InterviewWhen.UPCOMING,
            7,
            (datetime(2026, 10, 29, 19, 0, tzinfo=UTC), datetime(2026, 11, 5, 8, 0, tzinfo=UTC)),
        ),
        # Spring forward: the window ends at PDT midnight (07:00Z), 167 hours after 08:00Z.
        (
            datetime(2027, 3, 10, 20, 0, tzinfo=UTC),
            InterviewWhen.UPCOMING,
            7,
            (datetime(2027, 3, 10, 20, 0, tzinfo=UTC), datetime(2027, 3, 17, 7, 0, tzinfo=UTC)),
        ),
        # Past, one day: since local midnight of today (Saturday 2026-10-31, PDT).
        (
            datetime(2026, 11, 1, 6, 0, tzinfo=UTC),
            InterviewWhen.PAST,
            1,
            (datetime(2026, 10, 31, 7, 0, tzinfo=UTC), datetime(2026, 11, 1, 6, 0, tzinfo=UTC)),
        ),
        (datetime(2026, 11, 1, 6, 0, tzinfo=UTC), InterviewWhen.ALL, None, (None, None)),
        (
            datetime(2026, 11, 1, 6, 0, tzinfo=UTC),
            InterviewWhen.UPCOMING,
            None,
            (datetime(2026, 11, 1, 6, 0, tzinfo=UTC), None),
        ),
    ],
)
def test_interview_window_counts_local_calendar_days(
    now: datetime,
    when: InterviewWhen,
    days: int | None,
    expected: tuple[datetime | None, datetime | None],
) -> None:
    assert interview_window(when, now, days=days, zone=LA) == expected


def test_all_with_days_spans_both_directions() -> None:
    now = datetime(2026, 10, 29, 19, 0, tzinfo=UTC)

    start, end = interview_window(InterviewWhen.ALL, now, days=2, zone=LA)

    assert start == datetime(2026, 10, 28, 7, 0, tzinfo=UTC)
    assert end == datetime(2026, 10, 31, 7, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("stage", "status", "outcome", "expected"),
    [
        ("saved", "scheduled", "pending", ("interview", ("applied", "interview"))),
        ("applied", "rescheduled", "pending", ("interview", ("interview",))),
        ("applied", "completed", "advanced", ("interview", ("interview",))),
        ("interview", "completed", "advanced", None),
        ("offer", "scheduled", "pending", None),
        ("interview", "completed", "offer", ("offer", ("offer",))),
        ("saved", "completed", "offer", ("offer", ("applied", "interview", "offer"))),
        ("offer", "cancelled", "rejected", ("rejected", ("rejected",))),
        ("applied", "cancelled", "pending", None),
        ("applied", "no_show", "pending", None),
        ("accepted", "completed", "offer", None),
        ("rejected", "scheduled", "pending", None),
    ],
)
def test_stage_suggestions_follow_the_state_machine(
    stage: str,
    status: str,
    outcome: str,
    expected: tuple[str, tuple[str, ...]] | None,
) -> None:
    suggestion = stage_suggestion(
        ApplicationStage(stage), InterviewStatus(status), InterviewOutcome(outcome)
    )

    if expected is None:
        assert suggestion is None
    else:
        target, path = expected
        assert suggestion == StageSuggestion(
            ApplicationStage(stage),
            ApplicationStage(target),
            tuple(ApplicationStage(item) for item in path),
        )


def test_decided_outcomes_need_a_matching_status() -> None:
    assert outcome_problem(InterviewStatus.SCHEDULED, InterviewOutcome.PENDING) is None
    assert outcome_problem(InterviewStatus.COMPLETED, InterviewOutcome.OFFER) is None
    assert outcome_problem(InterviewStatus.CANCELLED, InterviewOutcome.REJECTED) is None
    assert outcome_problem(InterviewStatus.RESCHEDULED, InterviewOutcome.REJECTED) == (
        "outcome rejected needs status cancelled or completed or no_show "
        "(the interview is rescheduled)"
    )


def _record(
    interview_id: int, *, title: str | None, status: str = "scheduled", zone: str = "Asia/Tokyo"
) -> InterviewRecord:
    """An in-memory interview of a job with a long, multi-byte title."""

    job = Job(
        id=1,
        run_id="run-a",
        title="Ingénieur logiciel — plateforme données 日本語チーム (Python, Kubernetes)",
        company="Société Générale; Tokyo\\Paris",
        url="https://jobs.example.com/1",
        score=0.9,
        plan_steps=[],
        created_at=CREATED,
    )
    application = Application(id=3, job_id=1, stage="interview", archived=False)
    interview = Interview(
        id=interview_id,
        application_id=3,
        round=2,
        kind="panel",
        title=title,
        starts_at=datetime(2026, 12, 10, 1, 0, tzinfo=UTC),
        timezone=zone,
        duration_minutes=45,
        location="Shibuya, Tokyo\nFloor 12",
        meeting_url="javascript:alert(1)",
        status=status,
        outcome="pending",
        notes="never in the feed",
        sequence=3,
        created_at=CREATED,
        updated_at=CREATED,
    )
    interviewer = Contact(id=5, name="Kenji Sato", title="Staff Engineer", email="k@example.com")
    return InterviewRecord(interview, application, job, [interviewer])


def _render(*records: InterviewRecord) -> str:
    return render_interview_calendar(
        records,
        calendar_name="Career, search; interviews",
        generated_at=datetime(2026, 12, 6, 12, 0, tzinfo=UTC),
        interview_url=lambda interview_id: f"http://localhost:8000/interviews/{interview_id}",
        application_url=lambda application_id: (
            f"http://localhost:8000/applications/{application_id}"
        ),
    ).decode("utf-8")


def test_calendar_folds_multi_byte_lines_and_escapes_text() -> None:
    body = _render(_record(1, title="Panel: design, scale; trade-offs \\ risks"))

    lines = body.split("\r\n")
    assert all(len(line.encode("utf-8")) <= 75 for line in lines)
    assert body.endswith("END:VCALENDAR\r\n")
    unfolded = body.replace("\r\n ", "")
    assert "X-WR-CALNAME:Career\\, search\\; interviews" in unfolded
    assert (
        "SUMMARY:Panel interview (round 2): Panel: design\\, scale\\; trade-offs \\\\ risks - "
        "Ingénieur logiciel — plateforme données 日本語チーム (Python\\, Kubernetes) at "
        "Société Générale\\; Tokyo\\\\Paris"
    ) in unfolded
    assert "LOCATION:Shibuya\\, Tokyo\\nFloor 12" in unfolded
    assert "DTSTART:20261210T010000Z" in unfolded
    assert "DTEND:20261210T014500Z" in unfolded
    assert "Local time: 2026-12-10T10:00+09:00 to 2026-12-10T10:45+09:00 (Asia/Tokyo)" in (
        unfolded.replace("\\n", "\n")
    )
    assert "SEQUENCE:3" in unfolded
    assert "javascript" not in unfolded
    assert "URL:" not in unfolded
    assert "never in the feed" not in unfolded
    assert "k@example.com" not in unfolded
    assert "Interviewers: Kenji Sato (Staff Engineer)" in unfolded.replace("\\n", "\n")
    for line in unfolded.split("\r\n"):
        if line.startswith(("SUMMARY:", "LOCATION:", "DESCRIPTION:")):
            assert "\n" not in line


def test_calendar_uids_are_stable_per_interview_url() -> None:
    first = _render(_record(1, title=None))
    renamed = _render(_record(1, title="Renamed", status="cancelled", zone="Europe/Berlin"))
    other = _render(_record(2, title=None))

    def uids(body: str) -> list[str]:
        return [line for line in body.split("\r\n") if line.startswith("UID:")]

    assert uids(first) == uids(renamed)
    assert uids(first) != uids(other)
    assert uids(first)[0].endswith("@agentic-career-search")
    assert "STATUS:CANCELLED" in renamed and "TRANSP:TRANSPARENT" in renamed
    assert "STATUS:CONFIRMED" in first and "TRANSP:OPAQUE" in first


def test_calendars_never_publish_posting_links_with_credentials() -> None:
    record = _record(1, title=None)
    record.job.url = "https://feed-user:s3cret@jobs.example.com/1"
    application = Application(
        id=3,
        job_id=1,
        stage="applied",
        archived=False,
        next_action_at=datetime(2026, 12, 9, 17, 0, tzinfo=UTC),
        next_action="Check in",
        created_at=CREATED,
        updated_at=CREATED,
    )

    interview_feed = _render(record)
    follow_up_feed = render_follow_up_calendar(
        [(application, record.job)],
        calendar_name="follow-ups",
        generated_at=CREATED,
        application_url=lambda item: f"http://localhost:8000/applications/{item.id}",
        revisions={},
    ).decode("utf-8")

    for feed in (interview_feed, follow_up_feed):
        unfolded = feed.replace("\r\n ", "")
        assert "s3cret" not in unfolded
        assert "Posting:" not in unfolded


_NO_TZ_DATABASE_SCRIPT = """
import sys

from fastapi.testclient import TestClient

from autoapply_agent.core.config import Settings
from autoapply_agent.main import create_app

settings = Settings(DATABASE_URL=sys.argv[1], ENABLE_WORKER=False, ENVIRONMENT="test")
with TestClient(create_app(settings)) as client:
    for path in ("/interviews", "/interviews?days=7&timezone=UTC", "/interviews/calendar.ics"):
        print(path, client.get(path).status_code)
"""


def test_the_api_starts_and_serves_utc_without_a_time_zone_database(tmp_path: Path) -> None:
    empty_tz_path = tmp_path / "no-zoneinfo"
    empty_tz_path.mkdir()
    environment = {
        **os.environ,
        "PYTHONTZPATH": str(empty_tz_path),
        "PYTHONPATH": str(Path(__file__).resolve().parents[2] / "src"),
    }
    database_url = f"sqlite+aiosqlite:///{tmp_path / 'no-tz.db'}"

    result = subprocess.run(
        [sys.executable, "-c", _NO_TZ_DATABASE_SCRIPT, database_url],
        capture_output=True,
        text=True,
        env=environment,
        timeout=120,
        check=False,
    )

    assert result.returncode == 0, result.stderr[-2000:]
    assert result.stdout.split() == [
        "/interviews",
        "200",
        "/interviews?days=7&timezone=UTC",
        "200",
        "/interviews/calendar.ics",
        "200",
    ]
