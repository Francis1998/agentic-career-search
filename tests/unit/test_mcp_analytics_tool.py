"""MCP ``application_analytics``: the analytics report as a read-only tool."""

from __future__ import annotations

import asyncio
import re
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from autoapply_agent.mcp.database import open_read_only_database
from autoapply_agent.mcp.schema import validate
from autoapply_agent.mcp.server import CareerSearchMcpServer
from autoapply_agent.mcp.tools import TOOLS_BY_NAME
from tests.integration.test_jobs_match_api import MATCH_JOBS, _seed, app_client
from tests.unit.test_mcp_application_tools import result_of

TOOL = "application_analytics"
SECOND_PRECISION = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")


@pytest.fixture()
def database_url(sqlite_database_url: str) -> str:
    """Three applications tracked through the HTTP API: interview, rejected, saved."""

    asyncio.run(_seed(sqlite_database_url, MATCH_JOBS))
    for client in app_client(sqlite_database_url):
        acme = client.post("/applications", json={"job_id": 1}).json()
        client.patch(f"/applications/{acme['id']}", json={"stage": "applied"})
        client.patch(f"/applications/{acme['id']}", json={"stage": "interview"})
        hooli = client.post("/applications", json={"job_id": 2, "stage": "applied"}).json()
        client.patch(f"/applications/{hooli['id']}", json={"stage": "rejected"})
        client.post("/applications", json={"job_id": 3})
    return sqlite_database_url


@pytest.fixture()
async def server(database_url: str) -> AsyncIterator[CareerSearchMcpServer]:
    """A read-only server over the tracked applications."""

    engine, session_factory = open_read_only_database(database_url)
    try:
        yield CareerSearchMcpServer(session_factory)
    finally:
        await engine.dispose()


async def test_report_conforms_to_the_output_schema_with_a_text_summary(
    server: CareerSearchMcpServer,
) -> None:
    result = await result_of(server, TOOL, {"timezone": "America/Los_Angeles", "weeks": 3})

    assert result["isError"] is False, result["content"][0]["text"]
    structured = result["structuredContent"]
    assert validate(structured, TOOLS_BY_NAME[TOOL].output_schema, "out") == []
    assert [step["reached"] for step in structured["funnel"]] == [3, 2, 1, 0, 0]
    assert structured["summary"]["interview_rate"]["denominator"] == 2
    assert structured["cohorts"]["timezone"] == "America/Los_Angeles"
    assert len(structured["cohorts"]["weeks"]) == 3
    assert structured["as_of"].endswith("Z")
    assert datetime.fromisoformat(structured["as_of"]).utcoffset() == timedelta(0)
    text = result["content"][0]["text"]
    assert "Funnel: saved 3 → applied 2 → interview 1 → offer 0 → accepted 0" in text
    assert "Response 100.0% (95% CI 34.2-100.0%, n=2, small sample)" in text
    assert "greenhouse: interview 100.0% (95% CI 20.6-100.0%, n=1, small sample)" in text
    assert "Note: Breakdowns and cohorts describe your own history" in text


async def test_filters_as_of_and_stale_listing(server: CareerSearchMcpServer) -> None:
    lever = await result_of(server, TOOL, {"source": "lever"})
    past = await result_of(server, TOOL, {"as_of": "2000-01-01"})
    future = await result_of(
        server, TOOL, {"as_of": "2099-01-01T00:00:00Z", "stale_after_days": 30}
    )

    assert lever["structuredContent"]["summary"]["applications"] == 1
    assert lever["structuredContent"]["filters"]["source"] == "lever"
    assert past["structuredContent"]["summary"]["applications"] == 0
    stale = future["structuredContent"]["stale"]
    assert stale["count"] == 2
    assert [item["stage"] for item in stale["applications"]] == ["interview", "saved"]
    assert all(SECOND_PRECISION.match(item["entered_stage_at"]) for item in stale["applications"])
    assert validate(future["structuredContent"], TOOLS_BY_NAME[TOOL].output_schema, "out") == []


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        (
            {"timezone": "Mars/Olympus_Mons"},
            "timezone must be an IANA time zone name such as America/Los_Angeles.",
        ),
        (
            {"applied_after": "2026-11-02", "applied_before": "2026-11-01"},
            "applied_before must be later than applied_after.",
        ),
        (
            {"as_of": "next tuesday"},
            "as_of must be an ISO-8601 date or date-time such as 2026-11-01T00:00:00Z.",
        ),
        (
            {"as_of": "0001-01-03T00:00:00Z"},
            "as_of must be between 1900-01-01T00:00:00Z and 9999-01-01T00:00:00Z.",
        ),
        ({"weeks": 0}, None),
        ({"source": "nope"}, None),
    ],
)
async def test_invalid_arguments_are_tool_errors_that_do_not_echo_them(
    server: CareerSearchMcpServer, arguments: dict[str, Any], message: str | None
) -> None:
    result = await result_of(server, TOOL, arguments)

    assert result["isError"] is True
    text = result["content"][0]["text"]
    if message is not None:
        assert text == message
    assert "Olympus" not in text and "tuesday" not in text


async def test_list_applications_takes_the_shared_scope_filters(
    server: CareerSearchMcpServer,
) -> None:
    result = await result_of(server, "list_applications", {"source": "greenhouse"})
    dated = await result_of(server, "list_applications", {"applied_before": "2000-01-01"})

    assert result["isError"] is False, result["content"][0]["text"]
    assert [item["job_id"] for item in result["structuredContent"]["applications"]] == [3, 1]
    assert dated["structuredContent"]["total"] == 0


async def test_as_of_and_applied_bounds_are_echoed_exactly(server: CareerSearchMcpServer) -> None:
    result = await result_of(
        server,
        TOOL,
        {"as_of": "2030-01-01T12:00:00.9Z", "applied_after": "2026-01-01T00:00:00.25Z"},
    )

    structured = result["structuredContent"]
    assert datetime.fromisoformat(structured["as_of"]) == datetime(
        2030, 1, 1, 12, 0, 0, 900_000, tzinfo=UTC
    )
    assert datetime.fromisoformat(structured["filters"]["applied_after"]) == datetime(
        2026, 1, 1, 0, 0, 0, 250_000, tzinfo=UTC
    )
    assert validate(structured, TOOLS_BY_NAME[TOOL].output_schema, "out") == []
    assert result["content"][0]["text"].startswith("As of 2030-01-01T12:00:00.900000Z:")


@pytest.mark.parametrize(
    ("tool", "name"),
    [
        (TOOL, "as_of"),
        (TOOL, "applied_after"),
        (TOOL, "applied_before"),
        ("list_applications", "applied_after"),
        ("list_applications", "applied_before"),
    ],
)
def test_date_arguments_do_not_claim_the_strict_date_time_format(tool: str, name: str) -> None:
    # They accept dates and naive date-times such as 2026-11-02, which a client enforcing
    # JSON Schema's RFC 3339 "date-time" format would reject before calling the tool.
    assert "format" not in TOOLS_BY_NAME[tool].input_schema["properties"][name]
