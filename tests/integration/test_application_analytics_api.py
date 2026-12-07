"""API tests for ``GET /applications/analytics`` and the scope filters it shares."""

from __future__ import annotations

import csv
import io
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from autoapply_agent.core.time import utc_now
from autoapply_agent.services.application_analytics_render import ANALYTICS_CSV_COLUMNS
from tests.integration.test_jobs_match_api import MATCH_JOBS, MatchJob, client_for

# Job ids follow insertion order: acme 1 (greenhouse), hooli 2 (lever), initech 3,
# globex 4 (lever), acme-mirror 5, sre 6, evil 7 (greenhouse), linky 8 (lever).
ACME, HOOLI, GLOBEX, EVIL, LINKY = 1, 2, 4, 7, 8
EVIL_COMPANY = '=HYPERLINK("https://evil.example","x")'
HOSTILE = (
    MatchJob(
        "evil", "run-a", 1, "Staff Engineer", EVIL_COMPANY, "Remote", "https://e.example/1", 0.9, 6
    ),
    MatchJob(
        "linky",
        "run-a",
        2,
        "Engineer | ![x](https://evil.example/p.png)",
        "[click](https://evil.example)",
        "Paris",
        "https://e.example/2",
        0.7,
        7,
    ),
)  # fmt: skip


def send(client: TestClient, method: str, url: str, **body: Any) -> dict[str, Any]:
    """Send a tracker write and return its JSON body."""

    response = client.request(method, url, json=body or None)
    assert response.status_code in (200, 201), response.text
    result: dict[str, Any] = response.json()
    return result


@pytest.fixture()
def client(sqlite_database_url: str) -> Iterator[TestClient]:
    """Five applications tracked through the HTTP API (one archived)."""

    for client in client_for(sqlite_database_url, (*MATCH_JOBS, *HOSTILE)):
        acme = send(client, "POST", "/applications", job_id=ACME)
        send(client, "PATCH", f"/applications/{acme['id']}", stage="applied")
        send(client, "PATCH", f"/applications/{acme['id']}", stage="interview")
        hooli = send(client, "POST", "/applications", job_id=HOOLI, stage="applied")
        send(client, "PATCH", f"/applications/{hooli['id']}", stage="rejected")
        follow_up = (utc_now() + timedelta(days=3)).replace(microsecond=0).isoformat()
        send(client, "POST", "/applications", job_id=GLOBEX, next_action_at=follow_up)
        send(client, "POST", "/applications", job_id=EVIL, stage="applied")
        linky = send(client, "POST", "/applications", job_id=LINKY)
        send(client, "POST", f"/applications/{linky['id']}/archive")
        yield client


def analytics(client: TestClient, **params: Any) -> dict[str, Any]:
    """``GET /applications/analytics`` as JSON."""

    response = client.get("/applications/analytics", params=params)
    assert response.status_code == 200, response.text
    report: dict[str, Any] = response.json()
    return report


def test_report_counts_the_tracked_history(client: TestClient) -> None:
    report = analytics(client)

    assert report["summary"]["applications"] == 4
    assert [step["reached"] for step in report["funnel"]] == [4, 3, 1, 0, 0]
    assert report["summary"]["response_rate"] == {
        "numerator": 2,
        "denominator": 3,
        "rate": 0.6667,
        "ci_low": 0.2077,
        "ci_high": 0.9385,
        "small_sample": True,
    }
    assert (report["response"]["responded"], report["response"]["awaiting"]) == (2, 1)
    assert report["outcomes"]["rejected_at"]["applied"] == 1
    sources = report["breakdowns"][0]
    assert sources["dimension"] == "source"
    assert [(group["key"], group["applications"]) for group in sources["groups"]] == [
        ("greenhouse", 2),
        ("lever", 2),
    ]
    assert report["timezone"] == "UTC"
    assert len(report["cohorts"]["weeks"]) == 12
    assert report["filters"]["include_archived"] is False
    assert analytics(client, include_archived=True)["summary"]["applications"] == 5
    assert analytics(client, as_of="2000-01-01T00:00:00Z")["summary"]["applications"] == 0


def test_scope_filters_are_shared_with_list_board_export_and_calendar(client: TestClient) -> None:
    def listed(**params: Any) -> list[int]:
        response = client.get("/applications", params=params)
        assert response.status_code == 200, response.text
        return sorted(item["job_id"] for item in response.json())

    hour_ago = (utc_now() - timedelta(hours=1)).isoformat()
    assert listed(source="greenhouse") == [ACME, EVIL]
    assert listed(source="lever", include_archived=True) == [HOOLI, GLOBEX, LINKY]
    assert listed(source_config_id=2) == [HOOLI, GLOBEX]
    assert listed(applied_after=hour_ago) == [ACME, HOOLI, EVIL]
    assert listed(applied_before=hour_ago) == []
    assert client.get("/applications/board", params={"source": "lever"}).json()["total"] == 2
    export = client.get("/applications/export", params={"source": "greenhouse"})
    assert export.headers["X-Total-Count"] == "2"
    calendar = client.get("/applications/calendar.ics", params={"source": "lever"}).text
    assert calendar.count("BEGIN:VEVENT") == 1
    assert (
        "BEGIN:VEVENT"
        not in client.get("/applications/calendar.ics", params={"source": "greenhouse"}).text
    )
    report = analytics(client, source="lever", applied_after=hour_ago)
    assert report["summary"]["applications"] == 1
    assert report["filters"]["source"] == "lever"


@pytest.mark.parametrize(
    ("url", "params", "field"),
    [
        ("/applications/analytics", {"timezone": "Mars/Base"}, "timezone"),
        ("/applications/analytics", {"as_of": "9999-12-31T23:59:59-01:00"}, "as_of"),
        # The cohort window and the local time of as_of must stay inside datetime's range.
        ("/applications/analytics", {"as_of": "0001-01-03T00:00:00Z"}, "as_of"),
        (
            "/applications/analytics",
            {"as_of": "9999-12-31T23:00:00Z", "timezone": "Pacific/Kiritimati"},
            "as_of",
        ),
        ("/applications/analytics", {"weeks": 0}, "weeks"),
        ("/applications/analytics", {"stale_after_days": 400}, "stale_after_days"),
        ("/applications/analytics", {"format": "xml"}, "format"),
        ("/applications/analytics", {"source": "nope"}, "source"),
        (
            "/applications/analytics",
            {"applied_after": "2026-11-02", "applied_before": "2026-11-01"},
            "applied_before",
        ),
        ("/applications", {"applied_after": "0001-01-01T00:00:00+01:00"}, "applied_after"),
        (
            "/applications/board",
            {"applied_before": "2026-11-01", "applied_after": "2026-11-01"},
            "applied_before",
        ),
    ],
)  # fmt: skip
def test_invalid_parameters_are_422(
    client: TestClient, url: str, params: dict[str, Any], field: str
) -> None:
    response = client.get(url, params=params)

    assert response.status_code == 422, response.text
    assert [error["loc"] for error in response.json()["detail"]] == [["query", field]]


def test_csv_is_tidy_quoted_and_formula_safe(client: TestClient) -> None:
    response = client.get("/applications/analytics", params={"format": "csv", "weeks": 2})

    assert response.status_code == 200
    assert response.headers["content-type"] == "text/csv; charset=utf-8"
    assert response.headers["content-disposition"].startswith(
        'attachment; filename="application-analytics-'
    )
    lines = response.text.split("\r\n")
    assert all(line.startswith('"') for line in lines if line)
    rows = list(csv.reader(io.StringIO(response.text)))
    assert tuple(rows[0]) == ANALYTICS_CSV_COLUMNS
    by_metric = {(row[0], row[2], row[3]): row for row in rows[1:]}
    assert by_metric[("summary", "", "response_rate")][4:] == [
        "0.6667",
        "2",
        "3",
        "0.2077",
        "0.9385",
        "true",
    ]
    companies = [row[2] for row in rows if row[0] == "breakdown" and row[1] == "company"]
    assert "'" + EVIL_COMPANY in companies
    assert not any(cell.startswith(("=", "+", "-", "@")) for row in rows for cell in row)


def test_markdown_escapes_captured_text(client: TestClient) -> None:
    response = client.get(
        "/applications/analytics",
        params={"format": "markdown", "include_archived": True, "stale_after_days": 1, "weeks": 1},
    )

    assert response.status_code == 200
    assert response.headers["content-type"] == "text/markdown; charset=utf-8"
    text = response.text
    assert text.startswith("# Job-search analytics\n")
    assert "| greenhouse | 2 | 2 |" in text
    assert "\\[click\\]\\(https://evil.example\\)" in text
    assert "](https://evil.example" not in text
    assert "## Reading these numbers" in text


def test_markdown_breakdowns_carry_intervals_and_an_omitted_stale_listing_is_not_none(
    client: TestClient,
) -> None:
    text = client.get(
        "/applications/analytics",
        params={"format": "markdown", "as_of": "2099-01-01T00:00:00Z", "stale_limit": 0},
    ).text

    greenhouse = next(line for line in text.splitlines() if line.startswith("| greenhouse |"))
    # acme responded (interview), evil is still waiting: 1 of 2, Wilson 0.0945-0.9055.
    assert "50.0% (9.4-90.5%) of 2*" in greenhouse
    stale = text.split("## Stale", 1)[1].split("##", 1)[0]
    assert "(3)" in stale
    assert "None." not in stale
    assert "listing omitted (stale_limit=0)" in stale


def test_csv_echoes_the_exact_as_of_it_was_computed_for(client: TestClient) -> None:
    response = client.get(
        "/applications/analytics", params={"format": "csv", "as_of": "2030-01-01T12:00:00.9Z"}
    )

    rows = list(csv.reader(io.StringIO(response.text)))
    as_of = next(row[4] for row in rows if row[0] == "report" and row[3] == "as_of")
    assert datetime.fromisoformat(as_of) == datetime(2030, 1, 1, 12, 0, 0, 900_000, tzinfo=UTC)


def test_markdown_shows_the_exact_as_of_it_was_computed_for(client: TestClient) -> None:
    text = client.get(
        "/applications/analytics",
        params={"format": "markdown", "as_of": "2030-01-01T12:00:00.9Z"},
    ).text

    assert "As of 2030-01-01T12:00:00.900000Z ·" in text
