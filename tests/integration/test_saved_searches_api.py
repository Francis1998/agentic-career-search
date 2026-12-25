"""``/saved-searches``: same matches as ``GET /jobs``, and nothing new is ever lost."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select

from autoapply_agent.core.time import utc_now
from autoapply_agent.db.models import Job, Run, SavedSearch, SavedSearchSeen
from autoapply_agent.schemas.saved_searches import SavedSearchFilters
from autoapply_agent.services.saved_searches import (
    MAX_SAVED_SEARCHES,
    acknowledge_jobs,
    find_matches,
    get_saved_search,
)
from tests.integration.test_schedules_api import _client

NOW = utc_now()
ATOM = "{http://www.w3.org/2005/Atom}"


@pytest.fixture()
def client(sqlite_database_url: str) -> Iterator[TestClient]:
    yield from _client(sqlite_database_url)


def _db(client: TestClient, work: Callable[[Any], Any]) -> Any:
    """Run ``work(session)`` in the app's event loop and commit it."""

    async def run() -> Any:
        async with client.app.state.session_factory() as session:  # type: ignore[attr-defined]
            result = await work(session)
            await session.commit()
            return result

    return client.portal.call(run)  # type: ignore[union-attr]


def _capture(client: TestClient, *jobs: dict[str, Any], run_id: str = "run-1") -> list[int]:
    """Store captured jobs the way a discovery run does and return their ids."""

    async def work(session: Any) -> list[int]:
        if await session.get(Run, run_id) is None:
            session.add(Run(id=run_id, status="completed"))
            await session.flush()
        rows = []
        for values in jobs:
            title = values.get("title", "Python Engineer")
            defaults = {
                "title": title,
                "company": "Acme",
                "location": "Remote",
                "url": f"https://jobs.example/{title.replace(' ', '-')}",
                "score": 0.5,
                "plan_steps": [],
                "created_at": NOW - timedelta(hours=1),
            }
            rows.append(Job(run_id=run_id, **{**defaults, **values}))
            session.add(rows[-1])
            await session.flush()
        return [row.id for row in rows]

    ids: list[int] = _db(client, work)
    return ids


def _save(client: TestClient, name: str = "python", **body: Any) -> int:
    response = client.post("/saved-searches", json={"name": name, **body})
    assert response.status_code == 201, response.text
    return int(response.json()["id"])


def _new(client: TestClient, search_id: int, **params: Any) -> dict[str, Any]:
    response = client.get(f"/saved-searches/{search_id}/new", params=params)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _new_ids(client: TestClient, search_id: int) -> list[int]:
    ids: list[int] = _new(client, search_id, limit=500)["job_ids"]
    return ids


def _seen(client: TestClient, search_id: int, *job_ids: int) -> dict[str, Any]:
    response = client.post(f"/saved-searches/{search_id}/seen", json={"job_ids": list(job_ids)})
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


# ---------------------------------------------------------------------------
# The same filters as GET /jobs
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "filters",
    [
        {},
        {"q": "python 100%"},
        {"company": "acme", "remote": True},
        {"location": "berlin", "remote": False},
        {"min_score": 0.7, "run_id": "run-2"},
        {"source_config_id": 7},
        {"hours_old": 24},
        {"created_after": (NOW - timedelta(hours=30)).isoformat(), "hours_old": 72},
        {"salary_currency": "usd", "min_salary": 150_000, "max_salary": 300_000},
        {"has_salary": False},
    ],
)
def test_a_saved_search_matches_what_its_jobs_request_returns(
    client: TestClient, filters: dict[str, Any]
) -> None:
    pay = {"salary_min_annual": 140_000, "salary_max_annual": 180_000, "salary_currency": "USD"}
    _capture(
        client,
        {"title": "Python Engineer", **pay},
        {"title": "Python Engineer", "url": "https://mirror.example/1", "company": "Acme, Inc."},
        {"title": "100% Python Lead", "location": "Berlin", "score": 0.9},
        {"title": "Go Engineer", "created_at": NOW - timedelta(hours=48)},
    )
    _capture(client, {"score": 0.8}, {"title": "Data Engineer", "score": 0.75}, run_id="run-2")

    body = client.post("/saved-searches", json={"name": "same", "filters": filters}).json()
    jobs = client.get(f"{body['jobs_url']}&limit=500")

    assert _new_ids(client, body["id"]) == [job["id"] for job in jobs.json()]
    assert body["match_count"] == body["new_count"] == int(jobs.headers["X-Total-Count"])


def test_saved_filters_accept_exactly_the_filters_of_the_jobs_endpoint(client: TestClient) -> None:
    """A filter or limit added to only one of the two would change what a search means."""

    limits = ("maxLength", "minimum", "maximum", "pattern")

    def bounds(schema: dict[str, Any]) -> dict[str, Any]:
        typed = next(item for item in schema["anyOf"] if item["type"] != "null")
        return {key: typed[key] for key in ("type", *limits) if key in typed}

    parameters = client.get("/openapi.json").json()["paths"]["/jobs"]["get"]["parameters"]
    query = {
        item["name"]: bounds(item["schema"])
        for item in parameters
        if item["name"] not in {"sort", "dedupe", "limit", "offset"}
    }
    body = {
        name: bounds(schema)
        for name, schema in SavedSearchFilters.model_json_schema()["properties"].items()
    }

    assert body.pop("run_id") == {"type": "string", "maxLength": 64}
    assert query.pop("run_id") == {"type": "string"}
    assert body == query


def test_hours_old_is_counted_back_from_each_read(client: TestClient) -> None:
    [job_id] = _capture(client, {"created_at": NOW - timedelta(hours=20)})
    search_id = _save(client, filters={"hours_old": 24})

    async def later(session: Any) -> int:
        search = await get_saved_search(session, search_id)
        [matches] = await find_matches(session, [search], now=NOW + timedelta(hours=5))
        return matches.match_count

    assert _new_ids(client, search_id) == [job_id]
    assert _db(client, later) == 0


# ---------------------------------------------------------------------------
# What counts as new
# ---------------------------------------------------------------------------


def test_reading_marks_nothing_and_seen_marks_only_the_listed_jobs(client: TestClient) -> None:
    ids = _capture(client, {"title": "One"}, {"title": "Two"}, {"title": "Three"})
    first, other = _save(client, "first"), _save(client, "other")

    for path in ("", "/new", "/feed.atom"):
        client.get(f"/saved-searches/{first}{path}")
    client.get("/saved-searches")
    assert _new_ids(client, first) == ids[::-1]

    result = _seen(client, first, ids[1])

    assert (result["acknowledged"], result["already_acknowledged"]) == (1, 0)
    assert _new_ids(client, first) == [ids[2], ids[0]]
    assert _new_ids(client, other) == ids[::-1]


def test_acknowledging_a_page_before_reading_the_next_skips_nothing(client: TestClient) -> None:
    same_instant = NOW - timedelta(hours=2)
    ids = _capture(client, *({"title": f"Role {n}", "created_at": same_instant} for n in range(5)))
    search_id = _save(client)

    shown: list[int] = []
    page = _new(client, search_id, limit=2)
    while True:
        shown += page["job_ids"]
        _seen(client, search_id, *page["job_ids"])
        _capture(client, {"title": f"Arrived after {len(shown)}", "created_at": NOW})
        if page["next_cursor"] is None:
            break
        page = _new(client, search_id, limit=2, cursor=page["next_cursor"])

    assert shown == ids[::-1]
    assert _new(client, search_id)["new_count"] == 3


@pytest.mark.parametrize("age", [timedelta(hours=1), timedelta(hours=5)])
def test_a_job_committed_late_is_still_new(client: TestClient, age: timedelta) -> None:
    """Its timestamp equals, or is older than, everything already acknowledged."""

    shown = _capture(client, {"title": "Shown"})
    search_id = _save(client)
    _seen(client, search_id, *shown)

    [late] = _capture(client, {"title": "Late", "created_at": NOW - age})

    assert _new_ids(client, search_id) == [late]


def test_a_recaptured_or_reposted_job_stays_seen_but_a_new_opening_is_new(
    client: TestClient,
) -> None:
    [seen] = _capture(client, {"title": "Python Engineer"})
    search_id = _save(client)
    _seen(client, search_id, seen)

    _capture(
        client,
        {"title": "Python Engineer (updated)", "url": "https://jobs.example/Python-Engineer"},
        {"title": "Python Engineer", "url": "https://board.example/reposted"},
        # Committed late: it becomes the posting's first capture after the acknowledgement.
        {"url": "https://board.example/older", "created_at": NOW - timedelta(days=1)},
        run_id="run-2",
    )
    assert _new_ids(client, search_id) == []

    oslo = {"location": "Oslo", "url": "https://jobs.example/oslo"}
    [opening] = _capture(client, oslo, run_id="run-2")
    assert _new_ids(client, search_id) == [opening]


def test_a_capture_that_links_two_postings_keeps_their_own_state(client: TestClient) -> None:
    older, newer = _capture(client, {"title": "Older"}, {"title": "Newer"})
    search_id = _save(client)
    _seen(client, search_id, older)

    _capture(client, {"title": "Newer", "url": "https://jobs.example/Older"}, run_id="run-2")

    assert _new_ids(client, search_id) == [newer]
    assert client.get(f"/saved-searches/{search_id}").json()["match_count"] == 2


def test_an_empty_page_can_be_sent_back(client: TestClient) -> None:
    search_id = _save(client)

    assert _seen(client, search_id, *_new_ids(client, search_id))["acknowledged"] == 0
    too_many = client.post(f"/saved-searches/{search_id}/seen", json={"job_ids": [1] * 501})
    assert too_many.status_code == 422


def test_an_update_that_makes_an_old_posting_match_is_new(client: TestClient) -> None:
    """First seen before the last acknowledgement, but it never matched until now."""

    _capture(client, {"title": "No pay yet", "created_at": NOW - timedelta(days=9)})
    paid = {"salary_min_annual": 1, "salary_max_annual": 2, "salary_currency": "USD"}
    [other] = _capture(client, {"title": "Paid", **paid})
    search_id = _save(client, filters={"has_salary": True})
    _seen(client, search_id, other)

    [updated] = _capture(client, {"title": "No pay yet", **paid}, run_id="run-2")

    body = _new(client, search_id)
    assert body["job_ids"] == [updated]
    first_seen = datetime.fromisoformat(body["jobs"][0]["first_seen_at"].replace("Z", "+00:00"))
    assert first_seen == NOW - timedelta(days=9)


def test_editing_filters_keeps_acknowledgements_and_offers_what_was_never_shown(
    client: TestClient,
) -> None:
    python, go = _capture(
        client,
        {"title": "Python Engineer"},
        {"title": "Go Engineer", "created_at": NOW - timedelta(days=30)},
    )
    search_id = _save(client, filters={"q": "python", "remote": True})
    _seen(client, search_id, python)
    before = client.get(f"/saved-searches/{search_id}").json()

    edited = client.patch(f"/saved-searches/{search_id}", json={"filters": {"q": "engineer"}})

    assert edited.json()["filters"] == {"q": "engineer"}
    assert edited.json()["last_seen_at"] == before["last_seen_at"]
    assert _new_ids(client, search_id) == [go]
    client.patch(f"/saved-searches/{search_id}", json={"filters": {"q": "python"}})
    assert _new_ids(client, search_id) == []


def test_mark_existing_seen_starts_empty_and_only_later_matches_are_new(
    client: TestClient,
) -> None:
    # Captured a moment after the request started: still part of what exists now.
    _capture(client, {"title": "Old"}, {"title": "Ahead", "created_at": NOW + timedelta(hours=1)})

    search_id = _save(client, mark_existing_seen=True)
    assert client.get(f"/saved-searches/{search_id}").json()["new_count"] == 0

    [later] = _capture(client, {"title": "Later"})
    assert _new_ids(client, search_id) == [later]


# ---------------------------------------------------------------------------
# Acknowledging: concurrency, missing jobs
# ---------------------------------------------------------------------------


def test_concurrent_acknowledgements_add_up(client: TestClient) -> None:
    ids = _capture(client, *({"title": f"Role {n}"} for n in range(12)))
    search_id = _save(client)
    batches = [ids[0:6], ids[3:9], ids[0:9], ids[2:5]] * 2

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda batch: _seen(client, search_id, *batch), batches))

    assert sum(result["acknowledged"] for result in results) == 9
    assert _new_ids(client, search_id) == ids[:8:-1]


def test_a_delayed_acknowledgement_never_moves_anything_back(client: TestClient) -> None:
    ids = _capture(client, {"title": "One"}, {"title": "Two"})
    search_id = _save(client)
    latest = _seen(client, search_id, *ids)["last_seen_at"]

    delayed = _db(
        client,
        lambda session: acknowledge_jobs(session, search_id, ids[:1], now=NOW - timedelta(days=1)),
    )

    assert (delayed.acknowledged, delayed.already_acknowledged) == (0, 1)
    assert client.get(f"/saved-searches/{search_id}").json()["last_seen_at"] == latest
    assert _new_ids(client, search_id) == []


def test_a_job_that_disappeared_does_not_block_the_rest(client: TestClient) -> None:
    ids = _capture(client, {"title": "Kept"}, {"title": "Gone"})
    search_id = _save(client)
    _db(client, lambda session: session.execute(delete(Job).where(Job.id == ids[1])))

    result = _seen(client, search_id, ids[1], ids[0], ids[0])

    assert (result["acknowledged"], result["unknown_job_ids"]) == (1, [ids[1]])
    assert _new_ids(client, search_id) == []


def test_a_job_that_inherits_a_deleted_jobs_id_is_new(client: TestClient) -> None:
    """SQLite hands out the highest id again once its row is gone."""

    [old] = _capture(client, {"title": "Old"})
    search_id = _save(client)
    _seen(client, search_id, old)
    _db(client, lambda session: session.execute(delete(Job)))

    [reused] = _capture(client, {"title": "Fresh", "created_at": utc_now() + timedelta(hours=1)})

    assert reused == old
    assert _new_ids(client, search_id) == [reused]
    assert _seen(client, search_id, reused)["acknowledged"] == 1
    assert _new_ids(client, search_id) == []


# ---------------------------------------------------------------------------
# CRUD, overview, feed
# ---------------------------------------------------------------------------


def test_names_are_unique_on_create_and_rename(client: TestClient) -> None:
    created = client.post("/saved-searches", json={"name": "  remote python "})
    other = _save(client, "other")

    assert created.json()["name"] == "remote python"
    assert created.headers["location"].endswith(f"/saved-searches/{created.json()['id']}")
    for response in (
        client.post("/saved-searches", json={"name": "remote python"}),
        client.patch(f"/saved-searches/{other}", json={"name": "remote python"}),
    ):
        assert response.status_code == 409
        assert response.json()["detail"] == "saved search with this name already exists"
    assert client.get(f"/saved-searches/{other}").json()["name"] == "other"


@pytest.mark.parametrize(
    ("body", "error_type", "loc"),
    [
        ({"name": "   "}, "text_blank", ["body", "name"]),
        ({"name": "x" * 121}, "string_too_long", ["body", "name"]),
        ({"filters": {"sort": "score"}}, "extra_forbidden", ["body", "filters", "sort"]),
        ({"filters": {"min_score": 1.5}}, "less_than_equal", ["body", "filters", "min_score"]),
        ({"filters": {"min_salary": 1}}, "job_filter", ["body", "filters"]),
        ({"filters": {"salary_currency": "ZZZ"}}, "job_filter", ["body", "filters"]),
        (
            {"filters": {"created_after": "0001-01-01T00:00:00+14:00"}},
            "job_filter",
            ["body", "filters"],
        ),
    ],
)
def test_invalid_searches_are_refused_on_create_and_update(
    client: TestClient, body: dict[str, Any], error_type: str, loc: list[str]
) -> None:
    search_id = _save(client)

    for response in (
        client.post("/saved-searches", json={"name": "new", **body}),
        client.patch(f"/saved-searches/{search_id}", json=body),
    ):
        assert response.status_code == 422, response.text
        [error] = response.json()["detail"]
        assert (error["type"], error["loc"]) == (error_type, loc)
    assert client.get("/saved-searches").headers["X-Total-Count"] == "1"


def test_the_number_of_saved_searches_is_limited(client: TestClient) -> None:
    for number in range(MAX_SAVED_SEARCHES):
        _save(client, f"search {number}")

    refused = client.post("/saved-searches", json={"name": "one too many"})

    assert refused.status_code == 409
    assert "at most 100 saved searches" in refused.json()["detail"]
    assert client.delete("/saved-searches/1").status_code == 204
    _save(client, "one too many")


def test_overview_pages_are_stable_and_show_the_new_counts(client: TestClient) -> None:
    ids = _capture(client, {"title": "Python Engineer"}, {"title": "Go Engineer"})
    for name, term in (("c", "python"), ("a", "engineer"), ("b", "rust")):
        _save(client, name, filters={"q": term})
    first = client.get("/saved-searches", params={"limit": 2})

    client.patch("/saved-searches/1", json={"name": "z"})
    _seen(client, 2, ids[0])
    second = client.get("/saved-searches", params={"limit": 2, "offset": 2})
    counts = [
        (item["match_count"], item["new_count"]) for item in client.get("/saved-searches").json()
    ]

    assert [item["name"] for item in first.json() + second.json()] == ["c", "a", "b"]
    assert first.headers["X-Total-Count"] == "3"
    assert counts == [(1, 1), (2, 1), (0, 0)]


def test_deleting_a_search_removes_its_acknowledgements_and_never_reuses_its_id(
    client: TestClient,
) -> None:
    ids = _capture(client, {"title": "One"})
    search_id = _save(client)
    _seen(client, search_id, *ids)

    assert client.delete(f"/saved-searches/{search_id}").status_code == 204

    for table, expected in ((SavedSearch, 0), (SavedSearchSeen, 0), (Job, 1)):
        count = select(func.count()).select_from(table)
        assert _db(client, lambda session, count=count: session.scalar(count)) == expected
    assert _save(client) > search_id
    for method, path, body in (
        ("GET", "", None),
        ("PATCH", "", {"name": "x"}),
        ("PATCH", "", {}),
        ("DELETE", "", None),
        ("GET", "/new", None),
        ("GET", "/feed.atom", None),
        ("POST", "/seen", {"job_ids": ids}),
    ):
        response = client.request(method, f"/saved-searches/{search_id}{path}", json=body)
        assert response.status_code == 404, (method, path)


@pytest.mark.parametrize("cursor", ["", "1", "1.x", "-1.2", f"{'9' * 40}.1"])
def test_a_foreign_cursor_is_refused(client: TestClient, cursor: str) -> None:
    response = client.get(f"/saved-searches/{_save(client)}/new", params={"cursor": cursor})

    assert response.status_code == 422
    assert response.json()["detail"][0]["type"] == "cursor_invalid"


def test_feed_has_the_entries_of_the_jobs_feed_and_keeps_acknowledged_ones(
    client: TestClient,
) -> None:
    ids = _capture(
        client, {"title": "Python <Engineer>"}, {"title": "Python Lead"}, {"title": "Go"}
    )
    search_id = _save(client, "my & search", filters={"q": "python"})
    _seen(client, search_id, ids[0])

    def feed(url: str) -> tuple[str, str, list[str]]:
        response = client.get(url)
        assert response.headers["content-type"] == "application/atom+xml; charset=utf-8"
        root = ET.fromstring(response.content)
        entries = [str(entry.findtext(f"{ATOM}id")) for entry in root.iter(f"{ATOM}entry")]
        return str(root.findtext(f"{ATOM}id")), str(root.findtext(f"{ATOM}title")), entries

    feed_id, title, entries = feed(f"/saved-searches/{search_id}/feed.atom")
    client.patch(f"/saved-searches/{search_id}", json={"name": "renamed"})

    assert title.endswith(": my & search")
    assert len(entries) == 2
    assert entries == feed("/jobs/feed.atom?q=python")[2]
    assert feed(f"/saved-searches/{search_id}/feed.atom?limit=1")[0] == feed_id
