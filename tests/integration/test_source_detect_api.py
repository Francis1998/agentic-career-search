"""``POST /source-configs/detect``: from a pasted link to a source, without any request."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from autoapply_agent.api import routes_source_configs
from autoapply_agent.services.source_detection import stored_key
from tests.integration.test_schedules_api import _client

DETECT = "/source-configs/detect"


@pytest.fixture()
def client(sqlite_database_url: str) -> Iterator[TestClient]:
    yield from _client(sqlite_database_url)


def test_detected_body_creates_the_source_once(client: TestClient) -> None:
    """The returned body is accepted as it is; afterwards the board is known by any link."""

    link = "https://boards.greenhouse.io/acme/jobs/123?gh_src=s3cret"
    answer = client.post(DETECT, json={"url": link}).raise_for_status().json()

    assert client.get("/source-configs").json() == []
    assert answer == {
        "status": "detected",
        "message": "This board runs on Greenhouse. Send create_body to POST /source-configs.",
        "candidates": [
            {
                "source_type": "greenhouse",
                "system": "Greenhouse",
                "base_url": "https://boards.greenhouse.io/acme",
                "suggested_name": "acme",
                "decided_by": [
                    {
                        "part": "host",
                        "value": "boards.greenhouse.io",
                        "meaning": "board host of Greenhouse",
                    },
                    {"part": "path", "value": "acme", "meaning": "names the company"},
                ],
                "warning": None,
                "existing_sources": [],
                "create_body": {
                    "name": "acme",
                    "source_type": "greenhouse",
                    "base_url": "https://boards.greenhouse.io/acme",
                },
            }
        ],
    }

    created = client.post("/source-configs", json=answer["candidates"][0]["create_body"])
    assert created.status_code == 201
    source_id = created.json()["id"]

    again = client.post(DETECT, json={"url": "job-boards.greenhouse.io/ACME"}).json()
    board = again["candidates"][0]
    assert board["existing_sources"] == [{"id": source_id, "name": "acme", "enabled": True}]
    assert board["create_body"] is None
    assert again["message"] == f"This Greenhouse board is already configured as source {source_id}."


def test_board_configured_by_hand_is_found(client: TestClient) -> None:
    """A stored embed address is the same board; its own query string is not repeated."""

    body = {
        "name": "by hand",
        "source_type": "greenhouse",
        "base_url": "https://boards.greenhouse.io/embed/job_board?for=acme&token=s3cret",
        "enabled": False,
    }
    source_id = client.post("/source-configs", json=body).json()["id"]

    response = client.post(DETECT, json={"url": "https://boards.greenhouse.io/acme"})

    assert response.json()["candidates"][0]["existing_sources"] == [
        {"id": source_id, "name": "by hand", "enabled": False}
    ]
    assert "which is disabled" in response.json()["message"]
    assert "s3cret" not in response.text


def test_source_that_reads_one_job_can_be_corrected(client: TestClient) -> None:
    """A source created with a job link is found, and the answer has the address it needs."""

    job = "https://acme.teamtailor.com/jobs/3681317-engineer"
    body = {"name": "acme", "source_type": "teamtailor", "base_url": job}
    source_id = client.post("/source-configs", json=body).json()["id"]

    board = client.post(DETECT, json={"url": job}).json()["candidates"][0]
    client.patch(f"/source-configs/{source_id}", json={"base_url": board["base_url"]})

    assert [source["id"] for source in board["existing_sources"]] == [source_id]
    stored = client.get(f"/source-configs/{source_id}").json()["base_url"]
    assert stored == "https://acme.teamtailor.com/jobs"


def test_same_company_elsewhere_is_not_the_same_board(client: TestClient) -> None:
    """Another system or region is a new source, with a name that is still free."""

    for name, source_type, base_url in (
        ("acme", "greenhouse", "https://boards.greenhouse.io/acme"),
        ("acme-lever", "lever", "https://jobs.lever.co/acme"),
        ("same address, other adapter", "jsonld", "https://jobs.eu.lever.co/acme"),
    ):
        body = {"name": name, "source_type": source_type, "base_url": base_url}
        client.post("/source-configs", json=body).raise_for_status()

    board = client.post(DETECT, json={"url": "https://jobs.eu.lever.co/acme"}).json()["candidates"][
        0
    ]

    assert board["existing_sources"] == []
    assert board["create_body"]["name"] == board["suggested_name"] == "acme-lever-2"
    assert client.post("/source-configs", json=board["create_body"]).status_code == 201


def test_ambiguous_link_returns_every_board(client: TestClient) -> None:
    """Nothing is picked for the caller."""

    link = "https://boards.greenhouse.io/acme?for=other"
    answer = client.post(DETECT, json={"url": link}).json()

    assert answer["status"] == "ambiguous"
    assert "2 boards" in answer["message"]
    assert [board["suggested_name"] for board in answer["candidates"]] == ["acme", "other"]


@pytest.mark.parametrize(
    ("link", "expected"),
    [
        ("https://careers.acme.com/jobs/1?token=s3cret", "careers.acme.com is not a board address"),
        ("https://boards.greenhouse.io.evil.com/acme", "boards.greenhouse.io.evil.com is not"),
        ("https://jobs.l\u0435ver.co/acme", "This host is not a board address"),
        ("https://apply.workable.com/j/A1B2C3", "https://apply.workable.com/{company}"),
    ],
)
def test_unrecognised_link_says_so(client: TestClient, link: str, expected: str) -> None:
    """An own domain, a lookalike and a link without a company give no candidate."""

    response = client.post(DETECT, json={"url": link})

    assert response.status_code == 200
    assert response.json()["status"] == "not_detected"
    assert response.json()["candidates"] == []
    assert expected in response.json()["message"]
    assert "s3cret" not in response.text


@pytest.mark.parametrize(
    "link",
    [
        "https://user:s3cret@jobs.lever.co/acme",
        "https://jobs.lever.co:s3cret/acme",
        "file:///s3cret",
        "https://jobs.lever.co/acme?token=" + "s3cret" * 1000,
    ],
)
def test_refused_link_is_not_echoed(client: TestClient, link: str) -> None:
    """``422`` names the field and the reason, without FastAPI's usual ``input``."""

    response = client.post(DETECT, json={"url": link})

    assert response.status_code == 422
    [error] = response.json()["detail"]
    assert (error["type"], error["loc"]) == ("link_invalid", ["body", "url"])
    assert "s3cret" not in response.text


@pytest.mark.parametrize(
    "body",
    [
        '{"url": ["https://ada:s3cret@jobs.lever.co/x?test=s3cret"]}',
        '{"url": {"s3cret": "s3cret"}}',
        '{"link": "https://jobs.lever.co/x?test=s3cret"}',
        '["https://jobs.lever.co/x?test=s3cret"]',
        '"https://jobs.lever.co/x?test=s3cret"',
        '{"url": "https://jobs.lever.co/s3cret\\ud800"}',
        '{"url": "https://jobs.lever.co/x?test=s3cret',
        '{"url": 1}',
        "{}",
        "",
    ],
)
def test_other_text_is_a_422_that_repeats_nothing(client: TestClient, body: str) -> None:
    """FastAPI's own validation errors come without the refused input on this route."""

    for content_type in ("application/json", "text/plain"):
        response = client.post(DETECT, content=body, headers={"content-type": content_type})

        assert response.status_code == 422
        assert all({"type", "loc", "msg"} <= set(error) for error in response.json()["detail"])
        assert "s3cret" not in response.text


def test_other_routes_keep_the_input_in_their_errors(client: TestClient) -> None:
    """Only the detection route changes its validation errors."""

    response = client.post("/source-configs", json={"name": 7})

    assert response.json()["detail"][0]["input"] == 7


def test_stored_link_with_a_second_name_is_one_board(client: TestClient) -> None:
    """A source reads the board in its path, so the other name is still free to create."""

    stored = "https://job-boards.greenhouse.io/gitlab?for=discord"
    body = {"name": "gitlab", "source_type": "greenhouse", "base_url": stored}
    source_id = client.post("/source-configs", json=body).json()["id"]

    def board(name: str) -> dict[str, Any]:
        link = f"https://job-boards.greenhouse.io/{name}"
        found: dict[str, Any] = client.post(DETECT, json={"url": link}).json()["candidates"][0]
        return found

    assert [source["id"] for source in board("gitlab")["existing_sources"]] == [source_id]
    assert board("discord")["existing_sources"] == []
    assert board("discord")["create_body"]["base_url"].endswith("/discord")


def test_stored_addresses_are_read_once_per_request(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A link with many names must not parse every stored address once per name."""

    for number in range(3):
        body = {
            "name": f"source {number}",
            "source_type": "greenhouse",
            "base_url": f"https://boards.greenhouse.io/company{number}",
        }
        client.post("/source-configs", json=body).raise_for_status()
    parsed: list[str] = []

    def count(base_url: str) -> tuple[str, ...] | None:
        parsed.append(base_url)
        return stored_key(base_url)

    monkeypatch.setattr(routes_source_configs, "stored_key", count)
    names = "&".join(f"for=company{number}" for number in range(100))
    link = f"https://boards.greenhouse.io/embed/job_board?{names}"
    answer = client.post(DETECT, json={"url": link}).json()

    assert len(answer["candidates"]) == 100
    assert [len(board["existing_sources"]) for board in answer["candidates"][:4]] == [1, 1, 1, 0]
    assert len(parsed) == 3


def test_nothing_is_requested_or_logged(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """No outbound client is opened and no log record holds the query string."""

    def refuse(*_: object, **__: object) -> None:
        raise AssertionError("detection must not use the network")

    monkeypatch.setattr(httpx, "AsyncClient", refuse)
    monkeypatch.setattr("socket.getaddrinfo", refuse)
    caplog.set_level(logging.DEBUG)

    for link in ("https://jobs.lever.co/acme?token=s3cret", "https://acme.com/?token=s3cret"):
        client.post(DETECT, json={"url": link}).raise_for_status()

    assert "s3cret" not in caplog.text
