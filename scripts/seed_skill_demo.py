"""Seed a local database with a month of synthetic jobs for the skill-demand demo.

Usage::

    export DATABASE_URL=sqlite+aiosqlite:///./skill-demo.db
    uv run python scripts/seed_skill_demo.py

Inserts 25 made-up postings: 20 backend roles of the last month (one of them captured from
two boards, two without a stored description), one older backend role and three other roles.
Stated pay goes through the extractor discovery uses. The script only seeds a database that
holds no jobs, so demo data never mixes into real results.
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
from autoapply_agent.services.compensation import compensation_columns, compensation_from_text

# days ago | company | title | location | description ("-": only the title was stored)
JOBS: tuple[str, ...] = (
    "1 | Acme Robotics | Senior Backend Engineer | Remote - US | Python, FastAPI, PostgreSQL and "
    "Kafka on AWS with Docker and Kubernetes. Pay: $170,000 - $200,000 per year.",
    # The same posting on a second board: counted once.
    "1 | Acme Robotics, Inc. | Senior Backend Engineer | Remote - US | Python, FastAPI, "
    "PostgreSQL and Kafka on AWS with Docker and Kubernetes. Pay: $170,000 - $200,000 per year.",
    "2 | Globex | Backend Engineer | New York, NY | Go services on Kubernetes and AWS, gRPC, "
    "PostgreSQL, Terraform. Pay: $180,000 - $220,000 per year.",
    "3 | Initech | Backend Engineer, Payments | New York, NY | Java and Spring Boot on PostgreSQL "
    "and Kafka. Pay: $150,000 - $175,000 per year.",
    "4 | Hooli | Backend Engineer, Search | Remote - US | Python, Elasticsearch and Redis on AWS "
    "with Docker. Pay: $155,000 - $185,000 per year.",
    "5 | Umbrella Health | Backend Developer | Boston, MA | Python, Django and PostgreSQL; Docker "
    "and CI/CD. Pay: $130,000 - $150,000 per year.",
    "6 | Stark Industries | Senior Backend Engineer, Platform | Remote - US | Go and Kafka on "
    "Kubernetes with Terraform on AWS. Pay: $190,000 - $230,000 per year.",
    "7 | Wayne Enterprises | Backend Engineer | Remote - US | Python and Go microservices, "
    "PostgreSQL, Redis, Kubernetes, AWS. Pay: $165,000 - $195,000 per year.",
    "8 | Vandelay Industries | Backend Engineer | Berlin, Germany | Python, PostgreSQL and "
    "Docker on GCP. Salary: \u20ac70.000 - \u20ac85.000 per year.",
    "9 | Soylent | Backend Engineer | Amsterdam, Netherlands | Go, Kafka and Kubernetes. "
    "Salary: \u20ac80.000 - \u20ac95.000 per year.",
    "10 | Wonka Labs | Backend Engineer | Remote - US | -",
    "11 | Cyberdyne | Senior Backend Engineer (Python) | Austin, TX | -",
    "12 | Pied Piper | Backend Engineer, Storage | Palo Alto, CA | Go, distributed systems, "
    "Kafka and Kubernetes on AWS. Pay: $185,000 - $215,000 per year.",
    "14 | Duff Logistics | Backend Developer | Chicago, IL | Java, SQL and REST APIs. "
    "Competitive salary.",
    "15 | Oscorp | Backend Engineer, Data | Remote - US | Python, Airflow, Spark and SQL on AWS. "
    "Pay: $160,000 - $190,000 per year.",
    "17 | Tyrell | Backend Engineer | Los Angeles, CA | Python, FastAPI, Redis and Docker. "
    "Pay: $145,000 - $165,000 per year.",
    "19 | Aperture | Senior Backend Engineer | Seattle, WA | Kafka, Java and Kubernetes on AWS; "
    "observability with Prometheus and Grafana. Pay: $175,000 - $205,000 per year.",
    "21 | Gringotts | Backend Engineer, Ledger | Remote - US | PostgreSQL, Kafka, Python and "
    "distributed systems. Pay: $168,000 - $198,000 per year.",
    "23 | Monarch | Backend Engineer | Denver, CO | Node.js, TypeScript and PostgreSQL with "
    "Docker. Pay: $135,000 - $155,000 per year.",
    "26 | Dunder Mifflin | Backend Developer | Scranton, PA | PHP, MySQL and Redis. "
    "Pay: $95,000 - $115,000 per year.",
    "28 | Massive Dynamic | Backend Engineer | Remote - US | Python, AWS, Docker, Terraform and "
    "CI/CD. Pay: $158,000 - $182,000 per year.",
    "45 | Black Mesa | Backend Engineer | Remote - US | Ruby on Rails and MySQL. "
    "Pay: $120,000 - $140,000 per year.",
    "2 | Hooli | Data Engineer | Berlin, Germany | Spark, Airflow, dbt and SQL on GCP.",
    "6 | Globex | Frontend Engineer | Remote - US | React, TypeScript and CSS. "
    "Pay: $150,000 - $180,000 per year.",
    "13 | Acme Robotics | Machine Learning Engineer | Remote - US | Python, PyTorch and MLOps. "
    "Pay: $190,000 - $240,000 per year.",
)


async def seed_skill_demo() -> int:
    """Insert one completed run with the demo jobs.

    Returns:
        Number of jobs inserted.

    Raises:
        SystemExit: If the database already holds jobs.
    """

    engine = create_engine(settings.database_url)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    now = utc_now()
    async with create_session_factory(engine)() as session:
        if await session.scalar(select(func.count()).select_from(Job)):
            raise SystemExit("this database already holds jobs; seed an empty one")
        source = SourceConfig(
            name="skill-demo",
            source_type="greenhouse",
            base_url="https://boards.greenhouse.io/demo",
        )
        run = Run(
            id=str(uuid.uuid4()),
            status=RunStatus.COMPLETED.value,
            query="backend engineer",
            started_at=now,
            finished_at=now,
        )
        session.add_all([source, run])
        await session.flush()
        for number, row in enumerate(JOBS, start=1):
            days_ago, company, title, location, description = (
                cell.strip() for cell in row.split("|")
            )
            raw: dict[str, object] = {"source": source.source_type}
            compensation = compensation_from_text(None if description == "-" else description)
            if description != "-":
                raw["description"] = description
            if compensation is not None:
                raw["compensation"] = compensation.to_payload()
            session.add(
                Job(
                    run_id=run.id,
                    source_config_id=source.id,
                    external_id=f"demo-{number}",
                    title=title,
                    company=company,
                    location=location,
                    url=f"{source.base_url}/jobs/{number}",
                    score=0.7,
                    plan_steps=["Review fit with the decision trace"],
                    raw=raw,
                    created_at=now - timedelta(days=int(days_ago)),
                    **compensation_columns(compensation),
                )
            )
        await session.commit()
    await engine.dispose()
    return len(JOBS)


if __name__ == "__main__":
    count = asyncio.run(seed_skill_demo())
    print(f"seeded {count} synthetic jobs into {settings.database_url}")
