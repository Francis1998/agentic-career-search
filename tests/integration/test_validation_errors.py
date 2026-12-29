"""A refused body value that JSON cannot write back is a ``422``, on any endpoint."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from tests.integration.test_schedules_api import _client


@pytest.fixture()
def client(sqlite_database_url: str) -> Iterator[TestClient]:
    yield from _client(sqlite_database_url)


@pytest.mark.parametrize("value", ["1e309", "-1e309", "NaN"])
def test_a_number_json_cannot_write_is_refused_not_a_server_error(
    client: TestClient, value: str
) -> None:
    response = client.post(
        "/saved-searches",
        content=f'{{"name": "score", "filters": {{"min_score": {value}}}}}',
        headers={"content-type": "application/json"},
    )

    assert response.status_code == 422
    [error] = response.json()["detail"]
    assert error["loc"] == ["body", "filters", "min_score"]
    assert error["input"] == str(float(value))


def test_text_that_is_not_unicode_is_refused_not_a_server_error(client: TestClient) -> None:
    response = client.post(
        "/saved-searches",
        content=r'{"name": "\ud800"}',
        headers={"content-type": "application/json"},
    )

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", "name"]


def test_a_body_that_is_not_utf8_is_refused_not_a_server_error(client: TestClient) -> None:
    response = client.post(
        "/saved-searches", content=b"caf\xe9", headers={"content-type": "text/plain"}
    )

    assert response.status_code == 422
    assert response.json()["detail"][0]["input"] == "caf\ufffd"
