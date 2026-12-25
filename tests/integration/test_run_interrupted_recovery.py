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
from typing import Any

import pytest
from fastapi.testclient import TestClient

from autoapply_agent.core.config import Settings
from autoapply_agent.core.time import utc_now
from autoapply_agent.db.base import Base
from autoapply_agent.db.models import Run, RunSchedule, RunStatus
from autoapply_agent.db.session import create_engine, create_session_factory
from autoapply_agent.main import create_app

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
