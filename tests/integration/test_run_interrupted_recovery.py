"""Regression tests: a run whose worker process died must not stay active for ever.

A killed process (``kill -9``, power loss, out of memory) leaves its run ``running``.
Nothing ended such a run after a restart, so its schedule answered ``skipped_overlap``
to every later fire, and ``POST /runs/{id}/cancel`` only moved the run to
``cancel_requested``, which counts as active too.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import TYPE_CHECKING, Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from autoapply_agent.adapters.base import JobCandidate, SourceAdapterError
from autoapply_agent.adapters.jsonld import JsonLdAdapter
from autoapply_agent.core.config import Settings
from autoapply_agent.core.time import utc_now
from autoapply_agent.db.base import Base
from autoapply_agent.db.models import Job, Run, RunSchedule, RunStatus
from autoapply_agent.db.session import create_engine, create_session_factory
from autoapply_agent.main import create_app
from autoapply_agent.services import worker as worker_module
from autoapply_agent.services.llm_enrichment import LLMEnrichmentService
from autoapply_agent.services.runs import INTERRUPTED_AFTER, end_interrupted_runs
from autoapply_agent.services.worker import InProcessWorker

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


def _run_with_one_job(
    database_url: str, *, enrichment: bool = False
) -> tuple[dict[str, Any], list[str], list[dict[str, Any]]]:
    """Process one run of one patched source; return the run, its event types and jobs."""

    settings = _settings(database_url).model_copy(update={"llm_enable_enrichment": enrichment})
    source = {"name": "slow", "source_type": "jsonld", "base_url": "https://example.com/jobs"}
    with TestClient(create_app(settings)) as client:
        client.post("/source-configs", json=source)
        run_id = client.post("/runs", json={}).json()["id"]
        _wait_until_finished(client, run_id)
    # Leaving the client waits for the worker, so nothing can change after this point.
    with TestClient(create_app(_settings(database_url))) as client:
        run = client.get(f"/runs/{run_id}").json()
        events = [event["event_type"] for event in client.get(f"/runs/{run_id}/events").json()]
        jobs = client.get("/jobs", params={"run_id": run_id}).json()
    return run, events, jobs


def _patch_fetch(
    monkeypatch: MonkeyPatch, before_answer: Callable[[], Awaitable[None]], *, jobs: int = 1
) -> None:
    """Make the source answer with one job (or none) after ``before_answer``."""

    async def fetch_jobs(
        self: JsonLdAdapter, base_url: str, timeout_seconds: float, max_jobs: int
    ) -> list[JobCandidate]:
        del self, timeout_seconds, max_jobs
        await before_answer()
        return [
            JobCandidate(
                external_id="1",
                title="Python Engineer",
                location="Remote",
                company="example.com",
                url=f"{base_url}/1",
                raw=None,
            )
        ][:jobs]

    monkeypatch.setattr(JsonLdAdapter, "fetch_jobs", fetch_jobs)


def test_slow_run_is_safe_while_its_worker_refreshes_it(
    sqlite_database_url: str, monkeypatch: MonkeyPatch
) -> None:
    """Another worker leaves it alone, also after a refresh that could not connect."""

    ended: list[str] = []
    refresh_run = worker_module.refresh_run
    failures = [ConnectionRefusedError("database is restarting")]

    async def refresh_after_one_failure(*args: Any, **kwargs: Any) -> bool:
        if failures:
            raise failures.pop()
        return await refresh_run(*args, **kwargs)

    async def another_worker_checks() -> None:
        ended.extend(await _end_as_another_worker(sqlite_database_url, refresh_wait=0.5))

    monkeypatch.setattr(worker_module, "HEARTBEAT_SECONDS", 0.02)
    monkeypatch.setattr(worker_module, "refresh_run", refresh_after_one_failure)
    _patch_fetch(monkeypatch, another_worker_checks)

    run, events, jobs = _run_with_one_job(sqlite_database_url)

    assert (failures, ended) == ([], [])
    assert (run["status"], events[-1], len(jobs)) == ("completed", "run.completed", 1)


@pytest.mark.parametrize(
    "moment",
    ["fetch", "empty-fetch", "source-error", "worker-error", "enrichment", "completion"],
)
def test_worker_leaves_a_run_that_another_one_ended(
    sqlite_database_url: str, monkeypatch: MonkeyPatch, moment: str
) -> None:
    """A suspended worker that wakes up must not add jobs or change the recorded end."""

    ended: list[str] = []

    async def end_elsewhere() -> None:
        ended.extend(await _end_as_another_worker(sqlite_database_url, refresh_wait=0))

    async def during_fetch() -> None:
        if moment not in ("enrichment", "completion"):
            await end_elsewhere()
        if moment == "source-error":
            raise SourceAdapterError("timeout while suspended")
        if moment == "worker-error":
            raise RuntimeError("connection lost while suspended")

    async def enrich_job_decision(*args: Any, **kwargs: Any) -> None:
        del args, kwargs
        await end_elsewhere()

    cancel_if_requested = InProcessWorker._cancel_if_requested

    async def end_after_the_last_check(
        self: InProcessWorker, session: AsyncSession, run: Run
    ) -> bool:
        stop = await cancel_if_requested(self, session, run)
        stored = await session.scalar(select(Job.id).where(Job.run_id == run.id))
        if stored is not None and not ended:
            await end_elsewhere()
        return stop

    _patch_fetch(monkeypatch, during_fetch, jobs=0 if moment == "empty-fetch" else 1)
    monkeypatch.setattr(LLMEnrichmentService, "enrich_job_decision", enrich_job_decision)
    if moment == "completion":
        monkeypatch.setattr(InProcessWorker, "_cancel_if_requested", end_after_the_last_check)

    run, events, jobs = _run_with_one_job(sqlite_database_url, enrichment=moment == "enrichment")

    assert ended == [run["id"]]
    assert run["status"] == "failed", events
    assert run["error_message"].startswith("Run interrupted")
    assert events[-1] == "run.failed"
    assert events.count("run.failed") == 1
    assert len(jobs) == (1 if moment == "completion" else 0)


def test_cancelling_does_not_make_a_dead_worker_look_alive(sqlite_database_url: str) -> None:
    asyncio.run(_leave_interrupted_run(sqlite_database_url, cancel_requested=False))
    settings = _settings(sqlite_database_url).model_copy(update={"enable_worker": False})

    async def check() -> list[str]:
        engine = create_engine(sqlite_database_url)
        async with create_session_factory(engine)() as session:
            ended = await end_interrupted_runs(session, now=utc_now())
        await engine.dispose()
        return ended

    with TestClient(create_app(settings)) as client:
        assert client.post(f"/runs/{RUN_ID}/cancel").json()["status"] == "cancel_requested"

    assert asyncio.run(check()) == [RUN_ID]
