"""``/saved-searches``: same filters as ``GET /jobs``, and a new job is never hidden."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from autoapply_agent.core.time import utc_now
from autoapply_agent.db.models import Job, Run, SavedSearch, SavedSearchSeen
from autoapply_agent.schemas.saved_searches import SavedSearchFilters
from autoapply_agent.services import saved_searches
from autoapply_agent.services.job_export import rfc3339, rfc3339_exact
from autoapply_agent.services.saved_searches import (
    MAX_SAVED_SEARCHES,
    acknowledge,
    find_matches,
    get_saved_search,
    list_new_matches,
    load_matches,
    seen_key,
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


def _keys(client: TestClient, search_id: int) -> dict[int, str]:
    """``{job id: seen_key}`` of every new match, newest first."""

    body = _new(client, search_id, limit=500)
    keys = {job["id"]: job["seen_key"] for job in body["jobs"]}
    assert list(keys.values()) == body["seen_keys"]
    return keys


def _new_ids(client: TestClient, search_id: int) -> list[int]:
    return list(_keys(client, search_id))


def _send(client: TestClient, search_id: int, *seen_keys: str) -> dict[str, Any]:
    response = client.post(f"/saved-searches/{search_id}/seen", json={"seen_keys": seen_keys})
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _seen(client: TestClient, search_id: int, *job_ids: int) -> dict[str, Any]:
    """Acknowledge listed jobs the way a client does: with the keys ``/new`` returned."""

    keys = _keys(client, search_id)
    return _send(client, search_id, *(keys[job_id] for job_id in job_ids))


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
        {"title": "Python Engineer", "url": "https://mirror.example/1", "company": "ACME"},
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
        matches = await find_matches(session, search, now=NOW + timedelta(hours=5))
        return len(matches.matching)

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


def test_acknowledging_each_list_reaches_every_job(client: TestClient) -> None:
    same_instant = NOW - timedelta(hours=2)
    ids = _capture(client, *({"title": f"Role {n}", "created_at": same_instant} for n in range(5)))
    search_id = _save(client)

    shown: list[int] = []
    while (page := _new(client, search_id, limit=2))["jobs"]:
        assert page["new_count"] == 5 - len(shown)
        shown += [job["id"] for job in page["jobs"]]
        _send(client, search_id, *page["seen_keys"])

    assert shown == ids[::-1]


def test_a_list_read_while_hours_old_expires_copies_skips_nothing(client: TestClient) -> None:
    """The copy that stands for a job changes once the older one leaves the time window."""

    titles = [{"title": "One"}, {"title": "Two"}, {"title": "Three"}]
    start = NOW - timedelta(hours=30)
    _capture(client, *({**title, "created_at": start} for title in titles))
    _capture(client, *({**title, "created_at": NOW} for title in titles), run_id="run-2")
    search_id = _save(client, filters={"hours_old": 24})

    async def read(session: Any, now: datetime) -> list[str]:
        search = await get_saved_search(session, search_id)
        page = await list_new_matches(session, search, limit=1, now=now)
        await acknowledge(session, search_id, [match.seen_key for _, match in page.items], now=now)
        return [job.title for job, _ in page.items]

    shown = _db(client, lambda session: read(session, start + timedelta(hours=1)))
    for _ in range(3):
        shown += _db(client, lambda session: read(session, NOW))

    assert sorted(shown) == ["One", "Three", "Two"]


@pytest.mark.parametrize("age", [timedelta(hours=1), timedelta(hours=5)])
def test_a_job_committed_late_is_still_new(client: TestClient, age: timedelta) -> None:
    """Its timestamp equals, or is older than, everything already acknowledged."""

    shown = _capture(client, {"title": "Shown"})
    search_id = _save(client)
    _seen(client, search_id, *shown)

    [late] = _capture(client, {"title": "Late", "created_at": NOW - age})

    assert _new_ids(client, search_id) == [late]


def test_seen_keys_do_not_change_between_releases() -> None:
    """They are stored: a different digest or normalization shows every seen job again."""

    job = {"title": "C++ Engineer (m/f/d)", "company": "Acme, Inc.", "url": "https://x.example/1"}

    assert seen_key(**job, location="Berlin") == "fbf3855ad3b81834e5a1596bc9ce82e9"
    assert seen_key(**job, location=None) == "5087dd8d4d9cdafdf0bad666410835d4"


def test_a_recaptured_or_reposted_job_stays_seen(client: TestClient) -> None:
    [seen] = _capture(client, {"title": "Python Engineer"})
    search_id = _save(client)
    _seen(client, search_id, seen)

    _capture(
        client,
        {"title": "Python Engineer", "score": 0.9},
        {"title": "PYTHON  engineer", "company": " acme", "url": "https://board.example/1"},
        # Committed late: it becomes the first capture after the acknowledgement.
        {"url": "https://board.example/older", "created_at": NOW - timedelta(days=1)},
        run_id="run-2",
    )

    assert _new_ids(client, search_id) == []


@pytest.mark.parametrize(
    "changed", [{"title": "Staff Python Engineer"}, {"company": "Globex"}, {"location": "Oslo"}]
)
def test_another_title_company_or_location_is_new_even_at_the_same_url(
    client: TestClient, changed: dict[str, str]
) -> None:
    url = "https://jobs.example/1"
    [seen] = _capture(client, {"url": url})
    search_id = _save(client)
    _seen(client, search_id, seen)

    [changed_id] = _capture(client, {"url": url, **changed}, run_id="run-2")

    assert _new_ids(client, search_id) == [changed_id]
    assert _new(client, search_id)["match_count"] == 2


@pytest.mark.parametrize("missing", [{"title": " "}, {"company": None}, {"location": " "}])
def test_jobs_with_a_missing_field_are_told_apart_by_url(
    client: TestClient, missing: dict[str, str | None]
) -> None:
    """Two openings called "Engineer" at an unknown company are not known to be the same."""

    [seen] = _capture(client, {**missing, "url": "https://jobs.example/1"})
    search_id = _save(client)
    _seen(client, search_id, seen)

    _capture(client, {**missing, "url": " https://jobs.example/1"}, run_id="run-2")
    assert _new_ids(client, search_id) == []

    [other] = _capture(client, {**missing, "url": "https://jobs.example/2"}, run_id="run-2")
    assert _new_ids(client, search_id) == [other]


@pytest.mark.parametrize("company", ["jobs.ashbyhq.com", "unknown"])
def test_two_employers_on_a_shared_board_are_two_jobs(client: TestClient, company: str) -> None:
    """Most adapters store the host of the board as the company."""

    [seen] = _capture(client, {"company": company, "url": "https://jobs.ashbyhq.com/one/1"})
    search_id = _save(client)
    _seen(client, search_id, seen)

    [other] = _capture(
        client, {"company": company, "url": "https://jobs.ashbyhq.com/two/2"}, run_id="run-2"
    )

    assert _new_ids(client, search_id) == [other]


@pytest.mark.parametrize(
    ("field", "seen_text", "new_text"),
    [
        ("company", "Co-op Bank", "OP Bank"),
        ("title", "C++开发工程师", "C#开发工程师"),
        ("location", "Remote 🇺🇸", "Remote 🇨🇦"),
    ],
)
def test_texts_that_differ_in_a_symbol_are_two_jobs(
    client: TestClient, field: str, seen_text: str, new_text: str
) -> None:
    [seen] = _capture(client, {"url": "https://jobs.example/1", field: seen_text})
    search_id = _save(client)
    _seen(client, search_id, seen)

    [other] = _capture(client, {"url": "https://jobs.example/2", field: new_text}, run_id="run-2")

    assert _new_ids(client, search_id) == [other]


@pytest.mark.parametrize("age", [timedelta(0), timedelta(days=3)])
def test_a_capture_that_mixes_two_jobs_does_not_hide_the_new_one(
    client: TestClient, age: timedelta
) -> None:
    """It has the URL of the acknowledged job and the text of the other one."""

    older, newer = _capture(client, {"title": "Older"}, {"title": "Newer"})
    search_id = _save(client)
    _seen(client, search_id, older)

    [mixed] = _capture(
        client,
        {"title": "Newer", "url": "https://jobs.example/Older", "created_at": NOW - age},
        run_id="run-2",
    )

    body = _new(client, search_id)
    assert (body["match_count"], [job["title"] for job in body["jobs"]]) == (2, ["Newer"])
    assert body["jobs"][0]["id"] == (mixed if age else newer)


def test_an_empty_page_can_be_sent_back(client: TestClient) -> None:
    search_id = _save(client)

    assert _seen(client, search_id, *_new_ids(client, search_id))["acknowledged"] == 0
    for refused in (["0" * 32] * 501, ["0" * 31], ["G" * 32], [1]):
        response = client.post(f"/saved-searches/{search_id}/seen", json={"seen_keys": refused})
        assert response.status_code == 422, refused


def test_an_update_that_makes_an_old_posting_match_is_new(client: TestClient) -> None:
    """First seen before the last acknowledgement, but it never matched until now."""

    _capture(client, {"title": "No pay yet", "created_at": NOW - timedelta(days=9)})
    paid = {"salary_min_annual": 1, "salary_max_annual": 2, "salary_currency": "USD"}
    [other] = _capture(client, {"title": "Paid", **paid})
    search_id = _save(client, filters={"has_salary": True})
    _seen(client, search_id, other)

    [updated] = _capture(client, {"title": "No pay yet", **paid}, run_id="run-2")

    body = _new(client, search_id)
    assert [job["id"] for job in body["jobs"]] == [updated]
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


@pytest.mark.parametrize("field", ["q", "company", "location", "run_id"])
def test_a_blank_filter_is_refused_instead_of_matching_everything(
    client: TestClient, field: str
) -> None:
    """``mark_existing_seen`` would otherwise acknowledge every stored job."""

    _capture(client, {"title": "One"})

    refused = client.post(
        "/saved-searches",
        json={"name": "last run", "filters": {field: " "}, "mark_existing_seen": True},
    )

    assert refused.status_code == 422
    assert [error["loc"] for error in refused.json()["detail"]] == [["body", "filters", field]]
    assert client.get("/saved-searches").json() == []


# ---------------------------------------------------------------------------
# Acknowledging: concurrency, jobs that do not match, missing jobs
# ---------------------------------------------------------------------------


def test_concurrent_acknowledgements_add_up(client: TestClient) -> None:
    ids = _capture(client, *({"title": f"Role {n}"} for n in range(12)))
    search_id = _save(client)
    keys = _keys(client, search_id)
    batches = [ids[0:6], ids[3:9], ids[0:9], ids[2:5]] * 2

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(
            pool.map(lambda batch: _send(client, search_id, *map(keys.get, batch)), batches)
        )

    assert sum(result["acknowledged"] for result in results) == 9
    assert _new_ids(client, search_id) == ids[:8:-1]


def test_the_same_key_sent_twice_at_once_is_stored_once(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both requests found the key missing before either of them stored it."""

    [job_id] = _capture(client, {"title": "One"})
    search_id = _save(client)
    [key] = _keys(client, search_id).values()
    find = saved_searches.find_matches

    async def other_request_first(session: Any, search: Any, *, now: datetime) -> Any:
        session.add(SavedSearchSeen(saved_search_id=search.id, seen_key=key, seen_at=now))
        await session.flush()
        session.expunge_all()
        return await find(session, search, now=now)

    with monkeypatch.context() as patch:
        patch.setattr(saved_searches, "find_matches", other_request_first)
        result = _send(client, search_id, key)

    assert (result["acknowledged"], result["already_acknowledged"]) == (0, 1)
    assert job_id not in _new_ids(client, search_id)


def test_a_delayed_acknowledgement_never_moves_anything_back(client: TestClient) -> None:
    ids = _capture(client, {"title": "One"}, {"title": "Two"})
    search_id = _save(client)
    keys = list(_keys(client, search_id).values())
    latest = _seen(client, search_id, *ids)["last_seen_at"]

    delayed = _db(
        client,
        lambda session: acknowledge(session, search_id, keys[:1], now=NOW - timedelta(days=1)),
    )

    assert (delayed.acknowledged, delayed.already_acknowledged) == (0, 1)
    assert client.get(f"/saved-searches/{search_id}").json()["last_seen_at"] == latest
    assert _new_ids(client, search_id) == []


def test_only_keys_of_matching_jobs_are_recorded(client: TestClient) -> None:
    """A key from another list must not hide a job this search never showed."""

    python, go = _capture(client, {"title": "Python"}, {"title": "Go"})
    keys = _keys(client, _save(client, "everything"))
    search_id = _save(client, filters={"q": "python"})

    result = _send(client, search_id, keys[go], keys[python], keys[python])

    assert (result["acknowledged"], result["not_matching"]) == (1, [keys[go]])
    client.patch(f"/saved-searches/{search_id}", json={"filters": {}})
    assert _new_ids(client, search_id) == [go]


def test_deleting_one_copy_of_a_seen_job_does_not_make_the_other_new(client: TestClient) -> None:
    [first] = _capture(client, {"title": "One"})
    [copy] = _capture(client, {"title": "One", "url": "https://mirror.example/1"}, run_id="run-2")
    search_id = _save(client)
    _seen(client, search_id, first)

    _db(client, lambda session: session.execute(delete(Job).where(Job.id == first)))

    body = _new(client, search_id)
    assert (body["match_count"], body["new_count"]) == (1, 0)
    assert client.get(f"/jobs/{copy}").status_code == 200


@pytest.mark.parametrize("age", [timedelta(days=2), timedelta(hours=-1)])
def test_a_job_that_inherits_a_deleted_jobs_id_is_new(client: TestClient, age: timedelta) -> None:
    """SQLite hands out the highest id again once its row is gone."""

    [old] = _capture(client, {"title": "Old"})
    search_id = _save(client)
    keys = _keys(client, search_id)
    _seen(client, search_id, old)
    _db(client, lambda session: session.execute(delete(Job)))

    [reused] = _capture(client, {"title": "Fresh", "created_at": NOW - age})
    assert reused == old
    assert _new_ids(client, search_id) == [reused]

    # A delayed request for the deleted job does not acknowledge its replacement.
    other = _save(client, "other")
    assert _send(client, other, keys[old])["not_matching"] == [keys[old]]
    assert _new_ids(client, other) == [reused]


@pytest.mark.parametrize("replacement", [{"title": "Fresh"}, {"run_id": "run-1"}])
def test_a_job_replaced_during_the_read_is_not_returned(
    client: TestClient, replacement: dict[str, str]
) -> None:
    """With the old key, sending it back would hide a job that was not shown."""

    [first] = _capture(client, {"title": "Old"}, run_id="run-2")
    _capture(client, {"title": "Old", "url": "https://mirror.example/1"}, run_id="run-1")
    search_id = _save(client, filters={"run_id": "run-2"})
    old = {"title": "Old", "company": "Acme", "location": "Remote", "run_id": "run-2"}

    async def read(session: Any) -> list[str]:
        search = await get_saved_search(session, search_id)
        matches = await find_matches(session, search, now=NOW)
        assert [match.job_id for match in matches.new] == [first]
        await session.execute(delete(Job).where(Job.id == first))
        job = {**old, **replacement, "id": first, "url": "https://x/2"}
        session.add(Job(score=0.5, plan_steps=[], **job))
        await session.flush()
        return [job.title for job, _ in await load_matches(session, search, matches.new, now=NOW)]

    assert _db(client, read) == []


def test_a_job_edited_during_the_read_is_marked_under_what_it_says_now(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The old text does not match the search, so its key must not be acknowledged."""

    [job_id] = _capture(client, {"title": "Go"})
    execute = AsyncSession.execute

    async def edit_after_the_first_read(
        self: Any, statement: Any, *args: Any, **kwargs: Any
    ) -> Any:
        result = await execute(self, statement, *args, **kwargs)
        if getattr(statement, "is_select", False) and "jobs" in str(statement):
            rename = update(Job).where(Job.id == job_id).values(title="Python")
            await execute(self, rename.execution_options(synchronize_session=False))
        return result

    with monkeypatch.context() as patch:
        patch.setattr(AsyncSession, "execute", edit_after_the_first_read)
        search_id = _save(client, filters={"q": "python"}, mark_existing_seen=True)
    assert _new_ids(client, search_id) == []

    client.patch(f"/saved-searches/{search_id}", json={"filters": {}})
    [other] = _capture(client, {"title": "Go"}, run_id="run-2")
    assert _new_ids(client, search_id) == [other]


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
    """Also when several requests compete for the last place."""

    for number in range(MAX_SAVED_SEARCHES - 1):
        _save(client, f"search {number}")

    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(
            pool.map(lambda n: client.post("/saved-searches", json={"name": f"last {n}"}), range(4))
        )

    assert sorted(response.status_code for response in responses) == [201, 409, 409, 409]
    refused = max(responses, key=lambda response: response.status_code)
    assert "at most 100 saved searches" in refused.json()["detail"]
    assert client.get("/saved-searches").headers["X-Total-Count"] == "100"
    assert client.delete("/saved-searches/1").status_code == 204
    _save(client, "one more")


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
        ("POST", "/seen", {"seen_keys": []}),
    ):
        response = client.request(method, f"/saved-searches/{search_id}{path}", json=body)
        assert response.status_code == 404, (method, path)


def _feed(client: TestClient, search_id: int, limit: int = 50) -> ET.Element:
    response = client.get(f"/saved-searches/{search_id}/feed.atom", params={"limit": limit})
    assert response.headers["content-type"] == "application/atom+xml; charset=utf-8"
    return ET.fromstring(response.content)


def _entries(feed: ET.Element) -> dict[str | None, str | None]:
    """``{entry title: entry id}``, in feed order."""

    entries = feed.iter(f"{ATOM}entry")
    return {entry.findtext(f"{ATOM}title"): entry.findtext(f"{ATOM}id") for entry in entries}


def test_feed_keeps_acknowledged_jobs_and_its_id_when_renamed(client: TestClient) -> None:
    ids = _capture(
        client, {"title": "Python <Engineer>"}, {"title": "Python Lead"}, {"title": "Go"}
    )
    search_id = _save(client, "my & search", filters={"q": "python"})
    _seen(client, search_id, ids[0])

    feed = _feed(client, search_id)
    client.patch(f"/saved-searches/{search_id}", json={"name": "renamed"})
    renamed = _feed(client, search_id, limit=1)

    assert str(feed.findtext(f"{ATOM}title")).endswith(": my & search")
    assert list(_entries(feed)) == ["Python Lead at Acme", "Python <Engineer> at Acme"]
    assert renamed.findtext(f"{ATOM}id") == feed.findtext(f"{ATOM}id")
    assert list(_entries(renamed)) == ["Python Lead at Acme"]


def test_feed_entry_ids_survive_backdated_and_deleted_captures(client: TestClient) -> None:
    [first] = _capture(client, {"title": "One"})
    search_id = _save(client)
    before = _entries(_feed(client, search_id))

    mirror = {"title": "One", "url": "https://mirror.example/1"}
    _capture(client, {**mirror, "created_at": NOW - timedelta(days=3)}, run_id="run-2")
    assert _entries(_feed(client, search_id)) == before

    _db(client, lambda session: session.execute(delete(Job).where(Job.id == first)))
    assert _entries(_feed(client, search_id)) == before


def test_feed_is_marked_updated_when_a_backdated_job_arrives(client: TestClient) -> None:
    """No entry is newer than before, so the entry dates alone would not show the change."""

    _capture(client, {"title": "One"})
    search_id = _save(client)

    def updated() -> datetime:
        return datetime.fromisoformat(str(_feed(client, search_id).findtext(f"{ATOM}updated")))

    before = updated()
    _capture(client, {"title": "Two", "created_at": NOW - timedelta(days=3)})
    assert updated() > before


def test_feed_entry_is_marked_updated_when_it_shows_another_capture(client: TestClient) -> None:
    pay = {"salary_min_annual": 1, "salary_max_annual": 2, "salary_currency": "USD"}
    _capture(client, {"title": "One", "created_at": NOW - timedelta(days=2)})
    _capture(client, {"title": "One", "created_at": NOW, **pay}, run_id="run-2")
    search_id = _save(client)

    def entry() -> list[str | None]:
        [found] = _feed(client, search_id).iter(f"{ATOM}entry")
        return [found.findtext(f"{ATOM}{name}") for name in ("id", "published", "updated")]

    entry_id, published, updated = entry()
    client.patch(f"/saved-searches/{search_id}", json={"filters": {"has_salary": True}})

    assert published == rfc3339(NOW - timedelta(days=2))
    assert updated == rfc3339_exact(NOW - timedelta(days=2))
    assert entry() == [entry_id, published, rfc3339_exact(NOW)]
