"""API tests for ``GET /jobs/skills`` and ``POST /jobs/skills/gap``."""

from __future__ import annotations

import asyncio
import csv
import hashlib
import io
import json
import logging
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from autoapply_agent.core.config import Settings
from autoapply_agent.core.time import utc_now
from autoapply_agent.db.base import Base
from autoapply_agent.db.models import Job, Run, RunStatus, SourceConfig
from autoapply_agent.db.session import create_engine, create_session_factory
from autoapply_agent.main import create_app
from autoapply_agent.services.resume_match import MAX_RESUME_CHARS
from autoapply_agent.services.skill_demand import SKILL_CSV_COLUMNS

if TYPE_CHECKING:
    from _pytest.logging import LogCaptureFixture

BASE_TIME = utc_now().replace(microsecond=0) - timedelta(hours=10, minutes=30)
CANARY = "CANARY-51c9"
RESUME = f"{CANARY}\nEngineer: Python, Postgres and k8s."


@dataclass(frozen=True)
class Posting:
    """One job row; ``pay`` is ``(currency, annual minimum, annual maximum)``."""

    title: str
    description: object = None
    company: str = "Acme"
    location: str = "Remote"
    pay: tuple[str, int, int] | None = None
    score: float = 0.5
    url: str | None = None


FEED = (
    Posting("Team Lead", "Python, PostgreSQL and Kafka.", "A", pay=("USD", 100, 200)),
    Posting("Analyst", "Python and k8s, Python again.", "B", location="Berlin", score=0.9),
    Posting("Analyst", "<p>SQL &amp; Kafka</p>", "C", pay=("EUR", 900, 1000)),
    Posting("Go Programmer", None, "D", location="Berlin", pay=("USD", 300, 500)),
    # The first posting again, from another board.
    Posting("Team Lead", "Python, PostgreSQL and Kafka.", "A, Inc."),
)

ClientFactory = Callable[[tuple[Posting, ...]], AbstractContextManager[TestClient]]


async def _seed(database_url: str, postings: tuple[Posting, ...]) -> None:
    """Create the schema and insert one run with ``postings``, oldest first."""

    engine = create_engine(database_url)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    async with create_session_factory(engine)() as session:
        session.add_all(
            [
                SourceConfig(id=1, name="s", source_type="greenhouse", base_url="https://g.io"),
                Run(id="run-a", status=RunStatus.COMPLETED.value, query="python"),
            ]
        )
        await session.flush()
        for index, item in enumerate(postings):
            currency, low, high = item.pay or (None, None, None)
            session.add(
                Job(
                    run_id="run-a",
                    source_config_id=1,
                    title=item.title,
                    company=item.company,
                    location=item.location,
                    url=item.url or f"https://jobs.example/{index}",
                    score=item.score,
                    plan_steps=[],
                    raw={} if item.description is None else {"description": item.description},
                    salary_currency=currency,
                    salary_min_annual=low,
                    salary_max_annual=high,
                    created_at=BASE_TIME + timedelta(hours=index),
                )
            )
        await session.commit()
    await engine.dispose()


@pytest.fixture()
def serve(sqlite_database_url: str) -> ClientFactory:
    """Seed the database with postings and serve them."""

    @contextmanager
    def factory(postings: tuple[Posting, ...]) -> Iterator[TestClient]:
        asyncio.run(_seed(sqlite_database_url, postings))
        settings = Settings(
            DATABASE_URL=sqlite_database_url, ENABLE_WORKER=False, ENVIRONMENT="test"
        )
        with TestClient(create_app(settings)) as client:
            yield client

    return factory


@pytest.fixture()
def client(serve: ClientFactory) -> Iterator[TestClient]:
    """Client over :data:`FEED`."""

    with serve(FEED) as client:
        yield client


def demand(client: TestClient, **params: Any) -> dict[str, Any]:
    """GET /jobs/skills as JSON."""

    response = client.get("/jobs/skills", params=params)
    assert response.status_code == 200, response.text
    report: dict[str, Any] = response.json()
    assert response.headers["x-total-count"] == str(report["total"])
    return report


def gap(client: TestClient, **body: Any) -> dict[str, Any]:
    """POST /jobs/skills/gap with :data:`RESUME` unless given."""

    response = client.post("/jobs/skills/gap", json={"resume_text": RESUME, **body})
    assert response.status_code == 200, response.text
    report: dict[str, Any] = response.json()
    return report


def counts(rows: list[dict[str, Any]]) -> dict[str, int]:
    """``{skill: jobs}`` in row order."""

    return {row["skill"]: row["jobs"] for row in rows}


# ---------------------------------------------------------------------------
# Demand
# ---------------------------------------------------------------------------


def test_counts_each_posting_once_with_share_and_interval(client: TestClient) -> None:
    report = demand(client)

    assert list(counts(report["skills"]).items()) == [
        ("kafka", 2),
        ("python", 2),
        ("go", 1),
        ("kubernetes", 1),
        ("postgresql", 1),
        ("sql", 1),
    ]
    python, go = report["skills"][1], report["skills"][2]
    assert (python["share"], python["ci_low"], python["ci_high"]) == (0.5, 0.15, 0.85)
    assert (go["share"], go["ci_low"], go["ci_high"]) == (0.25, 0.0456, 0.6994)
    assert report["jobs_matching"] == report["jobs_scanned"] == report["jobs_analyzed"] == 4
    assert report["jobs_without_description"] == 1
    assert report["scan_limit_reached"] is False
    assert any("1 of 4 jobs had no stored description, so only" in n for n in report["notes"])
    assert any(note.startswith("Small sample: 4 jobs") for note in report["notes"])


@pytest.mark.parametrize(
    "filters",
    [
        {},
        {"dedupe": False},
        {"q": "analyst"},
        {"company": "a", "remote": True},
        {"location": "berlin"},
        {"min_score": 0.8},
        {"source_config_id": 2},
        {"run_id": "run-a"},
        {"hours_old": 8},
        {"has_salary": False},
        {"salary_currency": "usd", "min_salary": 250},
    ],
    ids=json.dumps,
)
def test_both_endpoints_select_exactly_what_get_jobs_selects(
    client: TestClient, filters: dict[str, Any]
) -> None:
    listed = client.get("/jobs", params={"dedupe": True, **filters})
    expected = int(listed.headers["x-total-count"])

    assert demand(client, **filters)["jobs_matching"] == expected
    assert gap(client, **filters)["jobs_matching"] == expected


def test_described_only_leaves_title_only_jobs_out_of_the_denominator(
    serve: ClientFactory,
) -> None:
    postings = (
        Posting("Python Engineer", "Kafka", "A"),
        Posting("Python Engineer", None, "B"),
        Posting("Python Engineer", "<p>&nbsp;</p>\n", "C"),
        Posting("Python Engineer", {"text": "Kafka"}, "D"),
        Posting("Gardener", ["Prune", "Water"], "E"),
    )
    with serve(postings) as client:
        everything = demand(client)
        described = demand(client, described_only=True)

    assert (everything["jobs_analyzed"], everything["jobs_without_description"]) == (5, 3)
    assert counts(everything["skills"]) == {"python": 4, "kafka": 1}
    assert everything["jobs_without_skills"] == 1
    assert (described["jobs_analyzed"], described["jobs_without_description"]) == (2, 3)
    assert {row["skill"]: row["share"] for row in described["skills"]} == {
        "python": 0.5,
        "kafka": 0.5,
    }
    assert any("and were left out" in note for note in described["notes"])


def test_no_matching_job_is_an_empty_report(client: TestClient) -> None:
    report = demand(client, q="nothing-like-this")

    assert (report["jobs_analyzed"], report["total"], report["skills"]) == (0, 0, [])
    assert report["pay"]["currency"] is None
    for output in ("csv", "markdown"):
        response = client.get("/jobs/skills", params={"q": "nothing-like-this", "format": output})
        assert response.status_code == 200


# ---------------------------------------------------------------------------
# Pay
# ---------------------------------------------------------------------------

PAID = (
    *(
        Posting("Dev", "Python", f"usd-{n}", pay=("USD", n * 1000, n * 1000 + 500))
        for n in (100, 110, 120, 130)
    ),
    Posting("Dev", "Python and Rust", "usd-5", pay=("USD", 900_000, 900_500)),
    Posting("Dev", "Rust", "usd-6", pay=("USD", 200_000, 200_500)),
    *(Posting("Dev", "Python", f"eur-{n}", pay=("EUR", n, n)) for n in (1, 2)),
    Posting("Dev", "Python", "no-pay"),
)


def test_pay_uses_one_currency_and_hides_medians_over_few_jobs(serve: ClientFactory) -> None:
    with serve(PAID) as client:
        common = demand(client)
        euro = demand(client, pay_currency="eur")
        by_pay = demand(client, sort="pay")

    python, rust = common["skills"]
    assert (python["skill"], python["jobs"]) == ("python", 8)
    # Median of the five USD midpoints 100250 .. 130250, 900250; the euro amounts are left out.
    assert (python["pay_jobs"], python["pay_median_annual"]) == (5, 120_250)
    assert (rust["pay_jobs"], rust["pay_median_annual"]) == (2, None)
    assert common["pay"] == {
        "currency": "USD",
        "currency_basis": "most_common",
        "min_jobs": 5,
        "jobs_by_currency": {"USD": 6, "EUR": 2},
        "pay_jobs": 6,
        "pay_median_annual": 125_250,
    }
    assert any("left out (EUR 2)" in note for note in common["notes"])
    assert any("not what the skill is worth" in note for note in common["notes"])
    # Asking for another currency changes the medians, not which jobs are counted.
    assert (euro["pay"]["currency"], euro["pay"]["currency_basis"]) == ("EUR", "requested")
    assert euro["jobs_analyzed"] == 9
    assert (euro["skills"][0]["pay_jobs"], euro["skills"][0]["pay_median_annual"]) == (2, None)
    assert [row["skill"] for row in by_pay["skills"]] == ["python", "rust"]


@pytest.mark.parametrize(
    ("params", "location"),
    [
        ({"pay_currency": "XXQ"}, "pay_currency"),
        ({"pay_currency": "EUR", "salary_currency": "USD"}, "pay_currency"),
        ({"min_salary": 10}, "salary_currency"),
        ({"min_jobs": 0}, "min_jobs"),
        ({"limit": 501}, "limit"),
        ({"sort": "newest"}, "sort"),
        ({"format": "xml"}, "format"),
    ],
)
def test_unsupported_queries_are_422(
    client: TestClient, params: dict[str, Any], location: str
) -> None:
    response = client.get("/jobs/skills", params=params)

    assert response.status_code == 422
    assert [error["loc"] for error in response.json()["detail"]] == [["query", location]]


# ---------------------------------------------------------------------------
# Ordering and output formats
# ---------------------------------------------------------------------------


def test_sort_min_jobs_and_limit(serve: ClientFactory) -> None:
    postings = (
        *(Posting("Dev", "Scala, Rust", f"s{n}", pay=("USD", 10, 10)) for n in range(5)),
        *(Posting("Dev", "Rust", f"r{n}", pay=("USD", 90, 90)) for n in range(6)),
        *(Posting("Dev", "PHP", f"p{n}", pay=("USD", 99, 99)) for n in range(4)),
    )
    with serve(postings) as client:
        by_demand, by_pay, by_name = (
            demand(client, sort=sort) for sort in ("demand", "pay", "name")
        )
        frequent = demand(client, min_jobs=5, limit=1)

    assert counts(by_demand["skills"]) == {"rust": 11, "scala": 5, "php": 4}
    # Four jobs are too few for a median, so php comes last although its jobs state the most.
    assert [(row["skill"], row["pay_median_annual"]) for row in by_pay["skills"]] == [
        ("rust", 90),
        ("scala", 10),
        ("php", None),
    ]
    assert [row["skill"] for row in by_name["skills"]] == ["php", "rust", "scala"]
    assert (counts(frequent["skills"]), frequent["total"]) == ({"rust": 11}, 2)


def test_csv_and_markdown_carry_the_coverage_of_the_numbers(client: TestClient) -> None:
    table = client.get("/jobs/skills", params={"format": "csv", "limit": 2})
    document = client.get("/jobs/skills", params={"format": "markdown", "q": "analyst ||"})
    analysts = client.get("/jobs/skills", params={"format": "markdown", "q": "analyst"})

    assert table.headers["content-type"] == "text/csv; charset=utf-8"
    assert table.headers["content-disposition"].startswith('attachment; filename="skill-demand-')
    assert table.headers["x-total-count"] == "6"
    header, first, _second = csv.reader(io.StringIO(table.text))
    assert tuple(header) == SKILL_CSV_COLUMNS
    assert dict(zip(header, first, strict=True)) == {
        "skill": "kafka",
        "jobs": "2",
        "jobs_analyzed": "4",
        "share": "0.5",
        "ci_low": "0.15",
        "ci_high": "0.85",
        "pay_currency": "USD",
        "pay_jobs": "1",
        "pay_median_annual": "",
        "jobs_matching": "4",
        "jobs_without_description": "1",
        "scan_limit_reached": "false",
    }
    assert document.headers["content-type"] == "text/markdown; charset=utf-8"
    assert "q=analyst \\|\\|" in document.text
    assert "| kafka | 1 | 50.0% | 9.4-90.5% | - (n=1) |" in analysts.text
    assert "not the job market" in analysts.text


# ---------------------------------------------------------------------------
# Gap
# ---------------------------------------------------------------------------


def test_gap_splits_demanded_skills_and_explains_implied_ones(client: TestClient) -> None:
    report = gap(client)
    shortest = gap(client, limit=1, min_jobs=2)

    assert counts(report["present"]) == {"python": 2, "kubernetes": 1, "postgresql": 1, "sql": 1}
    assert {row["skill"]: row["implied_by"] for row in report["present"]} == {
        "python": [],
        "kubernetes": [],
        "postgresql": [],
        "sql": ["postgresql"],
    }
    assert counts(report["missing"]) == {"kafka": 2, "go": 1}
    assert (report["present_total"], report["missing_total"]) == (4, 2)
    assert report["resume_skills"] == ["kubernetes", "postgresql", "python"]
    # Same numbers as the demand report.
    rows = {row["skill"]: row for row in demand(client)["skills"]}
    assert all(row == rows[row["skill"]] for row in report["missing"])
    assert counts(shortest["present"]) == {"python": 2}
    assert counts(shortest["missing"]) == {"kafka": 2}
    assert (shortest["present_total"], shortest["missing_total"]) == (1, 1)


@pytest.mark.parametrize(
    ("body", "error_type", "location"),
    [
        ({"resume_text": CANARY + "x" * MAX_RESUME_CHARS}, "string_too_long", "resume_text"),
        ({"resume_text": " \n "}, "resume_blank", "resume_text"),
        ({"resume_text": RESUME, "notes": CANARY}, "extra_forbidden", "notes"),
        ({"resume_text": RESUME, "pay_currency": "XXQ"}, "currency_code", "pay_currency"),
        (
            {"resume_text": RESUME, "pay_currency": "EUR", "salary_currency": "USD"},
            "value_error",
            "pay_currency",
        ),
        ({"resume_text": RESUME, "min_salary": 5}, "value_error", "salary_currency"),
    ],
)
def test_invalid_gap_bodies_are_422_without_echoing_input(
    client: TestClient, body: dict[str, Any], error_type: str, location: str
) -> None:
    response = client.post("/jobs/skills/gap", json=body)

    assert response.status_code == 422
    assert [(error["type"], error["loc"]) for error in response.json()["detail"]] == [
        (error_type, ["body", location])
    ]
    assert CANARY not in response.text and "Engineer:" not in response.text


def test_gap_caps_the_body_and_takes_json_only(client: TestClient) -> None:
    oversized = client.post("/jobs/skills/gap", json={"resume_text": "a" * (1024 * 1024)})
    form = client.post("/jobs/skills/gap", data={"resume_text": RESUME})

    assert oversized.status_code == 413
    assert form.status_code == 415
    assert form.json() == {
        "detail": "Send the skill gap request as JSON (Content-Type: application/json)."
    }


def test_gap_never_logs_or_stores_the_resume(
    client: TestClient, sqlite_database_url: str, caplog: LogCaptureFixture
) -> None:
    async def table_counts() -> dict[str, int]:
        engine = create_engine(sqlite_database_url)
        try:
            async with engine.connect() as connection:
                return {
                    table: (
                        await connection.execute(text(f"SELECT count(*) FROM {table}"))
                    ).scalar_one()
                    for table in Base.metadata.tables
                }
        finally:
            await engine.dispose()

    before = asyncio.run(table_counts())
    with caplog.at_level(logging.DEBUG):
        report = gap(client)
        client.post("/jobs/skills/gap", json={"resume_text": RESUME, "limit": 0})

    logged = "\n".join(
        f"{record.name} {record.getMessage()} {record.args!r}" for record in caplog.records
    )
    digest = hashlib.sha256(RESUME.encode()).hexdigest()
    assert f"jobs_skill_gap resume_sha256={digest}" in logged
    assert CANARY not in logged and "Engineer:" not in logged
    assert CANARY not in json.dumps(report)
    assert asyncio.run(table_counts()) == before
    database = Path(sqlite_database_url.removeprefix("sqlite+aiosqlite:///"))
    for path in database.parent.iterdir():
        assert CANARY.encode() not in path.read_bytes(), path.name


def test_openapi_documents_the_gap_body(client: TestClient) -> None:
    paths = client.get("/openapi.json").json()["paths"]

    schema = paths["/jobs/skills/gap"]["post"]["requestBody"]["content"]["application/json"][
        "schema"
    ]
    assert schema["required"] == ["resume_text"]
    assert schema["additionalProperties"] is False
