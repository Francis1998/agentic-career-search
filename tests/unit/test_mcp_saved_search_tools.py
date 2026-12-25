"""MCP ``list_saved_searches`` / ``list_new_matches``: the user's new matches, read-only."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest

from autoapply_agent.mcp.database import open_read_only_database
from autoapply_agent.mcp.server import CareerSearchMcpServer
from tests.integration.test_saved_searches_api import _capture, _save, _seen
from tests.integration.test_schedules_api import _client
from tests.unit.test_mcp_application_tools import result_of
from tests.unit.test_mcp_schedule_tools import _structured


@pytest.fixture()
async def server(sqlite_database_url: str) -> AsyncIterator[CareerSearchMcpServer]:
    """Two saved searches over three jobs, one of them acknowledged for the first search."""

    for client in _client(sqlite_database_url):
        ids = _capture(client, {"title": "One"}, {"title": "Two"}, {"title": "Three"})
        _save(client, "everything")
        _save(client, "rust", filters={"q": "rust", "remote": True})
        _seen(client, 1, ids[2])
    engine, session_factory = open_read_only_database(sqlite_database_url)
    try:
        yield CareerSearchMcpServer(session_factory)
    finally:
        await engine.dispose()


async def test_list_saved_searches_shows_counts_and_filters(server: CareerSearchMcpServer) -> None:
    result = await result_of(server, "list_saved_searches", {})
    page = await result_of(server, "list_saved_searches", {"limit": 1})

    first, second = _structured(result, "list_saved_searches")["saved_searches"]
    assert (first["name"], first["new_count"], first["match_count"]) == ("everything", 2, 3)
    assert (second["filters"], second["new_count"]) == ({"q": "rust", "remote": True}, 0)
    assert "#1 everything · 2 new of 3 · every job" in result["content"][0]["text"]
    assert _structured(page, "list_saved_searches")["next_offset"] == 1


async def test_list_new_matches_pages_without_marking_anything(
    server: CareerSearchMcpServer,
) -> None:
    arguments = {"saved_search_id": 1, "limit": 1}

    first = _structured(await result_of(server, "list_new_matches", arguments), "list_new_matches")
    second = _structured(
        await result_of(server, "list_new_matches", {**arguments, "cursor": first["next_cursor"]}),
        "list_new_matches",
    )
    again = _structured(await result_of(server, "list_new_matches", arguments), "list_new_matches")

    assert [job["title"] for job in first["jobs"] + second["jobs"]] == ["Two", "One"]
    assert first["jobs"][0]["first_seen_at"] is not None
    assert second["next_cursor"] is None
    assert again == first


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({"saved_search_id": 99}, "No saved search with this id"),
        ({"saved_search_id": 1, "cursor": "x"}, "cursor must be a next_cursor value"),
    ],
)
async def test_list_new_matches_reports_bad_arguments(
    server: CareerSearchMcpServer, arguments: dict[str, object], message: str
) -> None:
    result = await result_of(server, "list_new_matches", arguments)

    assert result["isError"] is True
    assert message in result["content"][0]["text"]
