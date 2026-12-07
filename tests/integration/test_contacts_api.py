"""API tests for the contacts book (``/contacts``, ``/applications/{id}/contacts``)."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, delete, event
from sqlalchemy.orm import ORMExecuteState, Session

from autoapply_agent.core.time import utc_now
from autoapply_agent.db.models import ApplicationContact, Contact
from autoapply_agent.services import contacts as contact_service
from tests.integration import test_applications_api as tracker_tests
from tests.integration import test_interviews_api as interview_tests
from tests.integration.test_applications_api import CONCURRENT_UPDATE, RivalWrite, rival_event
from tests.integration.test_interviews_api import (
    BeforeWrite,
    contact,
    schedule,
    timeline,
    track,
)
from tests.integration.test_jobs_match_api import MATCH_JOBS, client_for

rival = tracker_tests.rival  # the tracker tests' deterministic lost-race fixture
before_write = interview_tests.before_write  # a rival write between the route's reads
ACME, HOOLI = 1, 2


@pytest.fixture()
def client(sqlite_database_url: str) -> Iterator[TestClient]:
    """Client over the match fixtures."""

    yield from client_for(sqlite_database_url, MATCH_JOBS)


def names(response_json: list[dict[str, Any]]) -> list[str]:
    """Contact names of a list response."""

    return [item["name"] for item in response_json]


def test_creating_a_contact_normalizes_its_fields(client: TestClient) -> None:
    response = client.post(
        "/contacts",
        json={
            "name": "  Sam Lee ",
            "title": "Technical Recruiter",
            "company": "Acme Robotics",
            "email": "Sam.Lee@ACME.Example",
            "phone": "+1 (415) 555-0100 ext. 12",
            "profile_url": "https://profiles.example.com/sam-lee",
            "notes": "Met at PyCon.\nPrefers e-mail.",
            "tags": ["Recruiting", " warm   intro ", "recruiting"],
        },
    )

    assert response.status_code == 201, response.text
    created = response.json()
    assert response.headers["location"].endswith(f"/contacts/{created['id']}")
    assert created["name"] == "Sam Lee"
    assert created["email"] == "Sam.Lee@acme.example"
    assert created["phone"] == "+1 (415) 555-0100 ext. 12"
    assert created["tags"] == ["recruiting", "warm-intro"]
    assert created["applications"] == []
    assert created["interview_ids"] == []
    assert client.get(f"/contacts/{created['id']}").json() == created


@pytest.mark.parametrize(
    ("body", "error_type", "field"),
    [
        ({"name": "   "}, "text_blank", "name"),
        ({"name": "Sam\nLee"}, "text_control_characters", "name"),
        ({"email": "sam@"}, "email_invalid", "email"),
        ({"email": "sam lee@acme.example"}, "email_invalid", "email"),
        ({"email": "sam@localhost"}, "email_invalid", "email"),
        ({"email": "sam..lee@acme.example"}, "email_invalid", "email"),
        ({"phone": "call me maybe"}, "phone_invalid", "phone"),
        ({"phone": "12"}, "phone_invalid", "phone"),
        ({"profile_url": "javascript:alert(1)"}, "url_invalid", "profile_url"),
        ({"profile_url": "profiles.example.com/sam"}, "url_invalid", "profile_url"),
        ({"profile_url": "https://example.com:99999/x"}, "url_invalid", "profile_url"),
        ({"tags": ["no spaces? no!"]}, "tag_invalid", "tags"),
        ({"tags": [f"t{i}" for i in range(21)]}, "tag_invalid", "tags"),
        ({"notes": "x" * 5_001}, "string_too_long", "notes"),
        ({"nickname": "Sammy"}, "extra_forbidden", "nickname"),
    ],
)
def test_invalid_contact_fields_are_422(
    client: TestClient, body: dict[str, Any], error_type: str, field: str
) -> None:
    response = client.post("/contacts", json={"name": "Sam Lee", **body})

    assert response.status_code == 422, response.text
    [error] = response.json()["detail"]
    assert error["type"] == error_type
    assert error["loc"][:2] == ["body", field]


def test_patch_changes_sent_fields_and_null_clears_them(client: TestClient) -> None:
    sam = contact(client, "Sam Lee", email="sam@acme.example", title="Recruiter")
    before = client.get(f"/contacts/{sam}").json()

    updated = client.patch(
        f"/contacts/{sam}", json={"title": "Senior Recruiter", "email": None, "tags": ["Python"]}
    )
    unchanged = client.patch(f"/contacts/{sam}", json={"title": "Senior Recruiter"})

    assert updated.status_code == 200, updated.text
    assert (updated.json()["title"], updated.json()["email"]) == ("Senior Recruiter", None)
    assert updated.json()["tags"] == ["python"]
    assert updated.json()["updated_at"] >= before["updated_at"]
    assert unchanged.json()["updated_at"] == updated.json()["updated_at"]
    assert client.patch(f"/contacts/{sam}", json={"name": None}).status_code == 422
    assert client.patch(f"/contacts/{sam}", json={}).json()["detail"][0]["type"] == "update_empty"
    assert client.patch("/contacts/99", json={"title": "x"}).status_code == 404


def test_list_filters_sorts_and_pages(client: TestClient) -> None:
    acme = track(client, ACME)
    hooli = track(client, HOOLI)
    zoe = contact(client, "Zoe Park", company="Hooli", tags=["referral"])
    sam = contact(client, "Sam Lee", company="Acme Robotics", email="sam@acme.example")
    ana = contact(client, "ana ruiz", company="Acme Robotics", notes="Ask about the platform team")
    client.put(f"/applications/{acme}/contacts/{sam}", json={"relationship": "recruiter"})
    client.put(f"/applications/{acme}/contacts/{ana}", json={"relationship": "hiring_manager"})
    client.put(f"/applications/{hooli}/contacts/{zoe}", json={"relationship": "referrer"})

    everyone = client.get("/contacts")
    page = client.get("/contacts", params={"limit": 1, "offset": 1})

    assert names(everyone.json()) == ["ana ruiz", "Sam Lee", "Zoe Park"]
    assert everyone.headers["x-total-count"] == "3"
    assert names(page.json()) == ["Sam Lee"]
    assert page.headers["x-total-count"] == "3"
    assert names(client.get("/contacts", params={"company": "acme"}).json()) == [
        "ana ruiz",
        "Sam Lee",
    ]
    assert names(client.get("/contacts", params={"q": "platform"}).json()) == ["ana ruiz"]
    assert names(client.get("/contacts", params={"q": "acme.example"}).json()) == ["Sam Lee"]
    assert names(client.get("/contacts", params={"tag": "Referral"}).json()) == ["Zoe Park"]
    assert names(client.get("/contacts", params={"tag": "refer"}).json()) == []
    assert names(client.get("/contacts", params={"application_id": acme}).json()) == [
        "ana ruiz",
        "Sam Lee",
    ]
    assert names(client.get("/contacts", params={"relationship": "referrer"}).json()) == [
        "Zoe Park"
    ]
    assert names(
        client.get("/contacts", params={"application_id": acme, "relationship": "recruiter"}).json()
    ) == ["Sam Lee"]
    assert names(client.get("/contacts", params={"sort": "created"}).json()) == [
        "ana ruiz",
        "Sam Lee",
        "Zoe Park",
    ]
    assert client.get("/contacts", params={"tag": "bad tag!"}).status_code == 422
    assert client.get("/contacts", params={"q": "%"}).json() == []


def test_linking_is_idempotent_and_recorded_in_the_timeline(client: TestClient) -> None:
    application = track(client, ACME)
    sam = contact(client, "Sam Lee", title="Recruiter")

    created = client.put(
        f"/applications/{application}/contacts/{sam}",
        json={"relationship": "recruiter", "note": "Reached out first"},
    )
    repeated = client.put(
        f"/applications/{application}/contacts/{sam}",
        json={"relationship": "recruiter", "note": "Reached out first"},
    )
    relabelled = client.put(
        f"/applications/{application}/contacts/{sam}", json={"relationship": "referrer"}
    )

    assert created.status_code == 201, created.text
    assert created.json()["relationship"] == "recruiter"
    assert created.json()["contact"]["name"] == "Sam Lee"
    assert repeated.status_code == 200
    assert relabelled.status_code == 200
    assert (relabelled.json()["relationship"], relabelled.json()["note"]) == ("referrer", None)
    events = timeline(client, application)
    assert [event["event_type"] for event in events] == [
        "tracked",
        "contact_linked",
        "contact_updated",
    ]
    assert events[1]["changes"] == {
        "contact_id": sam,
        "name": "Sam Lee",
        "relationship": "recruiter",
        "note": "Reached out first",
    }
    assert events[2]["changes"] == {
        "contact_id": sam,
        "name": "Sam Lee",
        "relationship": {"from": "recruiter", "to": "referrer"},
        "note": {"from": "Reached out first", "to": None},
    }
    [listed] = client.get(f"/applications/{application}/contacts").json()
    assert listed == relabelled.json()
    links = client.get(f"/contacts/{sam}").json()["applications"]
    assert [(link["application_id"], link["relationship"], link["stage"]) for link in links] == [
        (application, "referrer", "saved")
    ]


def test_unlinking_keeps_the_contact_and_records_it(client: TestClient) -> None:
    application = track(client, ACME)
    sam = contact(client, "Sam Lee")
    client.put(f"/applications/{application}/contacts/{sam}", json={"relationship": "recruiter"})

    response = client.delete(f"/applications/{application}/contacts/{sam}")

    assert response.status_code == 204
    assert client.get(f"/applications/{application}/contacts").json() == []
    assert client.get(f"/contacts/{sam}").status_code == 200
    assert timeline(client, application)[-1]["event_type"] == "contact_unlinked"
    again = client.delete(f"/applications/{application}/contacts/{sam}")
    assert again.status_code == 404
    assert again.json() == {"detail": "contact is not linked to this application"}


def test_link_errors(client: TestClient) -> None:
    application = track(client, ACME)
    sam = contact(client, "Sam Lee")

    assert client.put(
        f"/applications/99/contacts/{sam}", json={"relationship": "recruiter"}
    ).json() == {"detail": "application not found"}
    assert client.put(
        f"/applications/{application}/contacts/99", json={"relationship": "recruiter"}
    ).json() == {"detail": "contact not found"}
    invalid = client.put(
        f"/applications/{application}/contacts/{sam}", json={"relationship": "friend"}
    )
    assert invalid.status_code == 422
    assert client.get("/applications/99/contacts").status_code == 404


def test_a_contact_in_use_cannot_be_deleted(client: TestClient) -> None:
    application = track(client, ACME)
    sam = contact(client, "Sam Lee")
    ana = contact(client, "Ana Ruiz")
    client.put(f"/applications/{application}/contacts/{sam}", json={"relationship": "recruiter"})
    interview = schedule(client, application, interviewer_contact_ids=[sam])

    blocked = client.delete(f"/contacts/{sam}")

    assert blocked.status_code == 409
    assert blocked.json()["detail"].startswith(
        f"contact {sam} is still linked to 1 application and listed as an interviewer on 1 "
        "interview"
    )
    assert client.get(f"/contacts/{sam}").json()["interview_ids"] == [interview["id"]]
    client.delete(f"/applications/{application}/contacts/{sam}")
    client.patch(f"/interviews/{interview['id']}", json={"interviewer_contact_ids": [ana]})
    assert client.delete(f"/contacts/{sam}").status_code == 204
    assert client.get(f"/contacts/{sam}").status_code == 404
    assert client.delete(f"/contacts/{sam}").status_code == 404


def test_a_link_that_loses_a_race_is_409_and_records_nothing(
    client: TestClient, rival: Callable[[RivalWrite], None]
) -> None:
    application = track(client, ACME)
    sam = contact(client, "Sam Lee")

    rival(lambda other: other.add(rival_event(application, 2, "note_added", note="theirs")))
    response = client.put(
        f"/applications/{application}/contacts/{sam}", json={"relationship": "recruiter"}
    )

    assert response.status_code == 409, response.text
    assert response.json() == CONCURRENT_UPDATE
    assert client.get(f"/applications/{application}/contacts").json() == []


def test_unlinking_a_contact_another_request_just_unlinked_is_404_and_recorded_once(
    client: TestClient, before_write: BeforeWrite
) -> None:
    application = track(client, ACME)
    sam = contact(client, "Sam Lee")
    client.put(f"/applications/{application}/contacts/{sam}", json={"relationship": "recruiter"})

    def unlink(other: Session) -> None:
        other.execute(
            delete(ApplicationContact).where(
                ApplicationContact.application_id == application,
                ApplicationContact.contact_id == sam,
            )
        )
        other.add(rival_event(application, 3, "contact_unlinked", changes={"contact_id": sam}))

    before_write(contact_service, unlink)
    response = client.delete(f"/applications/{application}/contacts/{sam}")

    assert response.status_code == 404, response.text
    assert response.json() == {"detail": "contact is not linked to this application"}
    assert [event["event_type"] for event in timeline(client, application)] == [
        "tracked",
        "contact_linked",
        "contact_unlinked",
    ]


def test_linking_a_contact_another_request_just_deleted_is_404_and_records_nothing(
    client: TestClient, before_write: BeforeWrite
) -> None:
    application = track(client, ACME)
    sam = contact(client, "Sam Lee")

    before_write(
        contact_service, lambda other: other.execute(delete(Contact).where(Contact.id == sam))
    )
    response = client.put(
        f"/applications/{application}/contacts/{sam}", json={"relationship": "recruiter"}
    )

    assert response.status_code == 404, response.text
    assert response.json() == {"detail": "contact not found"}
    assert client.get(f"/applications/{application}/contacts").json() == []
    assert [event["event_type"] for event in timeline(client, application)] == ["tracked"]


def test_ids_of_deleted_contacts_are_never_reused(client: TestClient) -> None:
    contact(client, "Sam Lee")
    deleted = contact(client, "Ana Ruiz")
    client.delete(f"/contacts/{deleted}")

    assert contact(client, "Zoe Park") == deleted + 1


@pytest.fixture()
def before_delete(sqlite_database_url: str) -> Iterator[Callable[[type[Any], RivalWrite], None]]:
    """Commit a rival write right before the request's next ``DELETE`` on a model runs.

    ``before_delete(Model, write)``: the request has read and checked everything and is
    about to send ``DELETE FROM <model's table>``; ``write`` commits first in a session of
    its own.
    """

    engine = create_engine(sqlite_database_url.replace("+aiosqlite", ""))
    armed: list[tuple[type[Any], RivalWrite]] = []

    def run_rival(state: ORMExecuteState) -> None:
        mapper = state.bind_mapper
        if armed and state.is_delete and mapper is not None and mapper.class_ is armed[-1][0]:
            _, write = armed.pop()
            with Session(engine) as other, other.begin():
                write(other)

    event.listen(Session, "do_orm_execute", run_rival)
    try:
        yield lambda model, write: armed.append((model, write))
    finally:
        event.remove(Session, "do_orm_execute", run_rival)
        engine.dispose()


def test_deleting_a_contact_another_request_just_linked_is_409_and_keeps_it(
    client: TestClient, before_delete: Callable[[type[Any], RivalWrite], None]
) -> None:
    application = track(client, ACME)
    sam = contact(client, "Sam Lee")

    def link(other: Session) -> None:
        now = utc_now()
        other.add(
            ApplicationContact(
                application_id=application,
                contact_id=sam,
                relationship="recruiter",
                created_at=now,
                updated_at=now,
            )
        )
        other.add(rival_event(application, 2, "contact_linked", changes={"contact_id": sam}))

    before_delete(Contact, link)
    response = client.delete(f"/contacts/{sam}")

    assert response.status_code == 409, response.text
    assert response.json()["detail"].startswith(f"contact {sam} is still linked to 1 application")
    assert client.get(f"/contacts/{sam}").status_code == 200
    linked = client.get(f"/applications/{application}/contacts").json()
    assert [item["contact_id"] for item in linked] == [sam]


def test_linking_a_contact_another_request_deletes_meanwhile_is_404(
    client: TestClient, rival: Callable[[RivalWrite], None]
) -> None:
    application = track(client, ACME)
    sam = contact(client, "Sam Lee")

    rival(lambda other: other.execute(delete(Contact).where(Contact.id == sam)))
    response = client.put(
        f"/applications/{application}/contacts/{sam}", json={"relationship": "recruiter"}
    )

    assert response.status_code == 404, response.text
    assert response.json() == {"detail": "contact not found"}
    assert [event["event_type"] for event in timeline(client, application)] == ["tracked"]


def test_the_link_event_records_the_initial_note(client: TestClient) -> None:
    application = track(client, ACME)
    sam = contact(client, "Sam Lee")

    client.put(
        f"/applications/{application}/contacts/{sam}",
        json={"relationship": "referrer", "note": "Former teammate at Initech"},
    )
    client.delete(f"/applications/{application}/contacts/{sam}")

    linked, unlinked = timeline(client, application)[1:]
    assert linked["changes"] == {
        "contact_id": sam,
        "name": "Sam Lee",
        "relationship": "referrer",
        "note": "Former teammate at Initech",
    }
    assert unlinked["changes"]["note"] == "Former teammate at Initech"


def test_editing_a_contact_another_request_deletes_meanwhile_is_404(
    client: TestClient, rival: Callable[[RivalWrite], None]
) -> None:
    sam = contact(client, "Sam Lee")

    rival(lambda other: other.execute(delete(Contact).where(Contact.id == sam)))
    response = client.patch(f"/contacts/{sam}", json={"title": "Recruiter"})

    assert response.status_code == 404, response.text
    assert response.json() == {"detail": "contact not found"}
