"""Seed a local database with a ten-week application history for the analytics demo.

Usage::

    export DATABASE_URL=sqlite+aiosqlite:///./analytics-demo.db
    uv run python scripts/seed_analytics_demo.py

Captures 32 demo jobs from four sources and replays each application's stage path
through the application tracker (the service behind ``POST /applications`` and
``PATCH /applications/{id}``) with timestamps over the last ten weeks, so
``GET /applications/analytics`` has a real stage history to analyse. Stated pay goes
through the extractor discovery uses. The script only seeds an empty database: it
refuses one that holds rows in any table (applications, jobs, runs, sources, schedules,
contacts, interviews ...), so demo data never mixes into real results.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import timedelta

from sqlalchemy import func, select

from autoapply_agent.core.config import settings
from autoapply_agent.core.time import utc_now
from autoapply_agent.db.base import Base
from autoapply_agent.db.models import Job, Run, RunStatus, SourceConfig
from autoapply_agent.db.session import create_engine, create_session_factory
from autoapply_agent.services.application_stages import ApplicationStage
from autoapply_agent.services.application_tracker import (
    ApplicationPatch,
    track_job,
    update_application,
)
from autoapply_agent.services.compensation import compensation_columns, compensation_from_text

SOURCES: tuple[tuple[str, str, str], ...] = (
    ("demo-greenhouse", "greenhouse", "https://boards.greenhouse.io/demo"),
    ("demo-lever", "lever", "https://jobs.lever.co/demo"),
    ("demo-workday", "workday", "https://demo.wd1.myworkdayjobs.com/careers"),
    ("demo-ashby", "ashby", "https://jobs.ashbyhq.com/demo"),
)
STEPS: dict[str, ApplicationStage] = {
    "S": ApplicationStage.SAVED,
    "A": ApplicationStage.APPLIED,
    "I": ApplicationStage.INTERVIEW,
    "O": ApplicationStage.OFFER,
    "X": ApplicationStage.ACCEPTED,
    "R": ApplicationStage.REJECTED,
}

# source index | company | title | location | score | stated pay ("-": none) | stage path,
# where each step is a stage letter (S saved, A applied, I interview, O offer, X accepted,
# R rejected) followed by how many days ago the application entered it.
HISTORY: tuple[str, ...] = (
    "0 | Acme Robotics | Senior Python Engineer | Remote | 0.92 | $185k-$215k/yr | S63 A62 I55 O9",
    "0 | Globex | Staff Platform Engineer | Remote | 0.88 | $200k-$240k/yr | A58 I49 R35",
    "0 | Initech | Backend Engineer, Payments | New York, NY | 0.74 | $160k-$190k/yr | S57 A56 R44",
    "0 | Hooli | Senior Backend Engineer | Remote | 0.86 | - | A50 R41",
    "0 | Umbrella Health | Data Platform Engineer | Remote - EU | 0.81 | €95k-€115k/yr | A43 I36",
    "0 | Stark Industries | Python Engineer | Austin, TX | 0.69 | $150k-$170k/yr | A40 R30",
    "0 | Wayne Enterprises | SRE | Remote | 0.83 | $175k-$205k/yr | A33 I25 R12",
    "0 | Cyberdyne | ML Platform Engineer | Remote | 0.90 | $190k-$230k/yr | A26 I19",
    "0 | Soylent | Backend Engineer | Remote | 0.77 | - | A19 I13 R5",
    "0 | Tyrell | Platform Engineer | San Francisco, CA | 0.72 | $170k-$200k/yr | A12",
    "0 | Massive Dynamic | Python Developer | Remote | 0.85 | $160k-$180k/yr | A6 I2",
    "0 | Aperture Labs | Senior Software Engineer | Remote | 0.80 | - | S3",
    "1 | Gringotts | Senior Python Engineer | London, UK | 0.71 | £85k-£100k/yr | A60 R53",
    "1 | Oscorp | Backend Engineer | New York, NY | 0.66 | - | A54",
    "1 | Vandelay Industries | Platform Engineer | Remote | 0.79 | $150k-$175k/yr | A47 I38 R31",
    "1 | Prestige Worldwide | Python Engineer | Remote | 0.62 | - | A39 I33 R25",
    "1 | Dunder Mifflin | Data Engineer | Scranton, PA | 0.58 | - | S36 R35",
    "1 | Pied Piper | Senior Backend Engineer | Remote | 0.87 | $180k-$210k/yr | A29 I22 R15",
    "1 | Bluth Company | Python Engineer | Remote | 0.68 | - | A15",
    "1 | Nakatomi Trading | SRE | Los Angeles, CA | 0.73 | $165k-$185k/yr | A8",
    "2 | MegaCorp | Senior Software Engineer | Remote | 0.70 | - | A65",
    "2 | Contoso | Platform Engineer | Seattle, WA | 0.75 | $155k-$185k/yr | A58 R20",
    "2 | Fabrikam | Backend Engineer | Remote | 0.64 | - | A51",
    "2 | Northwind | Python Engineer | Chicago, IL | 0.60 | - | A44 R43",
    "2 | Litware | Data Engineer | Remote | 0.67 | $140k-$160k/yr | A37",
    "2 | Adatum | Software Engineer | Remote | 0.63 | - | A30",
    "2 | Tailspin Toys | SRE | Denver, CO | 0.72 | - | A23 R9",
    "2 | Wingtip | Backend Engineer | Remote | 0.61 | - | A10",
    "3 | Hyperion Labs | Senior Python Engineer | Remote | 0.89 | $190k-$220k/yr | A34 I27 O14 R6",
    "3 | Rekall | Platform Engineer | Remote | 0.84 | $175k-$200k/yr | A21 I14",
    "3 | Gekko & Co | Backend Engineer | New York, NY | 0.70 | - | A11 R4",
    "3 | Monarch Solutions | ML Engineer | Remote | 0.76 | - | S2",
)


async def seed_analytics_demo() -> int:
    """Capture the demo jobs and replay their application histories.

    Returns:
        The number of applications tracked.

    Raises:
        SystemExit: If any table of the database already holds rows.
    """

    engine = create_engine(settings.database_url)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    now = utc_now()
    async with create_session_factory(engine)() as session:
        # Every table, not only the tracker's: a schedule without source ids, for example,
        # would start running the enabled demo sources.
        for table in Base.metadata.sorted_tables:
            if await session.scalar(select(func.count()).select_from(table)):
                raise SystemExit(
                    f"this database already holds {table.name}; demo data would mix "
                    "into your results, so seed an empty one"
                )
        sources = [
            SourceConfig(name=name, source_type=kind, base_url=url) for name, kind, url in SOURCES
        ]
        run = Run(
            id=str(uuid.uuid4()),
            status=RunStatus.COMPLETED.value,
            query="python platform backend",
            started_at=now - timedelta(days=70),
            finished_at=now - timedelta(days=70),
        )
        session.add_all([*sources, run])
        await session.flush()
        for index, row in enumerate(HISTORY):
            column, company, title, location, score, pay, path = (
                cell.strip() for cell in row.split("|")
            )
            source = int(column)
            steps = [(STEPS[step[0]], int(step[1:])) for step in path.split()]
            # Spread the moments over the working day so cohorts are not all at one time.
            offset = timedelta(hours=(index * 5) % 9)
            first_seen = now - timedelta(days=steps[0][1] + 1) - offset
            compensation = compensation_from_text(None if pay == "-" else pay)
            raw: dict[str, object] = {"source": sources[source].source_type}
            if compensation is not None:
                raw["compensation"] = compensation.to_payload()
            job = Job(
                run_id=run.id,
                source_config_id=sources[source].id,
                external_id=f"demo-{index + 1}",
                title=title,
                company=company,
                location=location,
                url=f"{sources[source].base_url}/jobs/{index + 1}",
                score=float(score),
                plan_steps=["Review fit with the decision trace"],
                raw=raw,
                created_at=first_seen,
                **compensation_columns(compensation),
            )
            session.add(job)
            await session.flush()
            stage, days_ago = steps[0]
            application, _ = await track_job(
                session, job.id, now=now - timedelta(days=days_ago) - offset, stage=stage
            )
            for stage, days_ago in steps[1:]:
                await update_application(
                    session,
                    application,
                    ApplicationPatch(stage=stage),
                    now=now - timedelta(days=days_ago) - offset,
                )
        await session.commit()
    await engine.dispose()
    return len(HISTORY)


if __name__ == "__main__":
    count = asyncio.run(seed_analytics_demo())
    print(
        f"seeded {count} applications with ten weeks of stage history into {settings.database_url}"
    )
