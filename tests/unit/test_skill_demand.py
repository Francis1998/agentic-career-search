"""The scan cap of the skill-demand report, on a real session."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import timedelta

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from autoapply_agent.core.time import utc_now
from autoapply_agent.db.base import Base
from autoapply_agent.db.models import Job, Run, RunStatus
from autoapply_agent.db.session import create_engine, create_session_factory
from autoapply_agent.services.job_search import JobSearchFilters
from autoapply_agent.services.skill_demand import (
    SkillOptions,
    render_skill_csv,
    render_skill_markdown,
    skill_demand,
)


@pytest_asyncio.fixture()
async def session(sqlite_database_url: str) -> AsyncIterator[AsyncSession]:
    """Three distinct postings, newest last, and a re-capture of the newest."""

    engine = create_engine(sqlite_database_url)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    now = utc_now()
    async with create_session_factory(engine)() as session:
        session.add_all(
            Run(id=run_id, status=RunStatus.COMPLETED.value, query="q") for run_id in ("a", "b")
        )
        await session.flush()
        for age, run_id, skill in ((9, "a", "Rust"), (8, "a", "Kafka"), (7, "a", "Python"),
                                   (1, "b", "Python")):  # fmt: skip
            session.add(
                Job(
                    run_id=run_id,
                    title=f"{skill} Developer",
                    company="Acme",
                    url=f"https://jobs.example/{skill}",
                    score=0.5,
                    plan_steps=[],
                    raw={},
                    created_at=now - timedelta(hours=age),
                )
            )
        await session.commit()
        yield session
    await engine.dispose()


@pytest.mark.parametrize(
    ("dedupe", "max_jobs", "matching", "skills"),
    [
        (True, 2, 3, {"python": 1, "kafka": 1}),
        (True, 3, 3, {"python": 1, "kafka": 1, "rust": 1}),
        (False, 3, 4, {"python": 2, "kafka": 1}),
        (False, 4, 4, {"python": 2, "kafka": 1, "rust": 1}),
    ],
)
async def test_the_cap_keeps_the_newest_jobs_and_is_reported(
    session: AsyncSession, dedupe: bool, max_jobs: int, matching: int, skills: dict[str, int]
) -> None:
    report = await skill_demand(
        session, JobSearchFilters(dedupe=dedupe), SkillOptions(), max_jobs=max_jobs
    )

    capped = matching > max_jobs
    assert {row.skill: row.jobs for row in report.skills} == skills
    assert (report.jobs_matching, report.jobs_scanned) == (matching, min(matching, max_jobs))
    assert report.scan_limit_reached is capped
    partial = f"Partial: {matching} jobs match, and only the newest {max_jobs} were read."
    assert any(note.startswith(partial) for note in report.notes) is capped
    assert (partial in render_skill_markdown(report)) is capped
    assert render_skill_csv(report).splitlines()[1].endswith(f'"{str(capped).lower()}"')
