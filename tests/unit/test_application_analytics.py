"""Job-search analytics: hand-computed fixtures over real tracker writes.

The fixture replays stage paths through the tracker service with injected clocks (so
the ``application_events`` rows are exactly what the API writes) and adds two
out-of-band histories the state machine forbids (a backward move and an application
reopened after a rejection) to show the analytics stay well-defined on any history.

Day offsets are from ``BASE`` (Monday 2026-11-02 09:00 UTC, ISO week 45); the report is
taken ``as_of`` day 20 unless a test says otherwise:

====  ===========================================  ==========================================
app   stage path (day)                             notes
====  ===========================================  ==========================================
A     saved 0, applied 1, interview 4, offer 10,   Acme Robotics · remote · 0.9 · greenhouse
      accepted 12                                  · pay stated
B     applied 0 (applied_at -2), rejected 5        Globex · New York · 0.7 · lever
C     interview 2, rejected 9                      Initech · Remote - EU · 0.5 · greenhouse
                                                   · pay stated (tracked past applied)
D     saved 0, applied 3                           Acme Robotics, Inc. · Austin · 0.85 · no
                                                   source (awaiting a response)
E     saved 1, rejected 2                          Hooli · remote · 0.6 · lever · pay stated
F     saved 0, applied 1, interview 3, applied 6   Globex Corp · Berlin · 0.7 · greenhouse
                                                   (backward move, out of band)
G     saved 0, applied 1, rejected 2, applied 8,   Vandelay · remote · 0.9 · lever · pay
      interview 9                                  stated (reopened, out of band)
H     rejected 0                                   Pied Piper · remote · 0.4 · no source
J     saved 0, applied 2, archived 3               Soylent (archived: hidden by default)
K     saved 25                                     tracked after day 20
====  ===========================================  ==========================================
"""

from __future__ import annotations

import importlib.util
import sqlite3
import time
from collections.abc import AsyncIterator
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from sqlalchemy import event, func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from autoapply_agent.core.config import Settings
from autoapply_agent.db.base import Base
from autoapply_agent.db.models import (
    Application,
    ApplicationEvent,
    Job,
    Run,
    RunSchedule,
    RunStatus,
    SourceConfig,
    SourceType,
)
from autoapply_agent.db.session import create_engine, create_session_factory
from autoapply_agent.schemas.application_analytics import ApplicationAnalyticsRead, RateRead
from autoapply_agent.services.application_analytics import (
    AnalyticsOptions,
    StageEntry,
    TrackedHistory,
    application_analytics,
    build_report,
    percentile,
    rate,
    wilson_interval,
)
from autoapply_agent.services.application_stages import ApplicationStage
from autoapply_agent.services.application_tracker import (
    ApplicationFilters,
    ApplicationPatch,
    set_archived,
    track_job,
    update_application,
)

S = ApplicationStage
DEMO_SEEDER = Path(__file__).resolve().parents[2] / "scripts" / "seed_analytics_demo.py"
BASE = datetime(2026, 11, 2, 9, 0, tzinfo=UTC)
AS_OF_DAY = 20


def day(offset: float) -> datetime:
    """``BASE`` plus ``offset`` days."""

    return BASE + timedelta(days=offset)


@dataclass(frozen=True)
class SeedJob:
    """A captured job of the fixture."""

    name: str
    company: str
    location: str
    score: float
    source_config_id: int | None
    pay: bool


JOBS = (
    SeedJob("A", "Acme Robotics", "Remote", 0.9, 1, True),
    SeedJob("B", "Globex", "New York, NY", 0.7, 2, False),
    SeedJob("C", "Initech", "Remote - EU", 0.5, 1, True),
    SeedJob("D", "Acme Robotics, Inc.", "Austin, TX", 0.85, None, False),
    SeedJob("E", "Hooli", "Remote", 0.6, 2, True),
    SeedJob("F", "Globex Corp", "Berlin", 0.7, 1, False),
    SeedJob("G", "Vandelay", "Remote", 0.9, 2, True),
    SeedJob("H", "Pied Piper", "Remote", 0.4, None, False),
    SeedJob("J", "Soylent", "Remote", 0.9, 1, True),
    SeedJob("K", "Wonka", "Remote", 0.9, 1, True),
)


async def seed_jobs(session: AsyncSession, jobs: tuple[SeedJob, ...]) -> dict[str, int]:
    """Insert sources, a run and ``jobs``; return job ids by name."""

    session.add_all(
        [
            SourceConfig(id=1, name="gh", source_type="greenhouse", base_url="https://g.io"),
            SourceConfig(id=2, name="lv", source_type="lever", base_url="https://l.co"),
            Run(id="run-1", status=RunStatus.COMPLETED.value, query="python"),
        ]
    )
    await session.flush()
    ids: dict[str, int] = {}
    for job in jobs:
        row = Job(
            run_id="run-1",
            source_config_id=job.source_config_id,
            title=f"Engineer {job.name}",
            company=job.company,
            location=job.location,
            url=f"https://jobs.example/{job.name}",
            score=job.score,
            plan_steps=["Review fit"],
            raw={},
            salary_min_annual=150_000 if job.pay else None,
            salary_max_annual=180_000 if job.pay else None,
            salary_currency="USD" if job.pay else None,
            salary_interval="year" if job.pay else None,
            created_at=BASE - timedelta(days=7),
        )
        session.add(row)
        await session.flush()
        ids[job.name] = row.id
    return ids


async def replay(
    session: AsyncSession,
    job_id: int,
    steps: list[tuple[float, ApplicationStage]],
    *,
    applied_at: datetime | None = None,
) -> Application:
    """Track a job and move it through ``steps`` with the tracker (legal moves only)."""

    first_day, first_stage = steps[0]
    application, _ = await track_job(
        session, job_id, now=day(first_day), stage=first_stage, applied_at=applied_at
    )
    for offset, stage in steps[1:]:
        await update_application(
            session, application, ApplicationPatch(stage=stage), now=day(offset)
        )
    return application


async def force_move(
    session: AsyncSession, application: Application, stage: ApplicationStage, offset: float
) -> None:
    """Record a move the state machine forbids, as an out-of-band edit would."""

    sequence = await session.scalar(
        select(func.max(ApplicationEvent.sequence)).where(
            ApplicationEvent.application_id == application.id
        )
    )
    session.add(
        ApplicationEvent(
            application_id=application.id,
            sequence=int(sequence or 0) + 1,
            event_type="stage_changed",
            from_stage=application.stage,
            to_stage=stage.value,
            created_at=day(offset),
        )
    )
    application.stage = stage.value
    application.stage_changed_at = day(offset)
    await session.flush()


async def seed_fixture(session: AsyncSession) -> dict[str, int]:
    """Write the module docstring's histories; return application ids by name."""

    jobs = await seed_jobs(session, JOBS)
    apps: dict[str, Application] = {}
    apps["A"] = await replay(
        session,
        jobs["A"],
        [(0, S.SAVED), (1, S.APPLIED), (4, S.INTERVIEW), (10, S.OFFER), (12, S.ACCEPTED)],
    )
    apps["B"] = await replay(
        session, jobs["B"], [(0, S.APPLIED), (5, S.REJECTED)], applied_at=day(-2)
    )
    apps["C"] = await replay(session, jobs["C"], [(2, S.INTERVIEW), (9, S.REJECTED)])
    apps["D"] = await replay(session, jobs["D"], [(0, S.SAVED), (3, S.APPLIED)])
    apps["E"] = await replay(session, jobs["E"], [(1, S.SAVED), (2, S.REJECTED)])
    apps["F"] = await replay(session, jobs["F"], [(0, S.SAVED), (1, S.APPLIED), (3, S.INTERVIEW)])
    await force_move(session, apps["F"], S.APPLIED, 6)
    apps["G"] = await replay(session, jobs["G"], [(0, S.SAVED), (1, S.APPLIED), (2, S.REJECTED)])
    await force_move(session, apps["G"], S.APPLIED, 8)
    await force_move(session, apps["G"], S.INTERVIEW, 9)
    apps["H"] = await replay(session, jobs["H"], [(0, S.REJECTED)])
    apps["J"] = await replay(session, jobs["J"], [(0, S.SAVED), (2, S.APPLIED)])
    await set_archived(session, apps["J"], True, now=day(3))
    apps["K"] = await replay(session, jobs["K"], [(25, S.SAVED)])
    await session.commit()
    return {name: application.id for name, application in apps.items()}


@pytest.fixture()
async def factory(tmp_path: Path) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """A fresh SQLite database with the schema."""

    engine = create_engine(f"sqlite+aiosqlite:///{tmp_path / 'analytics.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    try:
        yield create_session_factory(engine)
    finally:
        await engine.dispose()


@pytest.fixture()
async def ids(factory: async_sessionmaker[AsyncSession]) -> dict[str, int]:
    """The seeded fixture's application ids."""

    async with factory() as session:
        return await seed_fixture(session)


async def report_for(
    factory: async_sessionmaker[AsyncSession],
    filters: ApplicationFilters | None = None,
    **options: Any,
) -> ApplicationAnalyticsRead:
    """Compute a report (``as_of`` day 20 unless given)."""

    options.setdefault("as_of", day(AS_OF_DAY))
    async with factory() as session:
        return await application_analytics(
            session, filters or ApplicationFilters(), AnalyticsOptions(**options)
        )


def numbers(item: RateRead) -> tuple[int, int, float | None]:
    """``(numerator, n, rate)`` of a rate."""

    return item.numerator, item.denominator, item.rate


# ---------------------------------------------------------------------------
# Statistics
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("successes", "trials", "low", "high"),
    [
        # Newcombe (1998), Statistics in Medicine 17:857-872, Table I, method 3 (Wilson).
        (81, 263, 0.2553, 0.3662),
        (15, 148, 0.0624, 0.1605),
        (0, 20, 0.0, 0.1611),
        (1, 29, 0.0061, 0.1718),
        (5, 10, 0.2366, 0.7634),
    ],
)
def test_wilson_interval_matches_published_values(
    successes: int, trials: int, low: float, high: float
) -> None:
    interval = wilson_interval(successes, trials)

    assert interval is not None
    assert (round(interval[0], 4), round(interval[1], 4)) == (low, high)


def test_wilson_interval_edges() -> None:
    assert wilson_interval(0, 0) is None
    assert wilson_interval(3, 3) == (pytest.approx(0.4385, abs=1e-4), 1.0)
    with pytest.raises(ValueError, match="between 0 and trials"):
        wilson_interval(4, 3)


def test_percentile_interpolates_and_takes_the_middle_pair_for_even_samples() -> None:
    assert percentile([], 0.5) is None
    assert percentile([7.0], 0.75) == 7.0
    assert percentile([3.0, 1.0, 2.0], 0.5) == 2.0
    assert percentile([4.0, 1.0, 3.0, 2.0], 0.5) == 2.5
    assert percentile([1.0, 2.0, 3.0, 4.0], 0.75) == 3.25


def test_rates_report_n_and_flag_fewer_than_five() -> None:
    assert rate(4, 4).small_sample is True
    assert rate(0, 5).model_dump() == {
        "numerator": 0,
        "denominator": 5,
        "rate": 0.0,
        "ci_low": 0.0,
        "ci_high": 0.4345,
        "small_sample": False,
    }
    empty = rate(0, 0)
    assert (empty.rate, empty.ci_low, empty.ci_high, empty.small_sample) == (None, None, None, True)


# ---------------------------------------------------------------------------
# The hand-computed fixture
# ---------------------------------------------------------------------------


async def test_funnel_conversions_and_response_match_the_hand_computed_fixture(
    factory: async_sessionmaker[AsyncSession], ids: dict[str, int]
) -> None:
    report = await report_for(factory)

    assert report.as_of == day(AS_OF_DAY)
    assert [(step.stage, step.reached, step.share_of_tracked) for step in report.funnel] == [
        (S.SAVED, 8, 1.0),
        (S.APPLIED, 6, 0.75),
        (S.INTERVIEW, 4, 0.5),
        (S.OFFER, 1, 0.125),
        (S.ACCEPTED, 1, 0.125),
    ]
    assert [
        (c.from_stage, c.entered, c.advanced, c.still_open, c.closed, c.conversion.rate)
        for c in report.conversions
    ] == [
        (S.SAVED, 8, 6, 0, 2, 0.75),
        (S.APPLIED, 6, 4, 1, 1, 0.6667),
        (S.INTERVIEW, 4, 1, 2, 1, 0.25),
        (S.OFFER, 1, 1, 0, 0, 1.0),
    ]
    assert [c.conversion.small_sample for c in report.conversions] == [False, False, True, True]
    summary = report.summary
    assert (summary.applications, summary.applied, summary.open) == (8, 6, 3)
    assert numbers(summary.response_rate) == (5, 6, 0.8333)
    assert numbers(summary.interview_rate) == (4, 6, 0.6667)
    assert numbers(summary.offer_rate) == (1, 6, 0.1667)
    response = report.response
    assert (response.responded, response.positive, response.negative, response.awaiting) == (
        5,
        4,
        1,
        1,
    )
    # A 3 days, B 7 (from its applied_at, two days before tracking), F 2, G 1; C was
    # tracked straight into interview, so it responded with no measurable delay.
    assert response.days_to_first_response.model_dump() == {
        "n": 4,
        "median_days": 2.5,
        "p75_days": 4.0,
    }
    assert response.awaiting_days.model_dump() == {"n": 1, "median_days": 17.0, "max_days": 17.0}


async def test_time_in_stage_outcomes_and_stale_match_the_hand_computed_fixture(
    factory: async_sessionmaker[AsyncSession], ids: dict[str, int]
) -> None:
    report = await report_for(factory)

    assert [
        (
            item.stage,
            item.closed.n,
            item.closed.median_days,
            item.closed.p75_days,
            item.open.n,
            item.open.median_days,
            item.open.max_days,
        )
        for item in report.time_in_stage
    ] == [
        (S.SAVED, 5, 1.0, 1.0, 0, None, None),
        (S.APPLIED, 5, 2.0, 3.0, 2, 15.5, 17.0),
        (S.INTERVIEW, 3, 6.0, 6.5, 1, 11.0, 11.0),
        (S.OFFER, 1, 2.0, 2.0, 0, None, None),
    ]
    assert report.outcomes.model_dump() == {
        "in_progress": {"saved": 0, "applied": 2, "interview": 1},
        "offer_pending": 0,
        "accepted": 1,
        "rejected": 4,
        "rejected_at": {"saved": 1, "applied": 1, "interview": 1, "offer": 0, "unknown": 1},
    }
    stale = report.stale
    # D has waited 17 days in applied; F moved back to applied exactly 14 days ago (the
    # threshold is inclusive); G entered interview 11 days ago.
    assert (stale.after_days, stale.count, stale.truncated) == (14, 2, False)
    assert [(item.id, item.stage, item.days_in_stage) for item in stale.applications] == [
        (ids["D"], S.APPLIED, 17),
        (ids["F"], S.APPLIED, 14),
    ]
    assert stale.applications[0].entered_stage_at == day(3)
    assert stale.applications[0].applied_at == day(3)
    shorter = await report_for(factory, stale_after_days=15, stale_limit=0)
    assert (shorter.stale.count, shorter.stale.applications, shorter.stale.truncated) == (
        1,
        [],
        True,
    )


async def test_weekly_cohorts_follow_the_applied_date(
    factory: async_sessionmaker[AsyncSession], ids: dict[str, int]
) -> None:
    report = await report_for(factory, weeks=4)

    weeks = report.cohorts.weeks
    assert [(week.week, week.week_start.isoformat()) for week in weeks] == [
        ("2026-W44", "2026-10-26"),
        ("2026-W45", "2026-11-02"),
        ("2026-W46", "2026-11-09"),
        ("2026-W47", "2026-11-16"),
    ]
    # B's applied_at (Saturday 2026-10-31) puts it in week 44 although it was tracked in 45.
    assert [(w.tracked, w.applied, w.responded, w.rejected) for w in weeks] == [
        (0, 1, 1, 1),
        (8, 5, 4, 1),
        (0, 0, 0, 0),
        (0, 0, 0, 0),
    ]
    assert weeks[1].furthest_stage == {"applied": 1, "interview": 3, "offer": 0, "accepted": 1}
    assert numbers(weeks[1].response_rate) == (4, 5, 0.8)
    assert weeks[2].response_rate.rate is None
    narrow = await report_for(factory, weeks=1)
    assert narrow.cohorts.applied_before_window == 6


async def test_breakdowns_group_by_source_company_band_remote_and_pay(
    factory: async_sessionmaker[AsyncSession], ids: dict[str, int]
) -> None:
    report = await report_for(factory, top=3)
    by = {breakdown.dimension.value: breakdown for breakdown in report.breakdowns}

    def rows(dimension: str) -> list[tuple[Any, ...]]:
        return [
            (
                group.label,
                group.applications,
                group.applied,
                group.response_rate.numerator,
                group.interview_rate.numerator,
                group.offer_rate.numerator,
                group.accepted,
                group.rejected,
            )
            for group in by[dimension].groups
        ]

    assert rows("source") == [
        ("greenhouse", 3, 3, 3, 3, 1, 1, 1),
        ("lever", 3, 2, 2, 1, 0, 0, 2),
        ("(unknown)", 2, 1, 0, 0, 0, 0, 1),
    ]
    # Spellings of one company are grouped; ties go to the alphabetically first spelling.
    assert rows("company") == [
        ("Acme Robotics", 2, 2, 1, 1, 1, 1, 0),
        ("Globex", 2, 2, 2, 1, 0, 0, 1),
        ("Hooli", 1, 0, 0, 0, 0, 0, 1),
    ]
    assert (by["company"].omitted_groups, by["company"].omitted_applications) == (3, 3)
    assert [(label, apps, applied) for label, apps, applied, *_ in rows("score_band")] == [
        ("high (score >= 0.8)", 3, 3),
        ("medium (0.65 <= score < 0.8)", 2, 2),
        ("low (score < 0.65)", 3, 1),
    ]
    assert [row[:3] for row in rows("remote")] == [("remote", 5, 3), ("not remote", 3, 3)]
    assert [row[:3] for row in rows("pay_range")] == [
        ("pay range stated", 4, 3),
        ("no pay range", 4, 3),
    ]
    high = by["score_band"].groups[0]
    assert numbers(high.interview_rate) == (2, 3, 0.6667)
    assert high.interview_rate.small_sample is True
    assert any("not that a source" in caveat for caveat in report.caveats)


# ---------------------------------------------------------------------------
# as_of, filters, time zones and edge cases
# ---------------------------------------------------------------------------


async def test_as_of_replays_the_history_up_to_that_instant(
    factory: async_sessionmaker[AsyncSession], ids: dict[str, int]
) -> None:
    earlier = await report_for(factory, as_of=day(4.5))

    # B's rejection (day 5), F's backward move (6) and G's reopening (8) have not happened.
    assert earlier.outcomes.in_progress == {"saved": 0, "applied": 2, "interview": 3}
    assert (earlier.outcomes.rejected, earlier.outcomes.accepted) == (3, 0)
    assert [step.reached for step in earlier.funnel] == [8, 6, 3, 0, 0]
    assert (earlier.response.responded, earlier.response.awaiting) == (4, 2)
    assert earlier.response.awaiting_days.max_days == 6.5
    # K is tracked on day 25: it only exists for a later as_of.
    assert (await report_for(factory)).summary.applications == 8
    later = await report_for(factory, as_of=day(26))
    assert later.summary.applications == 9
    assert later.outcomes.in_progress["saved"] == 1


async def test_scope_filters_choose_the_applications(
    factory: async_sessionmaker[AsyncSession], ids: dict[str, int]
) -> None:
    async def count(**filters: Any) -> int:
        report = await report_for(factory, ApplicationFilters(**filters))
        return report.summary.applications

    assert await count(source=SourceType.GREENHOUSE) == 3
    assert await count(source=SourceType.LEVER) == 3
    assert await count(source=SourceType.WORKDAY) == 0
    assert await count(source_config_id=2) == 3
    assert await count(company="globex") == 2
    # applied_at in [day 1, day 2): A, F and G; C has no applied_at, J is archived.
    assert await count(applied_after=day(1), applied_before=day(2)) == 3
    assert await count(include_archived=True) == 9
    report = await report_for(factory, ApplicationFilters(company="acme", include_archived=True))
    assert report.filters.company == "acme"
    assert report.filters.include_archived is True


async def test_empty_scope_reports_zeros_and_says_so(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    report = await report_for(factory, weeks=2)

    assert report.summary.applications == 0
    assert [step.share_of_tracked for step in report.funnel] == [None] * 5
    assert report.summary.response_rate.rate is None
    assert report.response.days_to_first_response.median_days is None
    assert [week.applied for week in report.cohorts.weeks] == [0, 0]
    assert report.stale.count == 0
    assert report.caveats[0] == "No tracked applications match these filters."


def _history(entries: list[tuple[ApplicationStage, datetime]], **fields: Any) -> TrackedHistory:
    """A history built in memory (no database)."""

    first = entries[0][1]
    values: dict[str, Any] = {
        "application_id": 1,
        "job_id": 1,
        "title": "Engineer",
        "company": "Acme",
        "location": "Remote",
        "score": 0.9,
        "pay_stated": True,
        "source": "greenhouse",
        "created_at": first,
        "applied_at": None,
        "entries": tuple(StageEntry(stage, at) for stage, at in entries),
        "last_activity_at": entries[-1][1],
    }
    values.update(fields)
    return TrackedHistory(**values)


def test_cohort_weeks_follow_the_time_zone() -> None:
    # Monday 03:00 UTC is still Sunday evening in Los Angeles: ISO week 48, not 49.
    applied = datetime(2026, 11, 30, 3, 0, tzinfo=UTC)
    history = _history([(S.APPLIED, applied)], applied_at=applied)
    options = AnalyticsOptions(as_of=datetime(2026, 12, 1, tzinfo=UTC), weeks=2)

    def applied_weeks(timezone: str) -> list[tuple[str, int]]:
        report = build_report(
            [history], filters=ApplicationFilters(), options=replace(options, timezone=timezone)
        )
        return [(week.week, week.applied) for week in report.cohorts.weeks]

    assert applied_weeks("UTC") == [("2026-W48", 0), ("2026-W49", 1)]
    assert applied_weeks("America/Los_Angeles") == [("2026-W48", 1), ("2026-W49", 0)]


def test_an_applied_at_later_than_the_response_has_no_response_time() -> None:
    applied, answered = day(0), day(3)
    history = _history([(S.APPLIED, applied), (S.INTERVIEW, answered)], applied_at=day(5))

    report = build_report(
        [history], filters=ApplicationFilters(), options=AnalyticsOptions(as_of=day(10))
    )

    assert report.response.responded == 1
    assert report.response.days_to_first_response.n == 0


async def test_an_application_without_stage_events_counts_with_its_current_stage(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    async with factory() as session:
        jobs = await seed_jobs(session, JOBS[:1])
        session.add(
            Application(
                job_id=jobs["A"],
                stage="interview",
                stage_changed_at=day(1),
                created_at=day(1),
                updated_at=day(1),
            )
        )
        await session.commit()

    report = await report_for(factory)

    assert [step.reached for step in report.funnel] == [1, 1, 1, 0, 0]
    assert report.time_in_stage[2].open.median_days == 19.0


# ---------------------------------------------------------------------------
# Performance: one pass, no per-application queries
# ---------------------------------------------------------------------------


PATHS: tuple[tuple[ApplicationStage, ...], ...] = (
    (S.SAVED,),
    (S.SAVED, S.APPLIED),
    (S.SAVED, S.APPLIED, S.REJECTED),
    (S.SAVED, S.APPLIED, S.INTERVIEW),
    (S.SAVED, S.APPLIED, S.INTERVIEW, S.OFFER, S.ACCEPTED),
)


async def test_five_thousand_applications_take_one_query(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    total = 5_000
    async with factory() as session:
        await seed_jobs(session, ())
        jobs, applications, events = [], [], []
        for index in range(total):
            path = PATHS[index % len(PATHS)]
            started = day(index % 60)
            jobs.append(
                {
                    "id": index + 1,
                    "run_id": "run-1",
                    "source_config_id": 1 + index % 2,
                    "title": f"Role {index}",
                    "company": f"Company {index % 250}",
                    "location": "Remote" if index % 3 else "Paris",
                    "url": f"https://jobs.example/{index}",
                    "score": (index % 100) / 100,
                    "plan_steps": [],
                    "created_at": started,
                }
            )
            applications.append(
                {
                    "id": index + 1,
                    "job_id": index + 1,
                    "stage": path[-1].value,
                    "archived": False,
                    "applied_at": started + timedelta(days=1) if len(path) > 1 else None,
                    "stage_changed_at": started + timedelta(days=len(path) - 1),
                    "created_at": started,
                    "updated_at": started,
                }
            )
            for step, stage in enumerate(path):
                events.append(
                    {
                        "application_id": index + 1,
                        "sequence": step + 1,
                        "event_type": "tracked" if step == 0 else "stage_changed",
                        "from_stage": path[step - 1].value if step else None,
                        "to_stage": stage.value,
                        "created_at": started + timedelta(days=step),
                    }
                )
        for model, rows in ((Job, jobs), (Application, applications), (ApplicationEvent, events)):
            await session.execute(insert(model), rows)
        await session.commit()

    statements: list[str] = []

    def record(*args: Any) -> None:
        statements.append(args[2])

    async with factory() as session:
        engine = session.bind.sync_engine
        event.listen(engine, "before_cursor_execute", record)
        try:
            started = time.perf_counter()
            report = await application_analytics(
                session, ApplicationFilters(), AnalyticsOptions(as_of=day(70), weeks=12)
            )
            elapsed = time.perf_counter() - started
        finally:
            event.remove(engine, "before_cursor_execute", record)

    assert report.summary.applications == total
    assert [step.reached for step in report.funnel] == [5_000, 4_000, 2_000, 1_000, 1_000]
    assert len(statements) == 1, statements
    assert elapsed < 10, f"analytics over {total} applications took {elapsed:.2f}s"


def test_an_applied_date_at_the_start_of_the_calendar_counts_before_the_window() -> None:
    # The API accepts any past applied_at; 0001-01-01 UTC is still year 0 in Los Angeles.
    ancient = datetime(1, 1, 1, tzinfo=UTC)
    history = _history([(S.SAVED, day(0)), (S.APPLIED, day(1))], applied_at=ancient)

    report = build_report(
        [history],
        filters=ApplicationFilters(),
        options=AnalyticsOptions(as_of=day(10), timezone="America/Los_Angeles", weeks=2),
    )

    assert report.cohorts.applied_before_window == 1
    assert [week.applied for week in report.cohorts.weeks] == [0, 0]


# ---------------------------------------------------------------------------
# Review findings (PR #360)
# ---------------------------------------------------------------------------


def test_a_rejection_after_moving_back_from_applied_is_not_a_response() -> None:
    # Out-of-band backward history: the rejection left saved, not applied.
    backward = _history(
        [(S.APPLIED, day(0)), (S.SAVED, day(2)), (S.REJECTED, day(4))], applied_at=day(0)
    )
    # Re-applied after moving back: the move out of the second applied visit answers.
    reapplied = _history(
        [(S.APPLIED, day(0)), (S.SAVED, day(1)), (S.APPLIED, day(3)), (S.INTERVIEW, day(5))],
        application_id=2,
        applied_at=day(0),
    )

    report = build_report(
        [backward, reapplied], filters=ApplicationFilters(), options=AnalyticsOptions(as_of=day(10))
    )

    assert (report.response.responded, report.response.positive) == (1, 1)
    assert report.response.negative == 0
    assert report.response.days_to_first_response.model_dump() == {
        "n": 1,
        "median_days": 5.0,
        "p75_days": 5.0,
    }
    assert report.outcomes.rejected_at["saved"] == 1


async def test_the_report_reads_applications_and_events_in_one_snapshot(
    factory: async_sessionmaker[AsyncSession], ids: dict[str, int], tmp_path: Path
) -> None:
    statements: list[str] = []

    def archive_d_between_reads(*args: Any) -> None:
        statements.append(args[2])
        if len(statements) == 2:
            with closing(sqlite3.connect(tmp_path / "analytics.db")) as other:
                other.execute("UPDATE applications SET archived = 1 WHERE id = ?", (ids["D"],))
                other.commit()

    async with factory() as session:
        engine = session.bind.sync_engine
        event.listen(engine, "before_cursor_execute", archive_d_between_reads)
        try:
            report = await application_analytics(
                session, ApplicationFilters(), AnalyticsOptions(as_of=day(AS_OF_DAY))
            )
        finally:
            event.remove(engine, "before_cursor_execute", archive_d_between_reads)

    # D was in scope when the report read it, so its saved visit (days 0-3) still counts.
    assert report.summary.applications == 8
    assert report.time_in_stage[0].closed.n == 5


async def test_a_past_report_uses_the_applied_date_recorded_at_that_time(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    async with factory() as session:
        jobs = await seed_jobs(session, JOBS[:1])
        application = await replay(
            session, jobs["A"], [(0, S.SAVED), (1, S.APPLIED), (4, S.INTERVIEW)]
        )
        # On day 8 the user backdates applied_at to day -1 (Sunday of the week before).
        await update_application(
            session, application, ApplicationPatch(applied_at=day(-1)), now=day(8)
        )
        await session.commit()

    past = await report_for(factory, as_of=day(6), weeks=2)
    later = await report_for(factory, as_of=day(9), weeks=3)

    assert past.response.days_to_first_response.median_days == 3.0
    assert [week.applied for week in past.cohorts.weeks] == [0, 1]
    assert later.response.days_to_first_response.median_days == 5.0
    assert [week.applied for week in later.cohorts.weeks] == [1, 0, 0]


def _demo_seeder() -> ModuleType:
    """Load ``scripts/seed_analytics_demo.py`` as a module."""

    spec = importlib.util.spec_from_file_location("seed_analytics_demo_script", DEMO_SEEDER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def test_the_demo_seeder_only_fills_an_empty_database(
    factory: async_sessionmaker[AsyncSession], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeder = _demo_seeder()
    empty = f"sqlite+aiosqlite:///{tmp_path / 'demo.db'}"
    monkeypatch.setattr(seeder, "settings", Settings(DATABASE_URL=empty, ENVIRONMENT="test"))
    assert await seeder.seed_analytics_demo() == 32

    async with factory() as session:
        await seed_jobs(session, JOBS[:1])
        await session.commit()
    used = f"sqlite+aiosqlite:///{tmp_path / 'analytics.db'}"
    monkeypatch.setattr(seeder, "settings", Settings(DATABASE_URL=used, ENVIRONMENT="test"))

    # Captured jobs but no applications yet: demo data would mix into real results.
    with pytest.raises(SystemExit, match="seed an empty one"):
        await seeder.seed_analytics_demo()
    async with factory() as session:
        assert await session.scalar(select(func.count()).select_from(Application)) == 0
        assert await session.scalar(select(func.count()).select_from(Job)) == 1


# ---------------------------------------------------------------------------
# Post-merge review findings (PR #360)
# ---------------------------------------------------------------------------


async def test_the_demo_seeder_refuses_a_database_with_only_a_schedule(
    factory: async_sessionmaker[AsyncSession], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with factory() as session:
        # A schedule without source ids runs every enabled source: demo sources included.
        session.add(
            RunSchedule(name="weekday", kind="interval", interval_minutes=60, start_at=BASE)
        )
        await session.commit()
    seeder = _demo_seeder()
    used = f"sqlite+aiosqlite:///{tmp_path / 'analytics.db'}"
    monkeypatch.setattr(seeder, "settings", Settings(DATABASE_URL=used, ENVIRONMENT="test"))

    with pytest.raises(SystemExit, match="run_schedules"):
        await seeder.seed_analytics_demo()
    async with factory() as session:
        assert await session.scalar(select(func.count()).select_from(SourceConfig)) == 0


async def test_replay_stops_at_the_first_event_recorded_after_as_of(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    async with factory() as session:
        jobs = await seed_jobs(session, JOBS[:1])
        application = await replay(session, jobs["A"], [(0, S.SAVED)])
        # A write that read its clock (day 1) before a concurrent move to applied
        # committed (day 2) is appended after it: sequence and time disagree.
        await force_move(session, application, S.APPLIED, 2)
        await force_move(session, application, S.INTERVIEW, 1)
        await session.commit()

    report = await report_for(factory, as_of=day(1.5))

    # On day 1.5 the move to applied had not happened, so neither had the interview.
    assert [step.reached for step in report.funnel] == [1, 0, 0, 0, 0]
    assert report.outcomes.in_progress == {"saved": 1, "applied": 0, "interview": 0}


async def test_an_unrelated_event_keeps_the_applied_date_of_a_row_without_a_timeline(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    async with factory() as session:
        jobs = await seed_jobs(session, JOBS[:1])
        # Imported outside the tracker: applied five days before it was tracked, no events.
        imported = Application(
            job_id=jobs["A"],
            stage="applied",
            applied_at=day(-5),
            stage_changed_at=day(0),
            created_at=day(0),
            updated_at=day(0),
        )
        session.add(imported)
        await session.flush()
        await update_application(
            session, imported, ApplicationPatch(note="Called the recruiter"), now=day(3)
        )
        await session.commit()

    report = await report_for(factory, as_of=day(10))

    assert report.response.awaiting_days.max_days == 15.0


async def test_applied_dates_keep_fractional_seconds_in_the_timeline(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    response_at = day(2) + timedelta(milliseconds=500)
    corrected = day(2) + timedelta(milliseconds=900)
    async with factory() as session:
        jobs = await seed_jobs(session, JOBS[:1])
        application = await replay(session, jobs["A"], [(0, S.SAVED), (1, S.APPLIED)])
        await update_application(
            session, application, ApplicationPatch(stage=S.INTERVIEW), now=response_at
        )
        # Later the user corrects the applied date to 0.4 s after that response.
        event = await update_application(
            session, application, ApplicationPatch(applied_at=corrected), now=day(3)
        )
        await session.commit()

    assert event is not None and event.changes is not None
    assert event.changes["applied_at"]["to"] == "2026-11-04T09:00:00.900000Z"
    report = await report_for(factory, as_of=day(4))
    # The response came before the corrected applied date: no response time.
    assert report.response.days_to_first_response.n == 0


async def test_a_whole_second_applied_date_does_not_measure_a_response_within_that_second(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    async with factory() as session:
        jobs = await seed_jobs(session, JOBS[:1])
        application = Application(
            job_id=jobs["A"],
            stage="interview",
            applied_at=day(1) + timedelta(milliseconds=200),
            stage_changed_at=day(1),
            created_at=day(0),
            updated_at=day(1),
        )
        session.add(application)
        await session.flush()
        # Older tracker versions stored applied dates truncated to the second.
        session.add_all(
            [
                ApplicationEvent(
                    application_id=application.id,
                    sequence=1,
                    event_type="tracked",
                    to_stage="saved",
                    changes={"job_id": jobs["A"]},
                    created_at=day(0),
                ),
                ApplicationEvent(
                    application_id=application.id,
                    sequence=2,
                    event_type="stage_changed",
                    from_stage="saved",
                    to_stage="applied",
                    changes={"applied_at": {"from": None, "to": "2026-11-03T09:00:00Z"}},
                    created_at=day(1) + timedelta(milliseconds=200),
                ),
                ApplicationEvent(
                    application_id=application.id,
                    sequence=3,
                    event_type="stage_changed",
                    from_stage="applied",
                    to_stage="interview",
                    created_at=day(1) + timedelta(milliseconds=700),
                ),
            ]
        )
        await session.commit()

    report = await report_for(factory, as_of=day(2))

    # The true applied date lies somewhere in 09:00:00-09:00:01: the order is unknown.
    assert report.response.responded == 1
    assert report.response.days_to_first_response.n == 0


async def test_a_past_report_reads_only_the_replayed_events(
    factory: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    async with factory() as session:
        jobs = await seed_jobs(session, JOBS[:1])
        application = await replay(session, jobs["A"], [(0, S.SAVED), (1, S.APPLIED)])
        for offset in range(30):
            await update_application(
                session, application, ApplicationPatch(note=f"Note {offset}"), now=day(5 + offset)
            )
        await session.commit()
    returned: list[int] = []
    execute = AsyncSession.execute

    async def counting_execute(self: AsyncSession, *args: Any, **kwargs: Any) -> Any:
        frozen = (await execute(self, *args, **kwargs)).freeze()
        returned.append(len(frozen().all()))
        return frozen()

    monkeypatch.setattr(AsyncSession, "execute", counting_execute)

    report = await report_for(factory, as_of=day(2))

    assert report.summary.applied == 1
    # Two events were recorded by day 2; the thirty notes after it are not read.
    assert returned == [2]


async def test_a_history_without_a_tracked_start_begins_at_its_first_from_stage(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    async with factory() as session:
        jobs = await seed_jobs(session, JOBS[:1])
        imported = Application(
            job_id=jobs["A"],
            stage="interview",
            stage_changed_at=day(3),
            created_at=day(0),
            updated_at=day(3),
        )
        session.add(imported)
        await session.flush()
        # Out-of-band timeline without a tracked event; sequence and time disagree.
        session.add_all(
            [
                ApplicationEvent(
                    application_id=imported.id,
                    sequence=1,
                    event_type="note_added",
                    note="Imported",
                    created_at=day(2),
                ),
                ApplicationEvent(
                    application_id=imported.id,
                    sequence=2,
                    event_type="stage_changed",
                    from_stage="saved",
                    to_stage="applied",
                    created_at=day(1),
                ),
                ApplicationEvent(
                    application_id=imported.id,
                    sequence=3,
                    event_type="stage_changed",
                    from_stage="applied",
                    to_stage="interview",
                    created_at=day(3),
                ),
            ]
        )
        await session.commit()

    early = await report_for(factory, as_of=day(1.5))
    late = await report_for(factory, as_of=day(4))

    # Nothing is replayed on day 1.5: it was still in the stage its first move left.
    assert early.outcomes.in_progress == {"saved": 1, "applied": 0, "interview": 0}
    assert [step.reached for step in early.funnel] == [1, 0, 0, 0, 0]
    # Later it was saved from day 0, applied on day 1 and interviewed on day 3.
    assert late.time_in_stage[0].closed.median_days == 1.0
    assert late.response.days_to_first_response.median_days == 2.0
