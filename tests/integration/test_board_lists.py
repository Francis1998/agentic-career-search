"""The worker records a board's list only when the vendor stated all of it."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from autoapply_agent.adapters import board_api
from autoapply_agent.adapters.board_api import BoardApiAdapter, ListedJobs
from autoapply_agent.adapters.greenhouse import GreenhouseAdapter
from autoapply_agent.adapters.lever import LeverAdapter
from autoapply_agent.adapters.recruitee import RecruiteeAdapter
from autoapply_agent.db.models import Job, SourceRead
from autoapply_agent.services import posting_lifecycle
from autoapply_agent.services import worker as worker_module
from tests.integration.test_saved_searches_api import _db
from tests.integration.test_schedules_api import _client

T0 = datetime(2026, 10, 1, 9, 0, tzinfo=UTC)
REAL_CLIENT = httpx.AsyncClient
SITE = "https://jobs.lever.co/acme"
LEVER_API = "https://api.lever.co/v0/postings/acme"
GREENHOUSE = "https://boards.greenhouse.io/acme"
GREENHOUSE_API = "https://boards-api.greenhouse.io/v1/boards/acme/jobs"


@pytest.fixture()
def client(sqlite_database_url: str) -> Iterator[TestClient]:
    yield from _client(sqlite_database_url, MAX_JOBS_PER_SOURCE=2)


class Web:
    """Answers requests from ``answers``, by address without the query."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.answers: dict[str, httpx.Response] = {}
        monkeypatch.setattr(
            httpx,
            "AsyncClient",
            partial(httpx.AsyncClient, transport=httpx.MockTransport(self._answer)),
        )

    def _answer(self, request: httpx.Request) -> httpx.Response:
        known = self.answers.get(str(request.url).partition("?")[0])
        if known is None:
            return httpx.Response(404)
        return httpx.Response(known.status_code, headers=known.headers, content=known.content)

    def lever(self, *listed: str, page: tuple[str, ...] | None = None, site: str = "acme") -> None:
        """Serve a Lever site; its page can show other postings than its list."""

        rows = "".join(
            f'<div class="posting"><a class="posting-title" '
            f'href="https://jobs.lever.co/{site}/{name}"><h5>{name.title()}</h5></a></div>'
            for name in (listed if page is None else page)
        )
        self.answers[f"https://jobs.lever.co/{site}"] = httpx.Response(200, text=rows)
        self.answers[f"https://api.lever.co/v0/postings/{site}"] = httpx.Response(
            200, json=[_lever_job(name, site) for name in listed]
        )


def _lever_job(name: str, site: str = "acme") -> dict[str, Any]:
    url = f"https://jobs.lever.co/{site}/{name}"
    return {"id": name, "text": name.title(), "hostedUrl": url, "description": "<p>Hi</p>"}


@pytest.fixture()
def web(monkeypatch: pytest.MonkeyPatch) -> Web:
    return Web(monkeypatch)


def _greenhouse_list(*numbers: int, **values: Any) -> httpx.Response:
    jobs = [
        {"id": number, "title": f"Job {number}", "absolute_url": f"{GREENHOUSE}/jobs/{number}"}
        for number in numbers
    ]
    return httpx.Response(200, json={"jobs": jobs, "meta": {"total": len(jobs)}, **values})


async def _board(adapter: BoardApiAdapter, base_url: str) -> str | None:
    jobs = await adapter.fetch_jobs(base_url, 5.0, 1)
    return jobs.board_list.board if isinstance(jobs, ListedJobs) else None


@pytest.mark.parametrize(
    ("base_url", "board"),
    [
        (SITE, LEVER_API),
        (f"{SITE}/", LEVER_API),
        (f"{SITE}?team=Design", None),
        (f"{SITE}?mode=html&limit=1", None),
        (f"{SITE}/one", None),
        ("https://careers.acme.com/acme", None),
    ],
)
async def test_only_a_whole_lever_site_has_a_board_list(
    web: Web, base_url: str, board: str | None
) -> None:
    web.lever("one", "two", "three")
    for address in (f"{SITE}/", f"{SITE}/one", "https://careers.acme.com/acme"):
        web.answers[address] = web.answers[SITE]

    assert await _board(LeverAdapter("test"), base_url) == board


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(503),
        httpx.Response(302, headers={"Location": "https://api.lever.co/v0/postings/another"}),
        httpx.Response(200, json=[_lever_job("one"), {"id": "two", "text": None}]),
        httpx.Response(200, json=[_lever_job("one"), "two"]),
        httpx.Response(200, json=[_lever_job("one"), _lever_job("one")]),
        httpx.Response(200, json=[_lever_job("one"), _lever_job("two", "another")]),
        httpx.Response(200, json=[_lever_job("one"), {**_lever_job("two"), "id": " "}]),
        httpx.Response(206, json=[_lever_job("one")], headers={"Content-Range": "items 0-0/2"}),
        httpx.Response(200, json=[_lever_job("one")], headers={"Content-Range": "items 0-0/2"}),
        httpx.Response(206, json=[_lever_job("one")]),
        httpx.Response(
            200,
            json=[_lever_job("one")],
            headers={"Link": f'<{LEVER_API}?skip=1>; rel="next"'},
        ),
        httpx.Response(200, text="<a href='https://jobs.lever.co/acme/one'>Log in</a>"),
    ],
)
async def test_a_list_with_a_gap_or_from_elsewhere_is_no_board_list(
    web: Web, answer: httpx.Response
) -> None:
    web.lever("one")
    web.lever("other", site="another")
    web.answers[LEVER_API] = answer

    assert await _board(LeverAdapter("test"), SITE) is None


@pytest.mark.parametrize(
    ("base_url", "answer", "complete"),
    [
        (GREENHOUSE, _greenhouse_list(1, 2), True),
        ("https://boards.greenhouse.io/embed/job_board?for=acme", _greenhouse_list(1, 2), True),
        ("https://boards.greenhouse.io/embed/job_board?for=acme&t=1", _greenhouse_list(1), False),
        (f"{GREENHOUSE}?departments=7", _greenhouse_list(1, 2), False),
        (f"{GREENHOUSE}/jobs/1", _greenhouse_list(1, 2), False),
        (GREENHOUSE, _greenhouse_list(1, 2, meta={"total": 3}), False),
        (GREENHOUSE, _greenhouse_list(1, 2, meta=None), False),
    ],
)
async def test_a_greenhouse_list_must_state_its_total(
    web: Web, base_url: str, answer: httpx.Response, complete: bool
) -> None:
    page = httpx.Response(200, text='<a href="/acme/jobs/1">Job 1</a>')
    web.answers = {base_url.partition("?")[0]: page, GREENHOUSE_API: answer}

    expected = GREENHOUSE_API if complete else None
    assert await _board(GreenhouseAdapter("test"), base_url) == expected


@pytest.mark.parametrize(
    "document",
    [
        {"jobs": [{"id": 1}], "meta": {"total": True}},
        {"jobs": [{"id": 1}], "meta": {"total": 1.0}},
        {"jobs": [{"id": True}], "meta": {"total": 1}},
        {"jobs": [{"id": " "}], "meta": {"total": 1}},
        {"jobs": [{"id": "1"}], "meta": {"total": 1}},
        {
            "jobs": [{"id": 1, "absolute_url": "https://boards.greenhouse.io/another/jobs/1"}],
            "meta": {"total": 1},
        },
    ],
)
async def test_a_greenhouse_list_with_odd_values_is_no_board_list(
    web: Web, document: dict[str, Any]
) -> None:
    common = {"title": "Job 1", "absolute_url": f"{GREENHOUSE}/jobs/1"}
    document["jobs"] = [{**common, **job} for job in document["jobs"]]
    page = httpx.Response(200, text='<a href="/acme/jobs/1">Job 1</a>')
    web.answers = {GREENHOUSE: page, GREENHOUSE_API: httpx.Response(200, json=document)}

    assert await _board(GreenhouseAdapter("test"), GREENHOUSE) is None


async def test_a_page_with_a_job_of_another_board_has_no_board_list(web: Web) -> None:
    web.lever("one")
    rows = "".join(
        f'<div class="posting"><a class="posting-title" href="{url}"><h5>One</h5></a></div>'
        for url in (f"{SITE}/one", "https://jobs.lever.co/another/one")
    )
    web.answers[SITE] = httpx.Response(200, text=rows)

    jobs = await LeverAdapter("test").fetch_jobs(SITE, 5.0, 5)
    assert len(jobs) == 2
    assert not isinstance(jobs, ListedJobs)


async def test_a_list_that_lacks_a_job_of_the_page_is_no_board_list(web: Web) -> None:
    web.lever("one", page=("one", "two"))

    jobs = await LeverAdapter("test").fetch_jobs(SITE, 5.0, 5)
    assert len(jobs) == 2
    assert not isinstance(jobs, ListedJobs)


@pytest.mark.parametrize(
    ("age", "minutes"), [("0", 0), ("5400", 90), ("-1", None), ("soon", None), ("9" * 30, None)]
)
async def test_a_cached_list_is_as_old_as_its_copy(
    web: Web, monkeypatch: pytest.MonkeyPatch, age: str, minutes: int | None
) -> None:
    monkeypatch.setattr(board_api, "utc_now", lambda: T0)
    web.lever("one")
    web.answers[LEVER_API].headers["Age"] = age

    jobs = await LeverAdapter("test").fetch_jobs(SITE, 5.0, 5)
    if minutes is None:
        assert not isinstance(jobs, ListedJobs)
    else:
        assert isinstance(jobs, ListedJobs)
        assert jobs.board_list.started_at == T0 - timedelta(minutes=minutes)
        assert jobs.board_list.finished_at == T0


async def test_a_redirected_list_still_describes_the_jobs(web: Web) -> None:
    """Ashby and Greenhouse answer some addresses with a 301 to the one with a slash."""

    web.lever("one")
    web.answers[f"{LEVER_API}/"] = web.answers[LEVER_API]
    web.answers[LEVER_API] = httpx.Response(301, headers={"Location": f"{LEVER_API}/"})

    jobs = await LeverAdapter("test").fetch_jobs(SITE, 5.0, 5)
    assert [(job.raw or {}).get("description") for job in jobs] == ["Hi"]
    assert not isinstance(jobs, ListedJobs)


async def test_a_list_is_dated_by_its_own_request(
    web: Web, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The page request before it can take long, and so can reading the answer."""

    clock = iter(T0 + timedelta(minutes=minute) for minute in range(9))
    monkeypatch.setattr(board_api, "utc_now", lambda: next(clock))
    web.lever("one")
    page, listed = web.answers[SITE], web.answers[LEVER_API]
    seen: list[datetime] = []
    answer = web._answer

    def slow_page(request: httpx.Request) -> httpx.Response:
        if request.url.host == "jobs.lever.co":
            seen.append(board_api.utc_now())
        return answer(request)

    monkeypatch.setattr(
        httpx, "AsyncClient", partial(REAL_CLIENT, transport=httpx.MockTransport(slow_page))
    )
    jobs = await LeverAdapter("test").fetch_jobs(SITE, 5.0, 5)

    assert (page.status_code, listed.status_code, seen) == (200, 200, [T0])
    assert isinstance(jobs, ListedJobs)
    assert jobs.board_list.started_at == T0 + timedelta(minutes=1)
    assert jobs.board_list.finished_at == T0 + timedelta(minutes=2)


async def test_other_vendors_state_no_board_list(web: Web) -> None:
    offer = {"slug": "one", "title": "One", "careers_url": "https://acme.recruitee.com/o/one"}
    web.answers = {
        "https://acme.recruitee.com/": httpx.Response(200, text='<a href="/o/one">One</a>'),
        "https://acme.recruitee.com/api/offers/": httpx.Response(200, json={"offers": [offer]}),
    }
    jobs = await RecruiteeAdapter("test").fetch_jobs("https://acme.recruitee.com/", 5.0, 5)

    assert [job.title for job in jobs] == ["One"]
    assert not isinstance(jobs, ListedJobs)


class Days:
    """Runs the worker once a day and tracks what it captured."""

    def __init__(self, client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
        self.client = client
        self.now = T0
        monkeypatch.setattr(worker_module, "utc_now", lambda: self.now)
        monkeypatch.setattr(board_api, "utc_now", lambda: self.now)

    def add_source(self, base_url: str = SITE) -> int:
        body = {"name": f"Board {self.now} {base_url}", "source_type": "lever"}
        response = self.client.post("/source-configs", json={**body, "base_url": base_url})
        assert response.status_code == 201, response.text
        source_id: int = response.json()["id"]
        return source_id

    def run(self, **body: Any) -> dict[str, Any]:
        run_id = self.client.post("/runs", json=body).json()["id"]
        worker = self.client.app.state.worker  # type: ignore[attr-defined]
        self.client.portal.call(worker._process_one_queued_run)  # type: ignore[union-attr]
        captured_at = self.now

        async def date_jobs(session: Any) -> None:
            """The column default does not use the simulated clock."""

            jobs = update(Job).where(Job.run_id == run_id)
            await session.execute(jobs.values(created_at=captured_at))

        _db(self.client, date_jobs)
        self.now += timedelta(days=1)
        run: dict[str, Any] = self.client.get(f"/runs/{run_id}").json()
        return run

    def move(self, source_id: int, base_url: str) -> None:
        moved = self.client.patch(f"/source-configs/{source_id}", json={"base_url": base_url})
        assert moved.status_code == 200, moved.text

    def track(self, title: str, **params: Any) -> int:
        jobs = self.client.get("/jobs", params=params).json()
        [job] = [job for job in jobs if job["title"] == title]
        created = self.client.post("/applications", json={"job_id": job["id"]})
        application_id: int = created.json()["id"]
        return application_id

    def counts(self) -> dict[str, int]:
        counts: dict[str, int] = self.client.get("/applications/postings").json()["counts"]
        return {status: number for status, number in counts.items() if number}

    def boards(self) -> list[str]:
        async def work(session: Any) -> list[str]:
            return list(await session.scalars(select(SourceRead.board).order_by(SourceRead.id)))

        boards: list[str] = _db(self.client, work)
        return boards


@pytest.fixture()
def days(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> Days:
    return Days(client, monkeypatch)


def test_a_posting_taken_down_is_reported_after_two_runs(days: Days, web: Web) -> None:
    """The job limit of 2 cuts the captured jobs, not the list; the query only sets scores."""

    days.add_source()
    web.lever("engineer", "writer", "chef", "pilot")
    days.run(query="python")
    application = days.track("Engineer")
    assert days.counts() == {"open": 1}

    web.lever("writer", "chef", "pilot")
    days.run(query="writer")
    assert days.counts() == {"unknown": 1}
    days.run()

    [item] = days.client.get("/applications/postings").json()["applications"]
    assert (item["application_id"], item["status"]) == (application, "gone")
    assert item["posting"]["gone_since"] == "2026-10-02T09:00:00Z"
    assert days.client.get(f"/applications/{application}").json()["stage"] == item["stage"]


def test_a_posting_that_only_the_page_leaves_out_is_open(days: Days, web: Web) -> None:
    days.add_source()
    web.lever("engineer", "writer")
    days.run()
    days.track("Engineer")
    web.lever("engineer", "writer", page=("writer",))
    for _ in range(3):
        days.run()

    assert days.counts() == {"open": 1}


def test_jobs_of_a_page_that_redirects_to_another_board_are_unknown(days: Days, web: Web) -> None:
    days.add_source()
    web.lever("engineer", site="another")
    web.lever("writer")
    another = {"Location": "https://jobs.lever.co/another"}
    web.answers[SITE] = httpx.Response(302, headers=another)
    days.run()
    days.track("Engineer")
    for _ in range(3):
        days.run()

    assert days.counts() == {"unknown": 1}


def test_a_source_moved_to_another_company_does_not_close_the_old_jobs(
    days: Days, web: Web
) -> None:
    """Both companies have a posting with the same id."""

    source = days.add_source()
    web.lever("engineer")
    days.run()
    days.track("Engineer")
    web.lever("engineer", "pilot", site="newco")
    days.move(source, "https://jobs.lever.co/newco")
    days.run()
    web.lever("pilot", site="newco")
    for _ in range(3):
        days.run()

    assert days.counts() == {"unknown": 1}


def test_an_id_alone_does_not_tie_a_job_to_a_posting(days: Days, web: Web) -> None:
    """As above, but the list could not be read when the job was captured."""

    source = days.add_source()
    web.lever("engineer")
    web.answers[LEVER_API] = httpx.Response(503)
    days.run()
    days.track("Engineer")
    days.move(source, "https://jobs.lever.co/newco")
    for listed in (("engineer", "pilot"), ("pilot",), ("pilot",)):
        web.lever(*listed, site="newco")
        days.run()

    assert days.client.get("/jobs/lifecycle?status=gone").json()["postings"]
    assert days.counts() == {"unknown": 1}


def test_a_job_captured_after_its_posting_left_the_list_is_unknown(days: Days, web: Web) -> None:
    days.add_source()
    web.lever("engineer", "pilot")
    days.run()
    web.lever("pilot")
    for _ in range(3):
        days.run()
    web.lever("pilot", page=("engineer", "pilot"))
    run = days.run()
    days.track("Engineer", run_id=run["id"])

    assert days.client.get("/jobs/lifecycle?status=gone").json()["postings"]
    assert days.counts() == {"unknown": 1}


def test_a_job_of_a_filtered_source_does_not_inherit_an_earlier_end(days: Days, web: Web) -> None:
    source = days.add_source()
    web.lever("engineer", "pilot")
    days.run()
    web.lever("pilot")
    for _ in range(3):
        days.run()
    days.move(source, f"{SITE}?team=Data")
    web.lever("pilot", page=("engineer",))
    run = days.run()
    days.track("Engineer", run_id=run["id"])

    assert days.client.get("/jobs/lifecycle?status=gone").json()["postings"]
    assert days.counts() == {"unknown": 1}


def test_an_older_capture_is_tied_to_the_posting_with_the_same_address(
    days: Days, web: Web
) -> None:
    """The list could not be read when the job was captured, but a later run has it."""

    days.add_source()
    web.lever("engineer", "pilot")
    listed = web.answers[LEVER_API]
    web.answers[LEVER_API] = httpx.Response(503)
    days.run()
    days.track("Engineer")
    assert days.counts() == {"unknown": 1}
    web.answers[LEVER_API] = listed
    days.run()
    assert days.counts() == {"open": 1}
    web.lever("pilot")
    days.run()
    days.run()

    assert days.counts() == {"gone": 1}


def test_two_sources_of_one_board_do_not_hide_each_others_postings(days: Days, web: Web) -> None:
    """The worker stores a URL once per run, under the first source that lists it."""

    second = days.add_source(f"{SITE}/")
    web.answers = {}
    web.lever("engineer")
    web.answers[f"{SITE}/"] = web.answers[SITE]
    days.run(source_config_ids=[second])
    days.track("Engineer")
    days.add_source()
    for _ in range(3):
        days.run()

    assert days.counts() == {"open": 1}
    assert len(days.boards()) == 7


def test_lists_that_cannot_be_read_or_are_empty_leave_the_status_alone(
    days: Days, web: Web
) -> None:
    days.add_source()
    web.lever("engineer")
    days.run()
    days.track("Engineer")
    web.lever(page=("writer",))
    days.run()
    web.answers[LEVER_API] = httpx.Response(503)
    days.run()
    web.answers[SITE] = httpx.Response(503)
    assert days.run()["status"] == "completed"

    assert days.counts() == {"open": 1}
    assert len(days.boards()) == 1


def test_jobs_are_kept_when_their_board_list_cannot_be_stored(
    days: Days, web: Web, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    web.lever("engineer", "writer")
    web.lever("pilot", site="other")
    days.add_source()
    days.add_source("https://jobs.lever.co/other")
    insert = posting_lifecycle.insert

    # The last statement fails in the database, after the list and its postings were added.
    monkeypatch.setattr(posting_lifecycle, "insert", lambda table: insert(SourceRead))
    run = days.run()

    assert run["status"] == "completed"
    titles = {job["title"] for job in days.client.get("/jobs").json()}
    assert titles == {"Engineer", "Writer", "Pilot"}
    assert days.boards() == []
    assert days.client.get("/jobs/lifecycle").json()["postings"] == []
    assert caplog.text.count("board_list_not_recorded") == 2
