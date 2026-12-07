"""MCP ``list_interviews`` / ``list_contacts``: read-only views of interviews and contacts."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from autoapply_agent.core.time import utc_now
from autoapply_agent.mcp.database import open_read_only_database
from autoapply_agent.mcp.schema import validate
from autoapply_agent.mcp.server import CareerSearchMcpServer
from autoapply_agent.mcp.tools import LIST_NOTES_PREVIEW_CHARS, TOOLS_BY_NAME
from autoapply_agent.services.interviews import day_start
from autoapply_agent.services.job_export import rfc3339
from tests.integration.test_jobs_match_api import MATCH_JOBS, _seed, app_client
from tests.unit.test_mcp_application_tools import result_of

LONG_NOTES = "Prep: " + "consistent hashing " * 30


def _at(days: float) -> str:
    """An RFC 3339 instant ``days`` from now."""

    return (utc_now() + timedelta(days=days)).replace(microsecond=0).isoformat()


@pytest.fixture()
def database_url(sqlite_database_url: str) -> str:
    """Two applications (one archived later), three contacts and four interviews."""

    asyncio.run(_seed(sqlite_database_url, MATCH_JOBS))
    for client in app_client(sqlite_database_url):
        acme = client.post("/applications", json={"job_id": 1, "stage": "applied"}).json()["id"]
        hooli = client.post("/applications", json={"job_id": 2}).json()["id"]
        sam = client.post(
            "/contacts",
            json={
                "name": "Sam Lee",
                "title": "Recruiter",
                "tags": ["recruiting"],
                "notes": LONG_NOTES,
            },
        ).json()["id"]
        ana = client.post("/contacts", json={"name": "Ana Ruiz", "company": "Acme"}).json()["id"]
        client.post("/contacts", json={"name": "Zoe Park"})
        client.put(f"/applications/{acme}/contacts/{sam}", json={"relationship": "recruiter"})
        client.put(f"/applications/{acme}/contacts/{ana}", json={"relationship": "hiring_manager"})
        interviews = [
            {"kind": "technical", "starts_at": _at(2), "interviewer_contact_ids": [ana, sam]},
            {"kind": "phone", "starts_at": _at(-3), "status": "completed", "outcome": "advanced"},
            {"kind": "onsite", "starts_at": _at(3), "status": "cancelled"},
        ]
        for body in interviews:
            created = client.post(
                f"/applications/{acme}/interviews",
                json={**body, "timezone": "America/New_York", "notes": LONG_NOTES},
            )
            assert created.status_code == 201, created.text
        client.post(
            f"/applications/{hooli}/interviews", json={"kind": "phone", "starts_at": _at(1)}
        )
        client.post(f"/applications/{hooli}/archive")
    return sqlite_database_url


@pytest.fixture()
async def server(database_url: str) -> AsyncIterator[CareerSearchMcpServer]:
    """A read-only server over the interviews and contacts."""

    engine, session_factory = open_read_only_database(database_url)
    try:
        yield CareerSearchMcpServer(session_factory)
    finally:
        await engine.dispose()


def _structured(result: dict[str, Any], tool: str) -> dict[str, Any]:
    assert result["isError"] is False, result["content"][0]["text"]
    structured: dict[str, Any] = result["structuredContent"]
    assert validate(structured, TOOLS_BY_NAME[tool].output_schema, "out") == []
    return structured


async def test_list_interviews_shows_upcoming_rounds_with_local_times(
    server: CareerSearchMcpServer,
) -> None:
    result = await result_of(server, "list_interviews", {})

    structured = _structured(result, "list_interviews")
    assert structured["total"] == 1
    assert (structured["when"], structured["timezone"], structured["window_end"]) == (
        "upcoming",
        "UTC",
        None,
    )
    [interview] = structured["interviews"]
    assert interview["kind"] == "technical"
    assert interview["timezone"] == "America/New_York"
    assert interview["local_start"][-6:] in {"-05:00", "-04:00"}
    assert [person["name"] for person in interview["interviewers"]] == ["Ana Ruiz", "Sam Lee"]
    assert interview["notes_truncated"] is True
    assert len(interview["notes"]) == LIST_NOTES_PREVIEW_CHARS + 1
    assert interview["stage_suggestion"]["path"] == ["interview"]
    text = result["content"][0]["text"]
    assert text.startswith("1 upcoming interview (from ")
    assert "technical round 1" in text and "with Ana Ruiz, Sam Lee" in text
    assert "stage could move to interview" in text


async def test_list_interviews_filters_past_all_archived_and_interviewers(
    server: CareerSearchMcpServer,
) -> None:
    past = _structured(
        await result_of(server, "list_interviews", {"when": "past"}), "list_interviews"
    )
    everything = _structured(
        await result_of(server, "list_interviews", {"when": "all", "include_archived": True}),
        "list_interviews",
    )
    by_contact = _structured(
        await result_of(server, "list_interviews", {"when": "all", "contact_id": 2}),
        "list_interviews",
    )
    cancelled = _structured(
        await result_of(server, "list_interviews", {"when": "all", "status": ["cancelled"]}),
        "list_interviews",
    )
    kiritimati = ZoneInfo("Pacific/Kiritimati")
    ends_before = rfc3339(day_start(utc_now(), kiritimati, 1))
    today = _structured(
        await result_of(
            server,
            "list_interviews",
            {"days": 1, "timezone": "Pacific/Kiritimati", "include_archived": True},
        ),
        "list_interviews",
    )
    ends_after = rfc3339(day_start(utc_now(), kiritimati, 1))

    assert [item["kind"] for item in past["interviews"]] == ["phone"]
    assert past["interviews"][0]["outcome"] == "advanced"
    assert [item["kind"] for item in everything["interviews"]] == [
        "phone",
        "phone",
        "technical",
        "onsite",
    ]
    assert [item["kind"] for item in by_contact["interviews"]] == ["technical"]
    assert [item["status"] for item in cancelled["interviews"]] == ["cancelled"]
    assert today["timezone"] == "Pacific/Kiritimati"
    assert today["window_end"] in {ends_before, ends_after}
    assert all(item["starts_at"] < today["window_end"] for item in today["interviews"])


async def test_list_interviews_pages_and_rejects_bad_arguments(
    server: CareerSearchMcpServer,
) -> None:
    page = await result_of(server, "list_interviews", {"when": "all", "limit": 1})
    first = _structured(page, "list_interviews")
    bad_zone = await result_of(server, "list_interviews", {"timezone": "Atlantis/<script>"})
    bad_status = await result_of(server, "list_interviews", {"status": ["maybe"]})

    assert first["next_offset"] == 1
    assert page["content"][0]["text"].startswith("3 interviews (any time); showing 1-1:")
    assert "call list_interviews again with offset=1" in page["content"][0]["text"]
    assert bad_zone["isError"] is True
    assert "<script>" not in bad_zone["content"][0]["text"]
    assert "IANA time zone" in bad_zone["content"][0]["text"]
    assert bad_status["isError"] is True


async def test_list_contacts_shows_links_interviews_and_filters(
    server: CareerSearchMcpServer,
) -> None:
    result = await result_of(server, "list_contacts", {})
    recruiters = _structured(
        await result_of(server, "list_contacts", {"relationship": "recruiter"}), "list_contacts"
    )
    tagged = _structured(
        await result_of(server, "list_contacts", {"tag": "Recruiting"}), "list_contacts"
    )
    linked = _structured(
        await result_of(server, "list_contacts", {"application_id": 1}), "list_contacts"
    )

    structured = _structured(result, "list_contacts")
    assert [item["name"] for item in structured["contacts"]] == ["Ana Ruiz", "Sam Lee", "Zoe Park"]
    sam = structured["contacts"][1]
    assert [(link["relationship"], link["stage"]) for link in sam["applications"]] == [
        ("recruiter", "applied")
    ]
    assert sam["interview_ids"] == [1]
    assert sam["notes_truncated"] is True
    assert [item["name"] for item in recruiters["contacts"]] == ["Sam Lee"]
    assert [item["name"] for item in tagged["contacts"]] == ["Sam Lee"]
    assert [item["name"] for item in linked["contacts"]] == ["Ana Ruiz", "Sam Lee"]
    text = result["content"][0]["text"]
    assert "#1 Sam Lee · Recruiter · recruiter for #1 (Senior Python Engineer)" in text
    assert "interviewer on 1 interview" in text
    bad_tag = await result_of(server, "list_contacts", {"tag": "no spaces!"})
    assert bad_tag["isError"] is True
    assert "no spaces" not in bad_tag["content"][0]["text"]
