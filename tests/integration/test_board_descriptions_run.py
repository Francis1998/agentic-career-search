"""A Greenhouse board captured by a real run: what its descriptions change, and what not."""

from __future__ import annotations

import asyncio
import csv
import io
import json
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from autoapply_agent.adapters.greenhouse import GreenhouseAdapter
from autoapply_agent.adapters.workable import WorkableAdapter
from autoapply_agent.core.config import Settings
from autoapply_agent.main import create_app

FIXTURES = Path(__file__).resolve().parents[2] / "docs/guides/demo-greenhouse"
BOARD_URL = "https://job-boards.greenhouse.io/tidewater-robotics"
RESUME = "Python, FastAPI, PostgreSQL, Kafka, Kubernetes"
SENTENCE = "plans robot missions"


def _capture(client: TestClient) -> str:
    run_id: str = client.post("/runs", json={"query": "python"}).json()["id"]
    for _ in range(200):
        if client.get(f"/runs/{run_id}").json()["status"] in {"completed", "failed"}:
            break
        time.sleep(0.05)
    return run_id


def test_job_listed_by_the_page_and_later_by_the_endpoint_is_one_posting(
    sqlite_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The two answers of Workable link and name one job differently."""

    pages = iter(
        [
            '<li class="job"><a href="/acme/j/DF694D45CA/">Platform Engineer</a>'
            '<span class="location">Berlin</span></li>',
            "<div id='app'></div>",
        ],
    )
    job = {
        "shortcode": "DF694D45CA",
        "title": "Platform Engineer",
        "url": "https://apply.workable.com/j/DF694D45CA",
        "city": "Berlin",
        "description": "<p>Kubernetes</p>",
    }

    async def page(*_: object) -> str:
        return next(pages)

    async def account(*_: object) -> bytes:
        return json.dumps({"name": "Acme GmbH", "jobs": [job]}).encode()

    monkeypatch.setattr(WorkableAdapter, "_request_html", page)
    monkeypatch.setattr(WorkableAdapter, "_request_board", account)
    settings = Settings(
        DATABASE_URL=sqlite_database_url,
        WORKER_POLL_INTERVAL_SECONDS=0.05,
        ENABLE_WORKER=True,
        ENVIRONMENT="test",
    )
    with TestClient(create_app(settings)) as client:
        base_url = "https://apply.workable.com/acme/"
        source = {"name": "acme", "source_type": "workable", "base_url": base_url}
        assert client.post("/source-configs", json=source).status_code == 201
        saved = client.post("/saved-searches", json={"name": "all", "filters": {}}).json()
        _capture(client)
        new = f"/saved-searches/{saved['id']}/new"
        seen = {"seen_keys": client.get(new).json()["seen_keys"]}
        assert len(seen["seen_keys"]) == 1
        client.post(f"/saved-searches/{saved['id']}/seen", json=seen).raise_for_status()
        first, second = (
            client.get("/jobs", params={"dedupe": True}).json(),
            client.get("/jobs").json() if _capture(client) else [],
        )
        assert [len(first), len(second)] == [1, 2]
        assert len({job["url"] for job in second}) == 1
        assert len(client.get("/jobs", params={"dedupe": True}).json()) == 1
        assert client.get("/jobs/feed.atom").text.count("<entry>") == 1
        assert client.get(new).json()["seen_keys"] == []
        tracked = [
            client.post("/applications", json={"job_id": job["id"]}).status_code for job in second
        ]
        assert tracked == [201, 409]


def test_run_cancelled_while_the_page_loads_does_not_ask_for_the_list(
    sqlite_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    page_requested, cancel_sent = threading.Event(), threading.Event()
    list_requests: list[object] = []

    async def page(*_: object) -> str:
        page_requested.set()
        await asyncio.to_thread(cancel_sent.wait, 10)
        return (FIXTURES / "board.html").read_text(encoding="utf-8")

    async def postings(*arguments: object) -> bytes:
        list_requests.append(arguments)
        return (FIXTURES / "jobs.json").read_bytes()

    monkeypatch.setattr(GreenhouseAdapter, "_request_html", page)
    monkeypatch.setattr(GreenhouseAdapter, "_request_board", postings)
    settings = Settings(
        DATABASE_URL=sqlite_database_url,
        WORKER_POLL_INTERVAL_SECONDS=0.05,
        ENABLE_WORKER=True,
        ENVIRONMENT="test",
    )
    with TestClient(create_app(settings)) as client:
        source = {"name": "tidewater", "source_type": "greenhouse", "base_url": BOARD_URL}
        assert client.post("/source-configs", json=source).status_code == 201
        run_id = client.post("/runs", json={}).json()["id"]
        assert page_requested.wait(10)
        client.post(f"/runs/{run_id}/cancel").raise_for_status()
        cancel_sent.set()
        for _ in range(200):
            if client.get(f"/runs/{run_id}").json()["status"] == "cancelled":
                break
            time.sleep(0.05)
        assert client.get(f"/runs/{run_id}").json()["status"] == "cancelled"
        assert client.get("/jobs").json() == []
    assert list_requests == []


def test_descriptions_change_matching_and_pay_but_not_scores_or_feeds(
    sqlite_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def page(*_: object) -> str:
        return (FIXTURES / "board.html").read_text(encoding="utf-8")

    async def no_postings(*_: object) -> bytes:
        return b'{"jobs": []}'

    async def postings(*_: object) -> bytes:
        return (FIXTURES / "jobs.json").read_bytes()

    monkeypatch.setattr(GreenhouseAdapter, "_request_html", page)
    settings = Settings(
        DATABASE_URL=sqlite_database_url,
        WORKER_POLL_INTERVAL_SECONDS=0.05,
        ENABLE_WORKER=True,
        ENVIRONMENT="test",
    )
    seen: list[dict[str, Any]] = []
    with TestClient(create_app(settings)) as client:
        source = {"name": "tidewater", "source_type": "greenhouse", "base_url": BOARD_URL}
        assert client.post("/source-configs", json=source).status_code == 201
        for list_response in (no_postings, postings):
            monkeypatch.setattr(GreenhouseAdapter, "_request_board", list_response)
            run_id = _capture(client)
            scope = {"run_id": run_id}
            match = client.post("/jobs/match", json={"resume_text": RESUME, **scope}).json()
            seen.append(
                {
                    "jobs": client.get("/jobs", params=scope).json(),
                    "matched": {job["title"]: job["matched_skills"] for job in match["jobs"]},
                    "csv": client.get("/jobs/export", params={**scope, "format": "csv"}).text,
                    "atom": client.get("/jobs/feed.atom", params=scope).text,
                    "deduped": client.get("/jobs", params={"dedupe": True}).json(),
                }
            )

    before, after = seen
    assert before["matched"]["Senior Python Engineer"] == ["python"]
    assert after["matched"]["Senior Python Engineer"] == [
        *("python", "fastapi", "postgresql", "kafka", "kubernetes"),
    ]
    assert all("description" not in job["raw"] for job in before["jobs"])
    assert all(0 < len(job["raw"]["description"]) <= 10_000 for job in after["jobs"])
    assert SENTENCE in json.dumps(after["jobs"])

    same = ("title", "url", "location", "company", "external_id", "score", "plan_steps")
    decisions = [
        [
            {**{name: job[name] for name in same}, "decision": job["raw"]["agent_decision"]}
            for job in side["jobs"]
        ]
        for side in (before, after)
    ]
    assert decisions[0] == decisions[1]
    # The second capture joins the four postings that are already known.
    assert [job["id"] for job in after["deduped"]] == [job["id"] for job in before["deduped"]]

    for feed in ("csv", "atom"):
        assert "Senior Python Engineer" in after[feed]
        assert SENTENCE not in after[feed]
    [row] = [
        row
        for row in csv.DictReader(io.StringIO(after["csv"]))
        if row["title"] == "Senior Python Engineer"
    ]
    assert (row["salary_min_annual"], row["salary_currency"]) == ("150000", "CAD")
