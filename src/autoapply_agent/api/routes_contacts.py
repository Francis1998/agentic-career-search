"""Contacts book routes: people linked to tracked applications.

``/contacts`` keeps the people of a job search (recruiters, hiring managers,
interviewers, referrers); ``/applications/{id}/contacts`` links them to tracked
applications with a relationship, recording ``contact_linked`` / ``contact_updated`` /
``contact_unlinked`` in the application's timeline. Local bookkeeping only: no route
sends a message or contacts anyone.
"""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response, status
from pydantic_core import PydanticCustomError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.exc import StaleDataError

from autoapply_agent.api.deps import Clock, get_clock, get_session
from autoapply_agent.api.tracker_common import (
    APPLICATION_NOT_FOUND,
    WRITE_CONFLICT,
    commit_or_conflict,
    invalid,
    load_application,
)
from autoapply_agent.db.models import SQLITE_MAX_INTEGER, Contact, ContactRelationship
from autoapply_agent.schemas.contacts import (
    ApplicationContactRead,
    ContactCreate,
    ContactLinkRequest,
    ContactRead,
    ContactUpdate,
)
from autoapply_agent.schemas.validators import tag_list
from autoapply_agent.services.contacts import (
    ContactFilters,
    ContactInUseError,
    ContactNotFoundError,
    ContactSort,
    LinkNotFoundError,
    application_contacts,
    contact_links,
    create_contact,
    delete_contact,
    interviews_with,
    link_contact,
    list_contacts,
    unlink_contact,
    update_contact,
)

router = APIRouter(tags=["contacts"])
logger = logging.getLogger(__name__)

ContactId = Annotated[int, Path(ge=1, le=SQLITE_MAX_INTEGER)]
ApplicationId = Annotated[int, Path(ge=1, le=SQLITE_MAX_INTEGER)]
_CONTACT_NOT_FOUND: dict[int | str, dict[str, object]] = {404: {"description": "Contact not found"}}


def get_contact_filters(
    q: str | None = Query(
        default=None,
        max_length=200,
        description="Space-separated terms; each must match the name, title, company, "
        "e-mail or notes.",
    ),
    company: str | None = Query(
        default=None, max_length=256, description="Case-insensitive company substring."
    ),
    tag: str | None = Query(default=None, max_length=40, description="Only this tag."),
    application_id: int | None = Query(
        default=None, ge=1, le=SQLITE_MAX_INTEGER, description="Only contacts linked to it."
    ),
    relationship: ContactRelationship | None = Query(
        default=None, description="Only contacts linked with this relationship."
    ),
    sort: ContactSort = Query(
        default=ContactSort.NAME,
        description="name (A-Z), updated or created (newest first).",
    ),
) -> ContactFilters:
    """Parse the ``GET /contacts`` filters (``tag`` is normalized like stored tags)."""

    normalized: str | None = None
    if tag is not None:
        try:
            tags = tag_list([tag])
        except PydanticCustomError as exc:
            invalid(("query", "tag"), exc.type, exc.message(), tag)
        normalized = tags[0] if tags else None
    return ContactFilters(
        q=q,
        company=company,
        tag=normalized,
        application_id=application_id,
        relationship=relationship,
        sort=sort,
    )


async def _load_contact(session: AsyncSession, contact_id: int) -> Contact:
    """Load a contact or raise a ``404``."""

    contact = await session.get(Contact, contact_id)
    if contact is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="contact not found")
    return contact


async def _views(session: AsyncSession, contacts: list[Contact]) -> list[ContactRead]:
    """Contact views with their links and interviews (two queries for the whole list)."""

    ids = [contact.id for contact in contacts]
    links = await contact_links(session, ids)
    interviews = await interviews_with(session, ids)
    return [
        ContactRead.from_records(contact, links.get(contact.id, []), interviews.get(contact.id, []))
        for contact in contacts
    ]


@router.post("/contacts", response_model=ContactRead, status_code=status.HTTP_201_CREATED)
async def create_contact_entry(
    request: Request,
    response: Response,
    payload: ContactCreate,
    session: AsyncSession = Depends(get_session),
    clock: Clock = Depends(get_clock),
) -> ContactRead:
    """Add a person to the contacts book.

    Args:
        request: Incoming request (``Location`` URL).
        response: Outgoing response (``Location`` header).
        payload: The contact's fields.
        session: Request-scoped async session.
        clock: Time source.

    Returns:
        The new contact.
    """

    contact = create_contact(session, payload.values(), now=clock())
    await session.commit()
    logger.info("contact_created contact_id=%d", contact.id)
    response.headers["Location"] = str(request.url_for("get_contact", contact_id=contact.id))
    return (await _views(session, [contact]))[0]


@router.get("/contacts", response_model=list[ContactRead])
async def list_contact_entries(
    response: Response,
    filters: ContactFilters = Depends(get_contact_filters),
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0, le=SQLITE_MAX_INTEGER),
    session: AsyncSession = Depends(get_session),
) -> list[ContactRead]:
    """List contacts with filters and paging (total in ``X-Total-Count``).

    Args:
        response: Outgoing response (receives ``X-Total-Count``).
        filters: Parsed filters and sort.
        limit: Max contacts to return.
        offset: Number of matches to skip.
        session: Request-scoped async session.

    Returns:
        One page of contacts with their linked applications and interviews.
    """

    page = await list_contacts(session, filters, limit=limit, offset=offset)
    response.headers["X-Total-Count"] = str(page.total)
    return await _views(session, page.items)


@router.get("/contacts/{contact_id}", response_model=ContactRead, responses=_CONTACT_NOT_FOUND)
async def get_contact(
    contact_id: ContactId, session: AsyncSession = Depends(get_session)
) -> ContactRead:
    """Get one contact with notes, linked applications and interviews.

    Args:
        contact_id: Contact identifier.
        session: Request-scoped async session.

    Returns:
        The contact.
    """

    return (await _views(session, [await _load_contact(session, contact_id)]))[0]


@router.patch(
    "/contacts/{contact_id}",
    response_model=ContactRead,
    responses=_CONTACT_NOT_FOUND,
)
async def update_contact_entry(
    contact_id: ContactId,
    payload: ContactUpdate,
    session: AsyncSession = Depends(get_session),
    clock: Clock = Depends(get_clock),
) -> ContactRead:
    """Change a contact: omitted fields are kept, ``null`` clears (``name`` excepted).

    Args:
        contact_id: Contact identifier.
        payload: Fields to change.
        session: Request-scoped async session.
        clock: Time source.

    Returns:
        The updated contact.
    """

    contact = await _load_contact(session, contact_id)
    try:
        changed = update_contact(contact, payload.values(), now=clock())
        await session.commit()
    except StaleDataError:
        # The UPDATE matched no row: another request deleted the contact meanwhile.
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="contact not found"
        ) from None
    if changed:
        logger.info("contact_updated contact_id=%d", contact.id)
    return (await _views(session, [contact]))[0]


@router.delete(
    "/contacts/{contact_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    responses={
        **_CONTACT_NOT_FOUND,
        409: {"description": "Still linked to an application or listed as an interviewer"},
    },
)
async def delete_contact_entry(
    contact_id: ContactId, session: AsyncSession = Depends(get_session)
) -> Response:
    """Delete a contact that is no longer linked to any application or interview.

    Args:
        contact_id: Contact identifier.
        session: Request-scoped async session.

    Returns:
        An empty ``204`` response.
    """

    contact = await _load_contact(session, contact_id)
    try:
        async with commit_or_conflict(session):
            await delete_contact(session, contact)
    except ContactInUseError as exc:
        await session.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from None
    logger.info("contact_deleted contact_id=%d", contact_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/applications/{application_id}/contacts",
    response_model=list[ApplicationContactRead],
    responses=APPLICATION_NOT_FOUND,
)
async def list_application_contacts(
    application_id: ApplicationId, session: AsyncSession = Depends(get_session)
) -> list[ApplicationContactRead]:
    """Contacts linked to an application with their relationship, oldest link first.

    Args:
        application_id: Application identifier.
        session: Request-scoped async session.

    Returns:
        The application's contacts.
    """

    await load_application(session, application_id)
    rows = await application_contacts(session, application_id)
    return [ApplicationContactRead.from_records(link, contact) for link, contact in rows]


@router.put(
    "/applications/{application_id}/contacts/{contact_id}",
    response_model=ApplicationContactRead,
    responses={
        201: {"description": "Linked"},
        404: {"description": "Application or contact not found"},
        **WRITE_CONFLICT,
    },
)
async def link_application_contact(
    application_id: ApplicationId,
    contact_id: ContactId,
    payload: ContactLinkRequest,
    response: Response,
    session: AsyncSession = Depends(get_session),
    clock: Clock = Depends(get_clock),
) -> ApplicationContactRead:
    """Link a contact to an application, or change the link's relationship or note.

    Idempotent: ``201`` when the link is created, ``200`` when it existed (repeating the
    same relationship and note records nothing).

    Args:
        application_id: Application identifier.
        contact_id: Contact identifier.
        payload: Relationship and optional note.
        response: Outgoing response (status code).
        session: Request-scoped async session.
        clock: Time source.

    Returns:
        The link.
    """

    application, _ = await load_application(session, application_id)
    contact = await _load_contact(session, contact_id)
    try:
        async with commit_or_conflict(session):
            link, created, event = await link_contact(
                session,
                application,
                contact,
                payload.relationship,
                note=payload.note,
                now=clock(),
            )
    except ContactNotFoundError:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="contact not found"
        ) from None
    if event is not None:
        logger.info(
            "application_updated application_id=%d event=%s sequence=%d",
            application.id,
            event.event_type,
            event.sequence,
        )
    response.status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
    return ApplicationContactRead.from_records(link, contact)


@router.delete(
    "/applications/{application_id}/contacts/{contact_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    responses={
        404: {"description": "Application not found or contact not linked"},
        **WRITE_CONFLICT,
    },
)
async def unlink_application_contact(
    application_id: ApplicationId,
    contact_id: ContactId,
    session: AsyncSession = Depends(get_session),
    clock: Clock = Depends(get_clock),
) -> Response:
    """Unlink a contact from an application (the contact stays in the book).

    Args:
        application_id: Application identifier.
        contact_id: Contact identifier.
        session: Request-scoped async session.
        clock: Time source.

    Returns:
        An empty ``204`` response.
    """

    application, _ = await load_application(session, application_id)
    contact = await session.get(Contact, contact_id)
    not_linked = HTTPException(
        status_code=status.HTTP_404_NOT_FOUND, detail="contact is not linked to this application"
    )
    if contact is None:
        raise not_linked
    try:
        async with commit_or_conflict(session):
            event = await unlink_contact(session, application, contact, now=clock())
    except LinkNotFoundError:
        await session.rollback()
        raise not_linked from None
    logger.info(
        "application_updated application_id=%d event=%s sequence=%d",
        application.id,
        event.event_type,
        event.sequence,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
