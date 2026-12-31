"""Posting lifecycles: a posting is gone only when complete lists of its board prove it."""

from __future__ import annotations

import itertools
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event

from autoapply_agent.adapters.board_api import BoardList, BoardPosting
from autoapply_agent.db.models import Application, Job, Run, SourceConfig
from autoapply_agent.services import posting_lifecycle
from autoapply_agent.services.posting_lifecycle import record_board_list
from tests.integration.test_saved_searches_api import _db
from tests.integration.test_schedules_api import _client

T0 = datetime(2026, 10, 1, 9, 0, tzinfo=UTC)
DAY = timedelta(days=1)
SITE = "https://jobs.lever.co/acme"
BOARD = "https://api.lever.co/v0/postings/acme"


def _posting(external_id: str, title: str = "Data Engineer", **values: Any) -> BoardPosting:
    fields = {
        "url": f"{SITE}/{external_id}",
        "vendor_url": f"{SITE}/{external_id}",
        "location": "Remote",
        "company": "acme",
        "markup": (),
        **values,
    }
    return BoardPosting(external_id=external_id, title=title, **fields)


ENGINEER = _posting("eng")
WRITER = _posting("wri", "Tech Writer")


@pytest.fixture()
def client(sqlite_database_url: str) -> Iterator[TestClient]:
    yield from _client(sqlite_database_url)


class History:
    """Records board lists with the function the worker uses, one run per list."""

    def __init__(self, client: TestClient) -> None:
        self.client = client
        self._numbers = itertools.count(1)
        self.source = self.add_source("Acme")

    def add_source(self, name: str) -> int:
        async def work(session: Any) -> int:
            source = SourceConfig(name=name, source_type="lever", base_url=SITE)
            session.add(source)
            await session.flush()
            return source.id

        source_id: int = _db(self.client, work)
        return source_id

    def read(self, at: datetime, *postings: BoardPosting, **values: Any) -> str:
        """Record that the board listed exactly ``postings`` at ``at``; return the run's id."""

        run_id = f"run-{next(self._numbers)}"

        async def work(session: Any) -> None:
            session.add(Run(id=run_id, status=values.get("status", "completed")))
            await session.flush()
            await record_board_list(
                session,
                BoardList(
                    values.get("board", BOARD),
                    postings,
                    started_at=at,
                    finished_at=at + values.get("took", timedelta(seconds=2)),
                ),
                run_id=run_id,
                source_config_id=values.get("source", self.source),
                base_url=values.get("base_url", SITE),
            )

        _db(self.client, work)
        return run_id

    def postings(self, **params: Any) -> list[dict[str, Any]]:
        response = self.client.get("/jobs/lifecycle", params=params)
        assert response.status_code == 200, response.text
        found: list[dict[str, Any]] = response.json()["postings"]
        return found

    def posting(self, external_id: str = "eng") -> dict[str, Any]:
        [found] = [item for item in self.postings() if item["external_id"] == external_id]
        return found

    def verdict(self, external_id: str = "eng") -> tuple[str, str]:
        found = self.posting(external_id)
        return found["status"], found["reason"]


@pytest.fixture()
def history(client: TestClient) -> History:
    return History(client)


def test_a_posting_is_gone_after_two_lists_without_it(history: History) -> None:
    history.read(T0, ENGINEER, WRITER)
    history.read(T0 + DAY, ENGINEER, WRITER)
    assert history.verdict() == ("open", "listed")

    history.read(T0 + 2 * DAY, WRITER)
    assert history.verdict() == ("unknown", "missing_unconfirmed")

    history.read(T0 + 3 * DAY, WRITER)
    gone = history.posting()
    assert (gone["status"], gone["reason"], gone["missed_reads"]) == ("gone", "missing", 2)
    assert gone["reads_seen"] == 2
    assert gone["first_seen_at"] == "2026-10-01T09:00:02Z"
    assert gone["last_seen_at"] == "2026-10-02T09:00:02Z"
    assert gone["gone_since"] == "2026-10-03T09:00:00Z"
    assert gone["checked_at"] == "2026-10-04T09:00:02Z"
    assert history.verdict("wri") == ("open", "listed")
    assert [item["external_id"] for item in history.postings(status="gone")] == ["eng"]


def test_two_quick_runs_count_as_one_look(history: History) -> None:
    history.read(T0, ENGINEER)
    history.read(T0 + DAY, WRITER)
    history.read(T0 + DAY + timedelta(minutes=59), WRITER)
    assert history.verdict() == ("unknown", "missing_unconfirmed")

    history.read(T0 + DAY + timedelta(minutes=60), WRITER)
    assert history.verdict() == ("gone", "missing")


@pytest.mark.parametrize("status", ["failed", "cancelled", "running"])
def test_a_run_that_did_not_complete_proves_no_absence(history: History, status: str) -> None:
    history.read(T0, ENGINEER)
    for day in (1, 2, 3):
        history.read(T0 + day * DAY, WRITER, status=status)
    assert history.verdict() == ("open", "listed")
    assert history.posting()["checked_at"] == "2026-10-01T09:00:02Z"

    history.read(T0 + 4 * DAY, WRITER)
    assert history.verdict() == ("unknown", "missing_unconfirmed")


def test_an_empty_list_proves_nothing(history: History) -> None:
    history.read(T0, ENGINEER)
    for day in (1, 2, 3):
        history.read(T0 + day * DAY)
    assert history.verdict() == ("open", "listed")


def test_a_clock_that_is_set_back_proves_no_absence(history: History) -> None:
    """The first lists were stamped a week ahead; the posting was seen after them."""

    history.read(T0, ENGINEER)
    history.read(T0 + 7 * DAY, WRITER)
    history.read(T0 + 7 * DAY + timedelta(hours=1), ENGINEER, WRITER)
    history.read(T0 + 8 * DAY, WRITER)
    history.read(T0 + 2 * DAY, ENGINEER, WRITER)
    assert history.verdict() == ("open", "listed")

    # Stored later but stamped before the last sighting: the order cannot be told.
    history.read(T0 + 3 * DAY, WRITER)
    history.read(T0 + 4 * DAY, WRITER)
    assert history.verdict() == ("unknown", "missing_unconfirmed")

    history.read(T0 + 9 * DAY, WRITER, took=timedelta(seconds=-1))
    history.read(T0 + 10 * DAY, WRITER, took=timedelta(seconds=-1))
    assert history.verdict() == ("unknown", "missing_unconfirmed")


def test_a_clock_set_back_between_two_lists_is_not_an_hour(history: History) -> None:
    history.read(T0, ENGINEER)
    history.read(T0 + DAY, WRITER)
    history.read(T0 + DAY - timedelta(hours=1), WRITER)
    assert history.verdict() == ("unknown", "missing_unconfirmed")

    history.read(T0 + DAY - timedelta(minutes=1), WRITER)
    assert history.verdict() == ("unknown", "missing_unconfirmed")

    history.read(T0 + DAY, WRITER)
    assert history.verdict() == ("gone", "missing")


def test_overlapping_runs_prove_no_absence(history: History) -> None:
    history.read(T0, ENGINEER, took=3 * DAY)
    history.read(T0 + DAY, WRITER)
    history.read(T0 + 2 * DAY, WRITER)
    assert history.verdict() == ("unknown", "missing_unconfirmed")


def test_a_source_with_a_new_address_leaves_its_old_board_unknown(
    history: History, client: TestClient
) -> None:
    history.read(T0, ENGINEER)
    history.read(T0 + DAY, WRITER)
    other = "https://jobs.lever.co/acme-labs"
    assert (
        client.patch(f"/source-configs/{history.source}", json={"base_url": other}).status_code
        == 200
    )
    assert history.verdict() == ("unknown", "board_not_read_anymore")
    for day in (2, 3, 4):
        history.read(T0 + day * DAY, _posting("lab"), base_url=other, board=f"{BOARD}-labs")

    assert history.verdict() == ("unknown", "board_not_read_anymore")
    assert history.verdict("lab") == ("open", "listed")


def test_two_sources_of_one_board_share_its_history(history: History) -> None:
    mirror = history.add_source("Acme mirror")
    history.read(T0, ENGINEER)
    history.read(T0 + DAY, ENGINEER, source=mirror)
    history.read(T0 + 2 * DAY, WRITER)
    history.read(T0 + 3 * DAY, WRITER, source=mirror)

    assert history.posting()["reads_seen"] == 2
    assert history.verdict() == ("gone", "missing")


def test_a_new_address_or_title_with_the_same_id_is_the_same_posting(history: History) -> None:
    moved = _posting("eng", "Data Engineer II", url="https://jobs.eu.lever.co/acme/eng")
    history.read(T0, ENGINEER)
    history.read(T0 + DAY, moved)
    history.read(T0 + 2 * DAY, ENGINEER)
    history.read(T0 + 3 * DAY, moved)

    [posting] = history.postings()
    assert (posting["status"], posting["reads_seen"], posting["came_back"]) == ("open", 4, 0)
    assert (posting["url"], posting["title"]) == (moved.url, moved.title)
    assert posting["times_listed"] == 1


def test_a_slow_run_does_not_bring_an_old_title_back(history: History) -> None:
    history.read(T0 + DAY, _posting("eng", "Data Engineer II"))
    history.read(T0, ENGINEER)

    posting = history.posting()
    assert (posting["title"], posting["status"]) == ("Data Engineer II", "open")
    assert posting["first_seen_at"] == "2026-10-01T09:00:02Z"
    assert posting["last_seen_at"] == "2026-10-02T09:00:02Z"


def test_a_posting_that_returns_is_open_and_says_it_came_back(history: History) -> None:
    history.read(T0, ENGINEER)
    history.read(T0 + DAY, WRITER)
    history.read(T0 + 2 * DAY, ENGINEER)  # missing once: not evidence that it was gone
    history.read(T0 + 3 * DAY, WRITER)
    history.read(T0 + 4 * DAY, WRITER)
    assert history.posting()["came_back"] == 0

    history.read(T0 + 5 * DAY, ENGINEER)
    posting = history.posting()
    assert (posting["status"], posting["came_back"], posting["reads_seen"]) == ("open", 1, 3)
    assert (posting["gone_since"], posting["times_listed"]) == (None, 2)


def test_reposts_count_the_periods_a_job_was_listed(history: History) -> None:
    berlin = _posting("9", location="Berlin")
    history.read(T0, _posting("1"), WRITER)
    history.read(T0 + 10 * DAY, WRITER, berlin)
    history.read(T0 + 11 * DAY, WRITER, berlin)
    history.read(T0 + 20 * DAY, WRITER, _posting("2", company="ACME, Inc."), berlin)
    history.read(T0 + 30 * DAY, WRITER, berlin)
    # Two openings side by side are one period.
    history.read(T0 + 31 * DAY, WRITER, _posting("3"), _posting("4"), berlin)

    first = history.posting("1")
    assert (first["status"], first["times_listed"], first["came_back"]) == ("gone", 3, 0)
    assert first["first_listed_at"] == "2026-10-01T09:00:02Z"
    assert first["relisted_url"] == f"{SITE}/4"
    current = history.posting("3")
    assert (current["times_listed"], current["relisted_url"]) == (3, None)
    assert history.posting("9")["times_listed"] == 1
    reposted = {item["external_id"] for item in history.postings(reposted=True)}
    assert reposted == {"1", "2", "3", "4"}
    assert {item["external_id"] for item in history.postings(reposted=False)} == {"9", "wri"}


def test_a_posting_that_returns_after_its_repost_is_a_third_period(history: History) -> None:
    first, second = _posting("a"), _posting("b")
    days = [(first,), (), (), (second,), (), (), (first,)]
    for day, listed in enumerate(days):
        history.read(T0 + day * DAY, WRITER, *listed)

    assert {history.posting(name)["times_listed"] for name in ("a", "b")} == {3}
    assert (history.posting("a")["came_back"], history.posting("a")["status"]) == (1, "open")
    assert history.posting("b")["relisted_url"] == first.url


def test_a_count_does_not_depend_on_the_other_titles_of_the_page(history: History) -> None:
    history.read(T0, ENGINEER)
    history.read(T0 + DAY, WRITER)
    history.read(T0 + 2 * DAY, WRITER, _posting("eng-2", "DATA ENGINEER"))

    counts = {item["times_listed"] for item in history.postings()}
    assert counts == {item["times_listed"] for item in history.postings(limit=1)} == {1}


def _track(client: TestClient, source: int | None, external_id: str | None, **values: Any) -> int:
    """Store a captured job and an application for it, and return the application's id."""

    async def work(session: Any) -> int:
        run_id = values.get("run_id", f"capture-{source}")
        if await session.get(Run, run_id) is None:
            session.add(Run(id=run_id, status="completed"))
            await session.flush()
        job = Job(
            run_id=run_id,
            source_config_id=source,
            external_id=external_id,
            title=f"Job {external_id}",
            company="acme",
            url=values.get("url", f"{SITE}/{external_id}"),
            score=0.5,
            plan_steps=[],
            created_at=T0,
        )
        session.add(job)
        await session.flush()
        application = Application(
            job_id=job.id,
            stage=values.get("stage", "applied"),
            archived=values.get("archived", False),
        )
        session.add(application)
        await session.flush()
        return application.id

    application_id: int = _db(client, work)
    return application_id


def test_tracked_applications_whose_posting_is_gone(history: History, client: TestClient) -> None:
    stages = ["saved", "applied", "interview", "offer"]
    history.read(T0, *(_posting(name) for name in [*stages, "archived", "listed"]))
    applications = {name: _track(client, history.source, name, stage=name) for name in stages}
    _track(client, history.source, "archived", archived=True)
    listed = _track(client, history.source, "listed")
    # Not on any list, without an id, without a source, and an id of another source's board.
    other = history.add_source("Unread")
    for source, name in ((history.source, "x"), (history.source, None), (None, "saved")):
        _track(client, source, name)
    _track(client, other, "saved")
    for day in (1, 2):
        history.read(T0 + day * DAY, _posting("listed"))
    before = client.get("/applications").json()

    result = client.get("/applications/postings").json()

    assert (result["total"], result["checked"]) == (8, 8)
    assert result["counts"] == {"open": 1, "gone": 3, "unknown": 4}
    assert [(item["application_id"], item["stage"]) for item in result["applications"]] == [
        (applications[stage], stage) for stage in ("interview", "applied", "saved")
    ]
    assert result["applications"][0]["posting"]["gone_since"] == "2026-10-02T09:00:00Z"
    gone = {item["external_id"]: item for item in history.postings(status="gone")}
    for item in result["applications"]:
        assert item["posting"] == gone[item["stage"]]
    offers = client.get("/applications/postings", params={"stage": ["offer", "accepted"]}).json()
    assert [item["application_id"] for item in offers["applications"]] == [applications["offer"]]
    still_open = client.get("/applications/postings", params={"status": "open"}).json()
    assert [item["application_id"] for item in still_open["applications"]] == [listed]
    unknown = client.get("/applications/postings", params={"status": "unknown"}).json()
    assert {(item["reason"], item["posting"]) for item in unknown["applications"]} == {
        ("never_on_a_complete_list", None)
    }
    assert client.get("/applications").json() == before


def test_a_job_is_tied_to_the_list_of_its_own_run(history: History, client: TestClient) -> None:
    listed = history.read(T0, ENGINEER, WRITER)
    without = history.read(T0 + DAY, WRITER)
    history.read(T0 + 2 * DAY, WRITER)
    other_address = {"url": "https://careers.acme.com/eng"}
    tied = _track(client, history.source, "eng", run_id=listed, **other_address)
    _track(client, history.source, "eng", run_id=without, **other_address)

    result = client.get("/applications/postings").json()
    assert result["counts"] == {"open": 0, "gone": 1, "unknown": 1}
    assert [item["application_id"] for item in result["applications"]] == [tied]


def test_every_tracked_application_can_be_reached(history: History, client: TestClient) -> None:
    history.read(T0, *(_posting(str(number)) for number in range(5)))
    applications = [_track(client, history.source, str(number)) for number in range(5)]
    for day in (1, 2):
        history.read(T0 + day * DAY, WRITER)

    pages = [
        client.get("/applications/postings", params={"limit": 2, "offset": offset}).json()
        for offset in (0, 2, 4, 6)
    ]

    found = [[item["application_id"] for item in page["applications"]] for page in pages]
    newest = applications[::-1]
    assert found == [newest[:2], newest[2:4], newest[4:], []]
    assert {page["counts"]["gone"] for page in pages} == {5}


def test_a_run_that_ends_during_the_request_does_not_make_a_posting_gone(
    history: History, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The posting was missing once and is listed again by the run that ends meanwhile."""

    history.read(T0, ENGINEER)
    history.read(T0 + DAY, WRITER)
    boards = posting_lifecycle._Boards
    load = boards._load_sightings
    pending = [True]

    async def load_then_a_run_ends(self: Any, posting_ids: set[int]) -> Any:
        found = await load(self, posting_ids)
        if pending:
            pending.clear()
            async with client.app.state.session_factory() as session:  # type: ignore[attr-defined]
                session.add(Run(id="late", status="completed"))
                await session.flush()
                await record_board_list(
                    session,
                    BoardList(BOARD, (ENGINEER,), T0 + 2 * DAY, T0 + 2 * DAY),
                    run_id="late",
                    source_config_id=history.source,
                    base_url=SITE,
                )
                await session.commit()
        return found

    monkeypatch.setattr(boards, "_load_sightings", load_then_a_run_ends)

    assert history.verdict() == ("unknown", "missing_unconfirmed")
    assert history.verdict() == ("open", "listed")


def test_pages_continue_until_every_posting_was_listed_once(
    history: History, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(posting_lifecycle, "_BATCH", 3)
    monkeypatch.setattr(posting_lifecycle, "MAX_EVALUATED", 6)
    postings = [_posting(f"{number:02}", f"Job {number}") for number in range(20)]
    history.read(T0, *postings)
    for day in (1, 2):
        history.read(T0 + day * DAY, *postings[4:])

    for params, expected in (({}, 20), ({"status": "gone"}, 4), ({"status": "unknown"}, 0)):
        seen: list[str] = []
        cursor: dict[str, Any] = {}
        for _ in range(20):
            page = client.get("/jobs/lifecycle", params={"limit": 5, **params, **cursor}).json()
            seen += [item["url"] for item in page["postings"]]
            if page["next_before_id"] is None:
                break
            cursor = {"before_id": page["next_before_id"]}
        assert len(seen) == len(set(seen)) == expected


@pytest.mark.parametrize(
    "path",
    [
        "/jobs/lifecycle?status=closed",
        "/jobs/lifecycle?limit=0",
        "/jobs/lifecycle?limit=201",
        "/jobs/lifecycle?before_id=9223372036854775808",
        "/jobs/lifecycle?source_config_id=0",
        "/applications/postings?stage=lost",
        "/applications/postings?limit=201",
        "/applications/postings?offset=-1",
    ],
)
def test_invalid_parameters_are_refused(client: TestClient, path: str) -> None:
    assert client.get(path).status_code == 422


def test_an_empty_database_has_no_postings(client: TestClient) -> None:
    assert client.get("/jobs/lifecycle").json() == {"postings": [], "next_before_id": None}
    assert client.get("/applications/postings").json() == {
        "total": 0,
        "checked": 0,
        "counts": {"open": 0, "gone": 0, "unknown": 0},
        "applications": [],
    }


def test_no_query_scans_a_whole_table(history: History, client: TestClient) -> None:
    history.read(T0, ENGINEER, WRITER)
    _track(client, history.source, "eng")
    statements: list[tuple[str, Any]] = []
    engine = client.app.state.engine.sync_engine  # type: ignore[attr-defined]

    def remember(_c: Any, _u: Any, statement: str, values: Any, _x: Any, _m: Any) -> None:
        statements.append((statement, values))

    event.listen(engine, "before_cursor_execute", remember)
    history.postings()
    history.postings(source_config_id=history.source)
    client.get("/applications/postings")
    event.remove(engine, "before_cursor_execute", remember)

    async def explain(session: Any) -> list[str]:
        connection = await session.connection()
        plan: list[str] = []
        for sql, values in statements:
            rows = await connection.exec_driver_sql(f"EXPLAIN QUERY PLAN {sql}", values)
            plan += [row[-1] for row in rows]
        return plan

    scans = {step for step in _db(client, explain) if step.startswith("SCAN")}
    # Newest first over the primary key, cut by LIMIT; applications are few.
    assert scans <= {"SCAN listed_postings", "SCAN applications"}
