"""Regression tests: a run whose worker process died must not stay active for ever.

A killed process (``kill -9``, power loss, out of memory) leaves its run ``running``.
Nothing ended such a run after a restart, so its schedule answered ``skipped_overlap``
to every later fire, and ``POST /runs/{id}/cancel`` only moved the run to
``cancel_requested``, which counts as active too.
"""

from __future__ import annotations

import asyncio
import time
from datetime import timedelta
from typing import TYPE_CHECKING, Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update

from autoapply_agent.adapters.base import JobCandidate
from autoapply_agent.adapters.jsonld import JsonLdAdapter
from autoapply_agent.core.config import Settings
from autoapply_agent.core.time import utc_now
from autoapply_agent.db.base import Base
from autoapply_agent.db.models import Run, RunSchedule, RunStatus
from autoapply_agent.db.session import create_engine, create_session_factory
from autoapply_agent.main import create_app
from autoapply_agent.services import worker as worker_module
from autoapply_agent.services.runs import INTERRUPTED_AFTER, end_interrupted_runs

if TYPE_CHECKING:
    from _pytest.monkeypatch import MonkeyPatch

RUN_ID = "11111111-1111-4111-8111-111111111111"


def _settings(database_url: str) -> Settings:
    return Settings(
        APP_NAME="interrupted-run-test",
        DATABASE_URL=database_url,
        WORKER_POLL_INTERVAL_SECONDS=0.05,
        ENABLE_WORKER=True,
        ENABLE_SCHEDULER=False,
        ENVIRONMENT="test",
    )


async def _leave_interrupted_run(database_url: str, *, cancel_requested: bool) -> None:
    """Store what a process killed ten minutes ago leaves behind, and the run's schedule."""

    engine = create_engine(database_url)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    stopped_at = utc_now() - timedelta(minutes=10)
    status = RunStatus.CANCEL_REQUESTED if cancel_requested else RunStatus.RUNNING
    async with create_session_factory(engine)() as session:
        session.add(
            Run(
                id=RUN_ID,
                status=status.value,
                cancel_requested=cancel_requested,
                created_at=stopped_at,
                started_at=stopped_at,
                updated_at=stopped_at,
            )
        )
        session.add(
            RunSchedule(
                name="hourly",
                kind="interval",
                interval_minutes=60,
                timezone="UTC",
                start_at=stopped_at,
                overlap_policy="skip",
                last_run_id=RUN_ID,
                last_fired_at=stopped_at,
                next_run_at=utc_now() + timedelta(hours=1),
                created_at=stopped_at,
                updated_at=stopped_at,
            )
        )
        await session.commit()
    await engine.dispose()


def _wait_until_finished(client: TestClient, run_id: str) -> dict[str, Any]:
    """Poll a run until it is terminal (max ~3 s) and return the last answer."""

    run: dict[str, Any] = {}
    for _ in range(60):
        run = client.get(f"/runs/{run_id}").json()
        if run["finished_at"] is not None:
            break
        time.sleep(0.05)
    return run


@pytest.mark.parametrize(
    ("cancel_requested", "status", "event_type"),
    [
        pytest.param(False, "failed", "run.failed", id="running"),
        pytest.param(True, "cancelled", "run.cancelled", id="cancel-requested"),
    ],
)
def test_restart_ends_an_interrupted_run_and_frees_its_schedule(
    sqlite_database_url: str, cancel_requested: bool, status: str, event_type: str
) -> None:
    asyncio.run(_leave_interrupted_run(sqlite_database_url, cancel_requested=cancel_requested))

    with TestClient(create_app(_settings(sqlite_database_url))) as client:
        run = _wait_until_finished(client, RUN_ID)
        events = client.get(f"/runs/{RUN_ID}/events").json()
        trigger = client.post("/schedules/1/trigger").json()

    assert run["status"] == status
    assert [event["event_type"] for event in events] == [event_type]
    assert trigger["outcome"] == "triggered", trigger["reason"]


async def _end_as_another_worker(database_url: str, *, refresh_wait: float) -> list[str]:
    """Age every run past the limit, wait, then look for interrupted runs elsewhere."""

    engine = create_engine(database_url)
    async with create_session_factory(engine)() as session:
        aged = utc_now() - INTERRUPTED_AFTER - timedelta(seconds=1)
        await session.execute(update(Run).values(updated_at=aged))
        await session.commit()
        await asyncio.sleep(refresh_wait)
        ended = await end_interrupted_runs(session, now=utc_now())
        await session.commit()
    await engine.dispose()
    return ended


@pytest.mark.parametrize(
    ("heartbeat_seconds", "status", "last_event", "stored_jobs"),
    [
        pytest.param(0.02, "completed", "run.completed", 1, id="refreshed-run-goes-on"),
        pytest.param(60.0, "failed", "run.failed", 0, id="ended-run-stays-ended"),
    ],
)
def test_second_worker_only_ends_a_run_that_is_not_refreshed(
    sqlite_database_url: str,
    monkeypatch: MonkeyPatch,
    heartbeat_seconds: float,
    status: str,
    last_event: str,
    stored_jobs: int,
) -> None:
    """A slow fetch is safe while its worker refreshes the run.

    If the worker was suspended and another one ended the run, it must stop instead of
    storing jobs and turning ``failed`` into ``completed``.
    """

    ended: list[str] = []

    async def fetch_while_another_worker_checks(
        self: JsonLdAdapter, base_url: str, timeout_seconds: float, max_jobs: int
    ) -> list[JobCandidate]:
        del self, timeout_seconds, max_jobs
        ended.extend(await _end_as_another_worker(sqlite_database_url, refresh_wait=0.5))
        return [
            JobCandidate(
                external_id="1",
                title="Python Engineer",
                location="Remote",
                company="example.com",
                url=f"{base_url}/1",
                raw=None,
            )
        ]

    monkeypatch.setattr(worker_module, "HEARTBEAT_SECONDS", heartbeat_seconds)
    monkeypatch.setattr(JsonLdAdapter, "fetch_jobs", fetch_while_another_worker_checks)
    source = {"name": "slow", "source_type": "jsonld", "base_url": "https://example.com/jobs"}

    with TestClient(create_app(_settings(sqlite_database_url))) as client:
        client.post("/source-configs", json=source)
        run_id = client.post("/runs", json={}).json()["id"]
        _wait_until_finished(client, run_id)
    # Leaving the client waits for the worker, so nothing can change after this point.
    with TestClient(create_app(_settings(sqlite_database_url))) as client:
        run = client.get(f"/runs/{run_id}").json()
        events = [event["event_type"] for event in client.get(f"/runs/{run_id}/events").json()]
        jobs = client.get("/jobs", params={"run_id": run_id}).json()

    assert ended == ([run_id] if status == "failed" else [])
    assert run["status"] == status, events
    assert events[-1] == last_event
    assert len(jobs) == stored_jobs
