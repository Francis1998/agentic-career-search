"""Contacts book: the people behind tracked applications (recruiters, hiring managers ...).

A contact is a person the user deals with during a job search. Contacts are linked to
tracked applications with one relationship each (``recruiter``, ``hiring_manager``,
``interviewer``, ``referrer``, ``other``), and interviews list contacts as interviewers
(:mod:`~autoapply_agent.services.interviews`). Linking, re-labelling and unlinking append
``contact_linked`` / ``contact_updated`` / ``contact_unlinked`` events to the
application's timeline, so a write that loses a race with another write on the same
application is rejected like a stage move. A contact still linked anywhere cannot be
deleted.

The HTTP routes (``/contacts``, ``/applications/{id}/contacts``) write through this
module; the read-only MCP tool ``list_contacts`` only uses its queries. Local
bookkeeping only: nothing here sends a message, imports contacts from another service or
touches the network.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import ColumnElement, String, cast, delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from autoapply_agent.db.models import (
    Application,
    ApplicationContact,
    ApplicationEvent,
    Contact,
    ContactRelationship,
    Interview,
    InterviewInterviewer,
    Job,
)
from autoapply_agent.services.application_tracker import (
    ApplicationEventType,
    begin_application_write,
    record_application_event,
)

MAX_CONTACT_NOTES_CHARS = 5_000
"""Longest accepted contact ``notes``."""
MAX_LINK_NOTE_CHARS = 500
"""Longest accepted note on an application link (how this person relates to it)."""
CONTACT_FIELDS: tuple[str, ...] = (
    "name",
    "title",
    "company",
    "email",
    "phone",
    "profile_url",
    "notes",
    "tags",
)


class ContactSort(StrEnum):
    """Supported contact orderings; ``id`` breaks ties so paging is stable."""

    NAME = "name"
    UPDATED = "updated"
    CREATED = "created"


class ContactNotFoundError(LookupError):
    """The contact is gone: another request deleted it after it was loaded."""


class LinkNotFoundError(LookupError):
    """The contact is not linked to the application (any more)."""


class ContactInUseError(Exception):
    """The contact is still linked to applications or listed as an interviewer.

    Attributes:
        contact_id: The contact.
        applications: Applications it is linked to.
        interviews: Interviews it is an interviewer on.
    """

    def __init__(self, contact_id: int, *, applications: int, interviews: int) -> None:
        self.contact_id = contact_id
        self.applications = applications
        self.interviews = interviews
        uses = []
        if applications:
            uses.append(f"linked to {applications} application{'s' if applications > 1 else ''}")
        if interviews:
            uses.append(
                f"listed as an interviewer on {interviews} interview{'s' if interviews > 1 else ''}"
            )
        super().__init__(
            f"contact {contact_id} is still {' and '.join(uses)}; unlink it from those "
            "applications and remove it from those interviews' interviewer_contact_ids first"
        )


@dataclass(slots=True, frozen=True)
class ContactFilters:
    """Filters of ``GET /contacts`` and the MCP ``list_contacts`` tool.

    Attributes:
        q: Whitespace-separated terms; each must match the name, title, company, e-mail
            or notes.
        company: Case-insensitive substring of the company.
        tag: Only contacts carrying this (normalized) tag.
        application_id: Only contacts linked to this application.
        relationship: Only contacts linked with this relationship (to any application,
            or to ``application_id``).
        sort: Result ordering.
    """

    q: str | None = None
    company: str | None = None
    tag: str | None = None
    application_id: int | None = None
    relationship: ContactRelationship | None = None
    sort: ContactSort = ContactSort.NAME


@dataclass(slots=True, frozen=True)
class ContactLinkView:
    """One application a contact is linked to, with the job it tracks."""

    link: ApplicationContact
    application: Application
    job: Job


@dataclass(slots=True, frozen=True)
class ContactPage:
    """One page of contacts with the total number of matches."""

    total: int
    items: list[Contact]


def contact_tags(contact: Contact) -> list[str]:
    """The contact's tags (empty when none are stored)."""

    tags = contact.tags if isinstance(contact.tags, list) else []
    return [tag for tag in tags if isinstance(tag, str)]


# ---------------------------------------------------------------------------
# Reads (shared with the read-only MCP tools)
# ---------------------------------------------------------------------------


def _conditions(filters: ContactFilters) -> list[ColumnElement[bool]]:
    """Translate filters into SQL conditions over ``contacts``."""

    conditions: list[ColumnElement[bool]] = []
    for term in (filters.q or "").split():
        conditions.append(
            or_(
                Contact.name.icontains(term, autoescape=True),
                Contact.title.icontains(term, autoescape=True),
                Contact.company.icontains(term, autoescape=True),
                Contact.email.icontains(term, autoescape=True),
                Contact.notes.icontains(term, autoescape=True),
            )
        )
    if filters.company and filters.company.strip():
        conditions.append(Contact.company.icontains(filters.company.strip(), autoescape=True))
    if filters.tag:
        # Tags are normalized to [a-z0-9_.+-], so the quoted tag only matches a whole
        # element of the stored JSON array.
        conditions.append(cast(Contact.tags, String).contains(f'"{filters.tag}"', autoescape=True))
    if filters.application_id is not None or filters.relationship is not None:
        linked = select(ApplicationContact.id).where(ApplicationContact.contact_id == Contact.id)
        if filters.application_id is not None:
            linked = linked.where(ApplicationContact.application_id == filters.application_id)
        if filters.relationship is not None:
            linked = linked.where(ApplicationContact.relationship == filters.relationship.value)
        conditions.append(linked.exists())
    return conditions


def _order_by(sort: ContactSort) -> tuple[ColumnElement[Any], ...]:
    """``ORDER BY`` clauses for ``sort``."""

    if sort is ContactSort.UPDATED:
        return (Contact.updated_at.desc(), Contact.id.desc())
    if sort is ContactSort.CREATED:
        return (Contact.created_at.desc(), Contact.id.desc())
    return (func.lower(Contact.name).asc(), Contact.id.asc())


async def list_contacts(
    session: AsyncSession, filters: ContactFilters, *, limit: int | None, offset: int = 0
) -> ContactPage:
    """Return one page of matching contacts and the total number of matches."""

    conditions = _conditions(filters)
    total = await session.scalar(select(func.count()).select_from(Contact).where(*conditions))
    statement = select(Contact).where(*conditions).order_by(*_order_by(filters.sort))
    statement = statement.offset(offset)
    if limit is not None:
        statement = statement.limit(limit)
    return ContactPage(total=int(total or 0), items=list(await session.scalars(statement)))


async def contact_links(
    session: AsyncSession, contact_ids: Sequence[int]
) -> dict[int, list[ContactLinkView]]:
    """Applications each contact is linked to (archived ones included), oldest link first."""

    if not contact_ids:
        return {}
    rows = await session.execute(
        select(ApplicationContact, Application, Job)
        .join(Application, Application.id == ApplicationContact.application_id)
        .join(Job, Job.id == Application.job_id)
        .where(ApplicationContact.contact_id.in_(contact_ids))
        .order_by(ApplicationContact.id.asc())
    )
    links: dict[int, list[ContactLinkView]] = defaultdict(list)
    for link, application, job in rows.tuples():
        links[link.contact_id].append(ContactLinkView(link, application, job))
    return dict(links)


async def interviews_with(
    session: AsyncSession, contact_ids: Sequence[int]
) -> dict[int, list[int]]:
    """Ids of the interviews each contact is an interviewer on, in id order."""

    if not contact_ids:
        return {}
    rows = await session.execute(
        select(InterviewInterviewer.contact_id, InterviewInterviewer.interview_id)
        .join(Interview, Interview.id == InterviewInterviewer.interview_id)
        .where(InterviewInterviewer.contact_id.in_(contact_ids))
        .order_by(InterviewInterviewer.interview_id.asc())
    )
    interviews: dict[int, list[int]] = defaultdict(list)
    for contact_id, interview_id in rows.tuples():
        interviews[int(contact_id)].append(int(interview_id))
    return dict(interviews)


async def application_contacts(
    session: AsyncSession, application_id: int
) -> list[tuple[ApplicationContact, Contact]]:
    """Contacts linked to an application, oldest link first."""

    rows = await session.execute(
        select(ApplicationContact, Contact)
        .join(Contact, Contact.id == ApplicationContact.contact_id)
        .where(ApplicationContact.application_id == application_id)
        .order_by(ApplicationContact.id.asc())
    )
    return [(link, contact) for link, contact in rows.tuples()]


async def get_link(
    session: AsyncSession, application_id: int, contact_id: int
) -> ApplicationContact | None:
    """The link between an application and a contact, if any (re-read from the database)."""

    return await session.scalar(
        select(ApplicationContact)
        .where(
            ApplicationContact.application_id == application_id,
            ApplicationContact.contact_id == contact_id,
        )
        .execution_options(populate_existing=True)
    )


# ---------------------------------------------------------------------------
# Writes (the caller commits)
# ---------------------------------------------------------------------------


def create_contact(session: AsyncSession, values: dict[str, Any], *, now: datetime) -> Contact:
    """Add a contact built from validated ``values`` (see :data:`CONTACT_FIELDS`)."""

    contact = Contact(
        **{name: values.get(name) for name in CONTACT_FIELDS}, created_at=now, updated_at=now
    )
    session.add(contact)
    return contact


def update_contact(contact: Contact, values: dict[str, Any], *, now: datetime) -> bool:
    """Apply the sent fields; return whether anything changed (``updated_at`` then moves)."""

    changed = False
    for name in CONTACT_FIELDS:
        if name in values and values[name] != getattr(contact, name):
            setattr(contact, name, values[name])
            changed = True
    if changed:
        contact.updated_at = now
    return changed


async def contact_exists(session: AsyncSession, contact_id: int) -> bool:
    """Whether the contact exists (inside a write: as of that write's transaction)."""

    return await session.scalar(select(Contact.id).where(Contact.id == contact_id)) is not None


async def delete_contact(session: AsyncSession, contact: Contact) -> None:
    """Delete a contact that is no longer linked anywhere (the caller commits).

    The row is deleted first and its uses are counted afterwards, inside the same write
    transaction: a link or interviewer row committed before the ``DELETE`` is counted, and
    one attempted after it re-checks the contact once the ``DELETE`` is decided (see
    :func:`link_contact`), so a contact in use is never deleted.

    Raises:
        ContactInUseError: If it is linked to an application or is an interviewer; roll
            back (the ``DELETE`` is part of the failed write).
    """

    # A Core DELETE: a contact another request deleted meanwhile is simply gone.
    await session.execute(delete(Contact).where(Contact.id == contact.id))
    applications = await session.scalar(
        select(func.count())
        .select_from(ApplicationContact)
        .where(ApplicationContact.contact_id == contact.id)
    )
    interviews = await session.scalar(
        select(func.count())
        .select_from(InterviewInterviewer)
        .where(InterviewInterviewer.contact_id == contact.id)
    )
    if applications or interviews:
        raise ContactInUseError(
            contact.id, applications=int(applications or 0), interviews=int(interviews or 0)
        )
    session.expunge(contact)


async def link_contact(
    session: AsyncSession,
    application: Application,
    contact: Contact,
    relationship: ContactRelationship,
    *,
    note: str | None,
    now: datetime,
) -> tuple[ApplicationContact, bool, ApplicationEvent | None]:
    """Link ``contact`` to ``application`` (or change the link's relationship or note).

    Args:
        session: Active async DB session.
        application: Tracked application.
        contact: Contact to link.
        relationship: How the contact relates to this application.
        note: Optional note about the link (``None`` clears it).
        now: Current time.

    Returns:
        The link, whether it was created, and the timeline event (None when the link
        already had this relationship and note).

    Raises:
        ContactNotFoundError: If another request deleted the contact meanwhile.
        sqlalchemy.exc.IntegrityError: When flushed, if another request changed the
            application (or linked the same contact) meanwhile.
    """

    revision = await begin_application_write(session, application)
    link = await get_link(session, application.id, contact.id)
    created = link is None
    if link is None:
        link = ApplicationContact(
            application_id=application.id,
            contact_id=contact.id,
            relationship=relationship.value,
            note=note,
            created_at=now,
            updated_at=now,
        )
        session.add(link)
        await session.flush()
        # Checked after the INSERT, inside the write: a contact deleted before it is seen
        # here, and a delete after it counts this link (see delete_contact).
        if not await contact_exists(session, contact.id):
            raise ContactNotFoundError(contact.id)
        changes: dict[str, Any] = {
            "contact_id": contact.id,
            "name": contact.name,
            "relationship": relationship.value,
        }
        if note is not None:
            changes["note"] = note
        event_type = ApplicationEventType.CONTACT_LINKED
    else:
        changes = {"contact_id": contact.id, "name": contact.name}
        if link.relationship != relationship.value:
            changes["relationship"] = {"from": link.relationship, "to": relationship.value}
            link.relationship = relationship.value
        if link.note != note:
            changes["note"] = {"from": link.note, "to": note}
            link.note = note
        if len(changes) == 2:
            return link, False, None
        link.updated_at = now
        event_type = ApplicationEventType.CONTACT_UPDATED
    event = await record_application_event(
        session, application, event_type, sequence=revision + 1, now=now, changes=changes
    )
    return link, created, event


async def unlink_contact(
    session: AsyncSession,
    application: Application,
    contact: Contact,
    *,
    now: datetime,
) -> ApplicationEvent:
    """Remove a contact's link to an application and record ``contact_unlinked``.

    The contact stays in the contacts book (and on any interview it is listed on).

    Raises:
        LinkNotFoundError: If the contact is not linked (another request may have just
            unlinked it).
        sqlalchemy.exc.IntegrityError: When flushed, if another request changed the
            application meanwhile.
    """

    revision = await begin_application_write(session, application)
    link = await get_link(session, application.id, contact.id)
    if link is None:
        raise LinkNotFoundError(contact.id)
    changes: dict[str, Any] = {
        "contact_id": contact.id,
        "name": contact.name,
        "relationship": link.relationship,
    }
    if link.note is not None:
        changes["note"] = link.note
    # A Core DELETE (no stale-row error): if another request unlinked it meanwhile, its
    # timeline event takes this sequence and the event below fails instead.
    await session.execute(delete(ApplicationContact).where(ApplicationContact.id == link.id))
    session.expunge(link)
    return await record_application_event(
        session,
        application,
        ApplicationEventType.CONTACT_UNLINKED,
        sequence=revision + 1,
        now=now,
        changes=changes,
    )
