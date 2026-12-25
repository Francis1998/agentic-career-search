"""Saved search routes: named job filters and "what is new since I last looked".

Reading (``GET /saved-searches``, ``GET /saved-searches/{id}/new``, the Atom feed) never marks
anything as seen; only ``POST /saved-searches/{id}/seen`` does, for exactly the jobs it lists.
"""

import logging
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response, status
from fastapi.exceptions import RequestValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from autoapply_agent.api.deps import get_session, get_settings
from autoapply_agent.api.routes_jobs import ATOM_MEDIA_TYPE
from autoapply_agent.core.config import Settings
from autoapply_agent.core.time import utc_now
from autoapply_agent.db.models import SQLITE_MAX_INTEGER, Job, SavedSearch
from autoapply_agent.schemas.saved_searches import (
    NewMatchesRead,
    SavedSearchCreate,
    SavedSearchRead,
    SavedSearchUpdate,
    SeenRead,
    SeenRequest,
)
from autoapply_agent.services.job_export import render_atom_feed
from autoapply_agent.services.job_search import search_jobs
from autoapply_agent.services.saved_searches import (
    MAX_SAVED_SEARCHES,
    MAX_SEEN_JOB_IDS,
    NewMatchCursor,
    SavedSearchLimitError,
    SavedSearchNotFoundError,
    acknowledge_jobs,
    create_saved_search,
    delete_saved_search,
    find_matches,
    get_saved_search,
    list_new_matches,
    list_saved_searches,
    search_filters,
    update_saved_search,
)

router = APIRouter(prefix="/saved-searches", tags=["saved-searches"])
logger = logging.getLogger(__name__)

SearchId = Annotated[int, Path(ge=1, le=SQLITE_MAX_INTEGER)]
_NOT_FOUND: dict[int | str, dict[str, Any]] = {404: {"description": "Saved search not found"}}
_NAME_TAKEN = "saved search with this name already exists"


def _not_found() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="saved search not found")


async def _load(session: AsyncSession, search_id: int) -> SavedSearch:
    """Load a saved search or raise a 404."""

    try:
        return await get_saved_search(session, search_id)
    except SavedSearchNotFoundError as exc:
        raise _not_found() from exc


async def _read(session: AsyncSession, search: SavedSearch) -> SavedSearchRead:
    """The response for one saved search, with its current counts."""

    [matches] = await find_matches(session, [search], now=utc_now())
    return SavedSearchRead.from_record(search, matches)


@router.post(
    "",
    response_model=SavedSearchRead,
    status_code=status.HTTP_201_CREATED,
    responses={409: {"description": "The name is taken, or too many saved searches"}},
)
async def create_search(
    request: Request,
    response: Response,
    payload: SavedSearchCreate,
    session: AsyncSession = Depends(get_session),
) -> SavedSearchRead:
    """Save a named set of ``GET /jobs`` filters.

    Every current match starts as new unless ``mark_existing_seen`` is true.

    Args:
        request: Incoming request (``Location`` URL).
        response: Outgoing response.
        payload: Name and filters.
        session: Request-scoped async session.

    Returns:
        The saved search with its counts.
    """

    try:
        search = await create_saved_search(
            session,
            name=payload.name,
            filters=payload.filters.to_stored(),
            mark_existing_seen=payload.mark_existing_seen,
            now=utc_now(),
        )
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_NAME_TAKEN) from exc
    except SavedSearchLimitError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"at most {MAX_SAVED_SEARCHES} saved searches; delete one first",
        ) from exc
    logger.info("saved_search_created saved_search_id=%d", search.id)
    response.headers["Location"] = str(request.url_for("get_search", search_id=search.id))
    return await _read(session, search)


@router.get("", response_model=list[SavedSearchRead])
async def list_searches(
    response: Response,
    limit: int = Query(default=50, ge=1, le=MAX_SAVED_SEARCHES),
    offset: int = Query(default=0, ge=0, le=SQLITE_MAX_INTEGER),
    session: AsyncSession = Depends(get_session),
) -> list[SavedSearchRead]:
    """Overview: saved searches with how many postings match and how many are new.

    Oldest first, by id, so renaming or acknowledging never moves a search to another page.
    The number of saved searches is in the ``X-Total-Count`` header.

    Args:
        response: Outgoing response (receives ``X-Total-Count``).
        limit: Page size.
        offset: Saved searches to skip.
        session: Request-scoped async session.

    Returns:
        One page of saved searches.
    """

    total, searches = await list_saved_searches(session, limit=limit, offset=offset)
    response.headers["X-Total-Count"] = str(total)
    evaluated = await find_matches(session, searches, now=utc_now())
    return [
        SavedSearchRead.from_record(search, matches)
        for search, matches in zip(searches, evaluated, strict=True)
    ]


@router.get("/{search_id}", response_model=SavedSearchRead, responses=_NOT_FOUND)
async def get_search(
    search_id: SearchId, session: AsyncSession = Depends(get_session)
) -> SavedSearchRead:
    """Get one saved search with its counts.

    Args:
        search_id: Saved search identifier.
        session: Request-scoped async session.

    Returns:
        The saved search.
    """

    return await _read(session, await _load(session, search_id))


@router.patch(
    "/{search_id}",
    response_model=SavedSearchRead,
    responses={**_NOT_FOUND, 409: {"description": "The name is taken"}},
)
async def update_search(
    search_id: SearchId,
    payload: SavedSearchUpdate,
    session: AsyncSession = Depends(get_session),
) -> SavedSearchRead:
    """Rename a saved search or replace its filters.

    Acknowledged jobs stay acknowledged. A job that only matches the new filters is new,
    however old it is, because it was never shown for this search.

    Args:
        search_id: Saved search identifier.
        payload: Fields to change; ``filters`` replaces the whole set.
        session: Request-scoped async session.

    Returns:
        The updated saved search.
    """

    try:
        await update_saved_search(session, search_id, payload.to_changes(), now=utc_now())
        await session.commit()
    except SavedSearchNotFoundError as exc:
        raise _not_found() from exc
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_NAME_TAKEN) from exc
    return await _read(session, await _load(session, search_id))


@router.delete("/{search_id}", status_code=status.HTTP_204_NO_CONTENT, responses=_NOT_FOUND)
async def delete_search(
    search_id: SearchId, session: AsyncSession = Depends(get_session)
) -> Response:
    """Delete a saved search and its acknowledgements; jobs stay.

    Args:
        search_id: Saved search identifier.
        session: Request-scoped async session.

    Returns:
        Empty ``204`` response.
    """

    try:
        await delete_saved_search(session, search_id)
    except SavedSearchNotFoundError as exc:
        raise _not_found() from exc
    await session.commit()
    logger.info("saved_search_deleted saved_search_id=%d", search_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{search_id}/new", response_model=NewMatchesRead, responses=_NOT_FOUND)
async def get_new_matches(
    search_id: SearchId,
    limit: int = Query(default=50, ge=1, le=MAX_SEEN_JOB_IDS),
    cursor: str | None = Query(
        default=None, max_length=64, description="next_cursor of the previous page."
    ),
    session: AsyncSession = Depends(get_session),
) -> NewMatchesRead:
    """List the postings that match and were not acknowledged yet, newest first.

    Reading marks nothing: repeat the request and the same jobs come back until they are
    sent to ``POST /saved-searches/{id}/seen``.

    Args:
        search_id: Saved search identifier.
        limit: Page size.
        cursor: Page token.
        session: Request-scoped async session.

    Returns:
        One page of new matches with the ids to acknowledge.
    """

    position = None
    if cursor is not None:
        try:
            position = NewMatchCursor.decode(cursor)
        except ValueError as exc:
            raise RequestValidationError(
                [
                    {
                        "type": "cursor_invalid",
                        "loc": ("query", "cursor"),
                        "msg": "Not a next_cursor value of this endpoint",
                        "input": cursor,
                    }
                ]
            ) from exc
    search = await _load(session, search_id)
    page = await list_new_matches(session, search, limit=limit, cursor=position, now=utc_now())
    return NewMatchesRead.from_page(search, page)


@router.post("/{search_id}/seen", response_model=SeenRead, responses=_NOT_FOUND)
async def mark_seen(
    search_id: SearchId, payload: SeenRequest, session: AsyncSession = Depends(get_session)
) -> SeenRead:
    """Acknowledge the jobs you were shown, so they stop being new for this search.

    Send the ``job_ids`` of a ``GET /saved-searches/{id}/new`` page. Only these jobs (and the
    other captures of the same postings) are marked. Repeating a call changes nothing, and
    concurrent calls add up. Other saved searches are not affected.

    Args:
        search_id: Saved search identifier.
        payload: Ids of the jobs shown.
        session: Request-scoped async session.

    Returns:
        How many were recorded now, earlier, or do not exist.
    """

    try:
        result = await acknowledge_jobs(session, search_id, payload.job_ids, now=utc_now())
    except SavedSearchNotFoundError as exc:
        raise _not_found() from exc
    await session.commit()
    return SeenRead.from_result(search_id, result)


@router.get(
    "/{search_id}/feed.atom",
    response_class=Response,
    responses={
        200: {"description": "Atom 1.0 feed.", "content": {"application/atom+xml": {}}},
        **_NOT_FOUND,
    },
)
async def search_feed(
    request: Request,
    search_id: SearchId,
    limit: int = Query(default=50, ge=1, le=200),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    """Publish the newest postings of a saved search as an Atom 1.0 feed.

    Entries are the ones ``GET /jobs/feed.atom`` has for the same filters, with the same ids.
    Acknowledged postings stay in the feed: a feed reader keeps its own read state. The feed
    URL and id survive renaming and editing the filters.

    Args:
        request: Incoming request (self link, feed id and fallback entry links).
        search_id: Saved search identifier.
        limit: Maximum number of entries.
        session: Request-scoped async session.
        settings: Application settings (feed title).

    Returns:
        ``application/atom+xml`` response.
    """

    search = await _load(session, search_id)
    now = utc_now()
    page = await search_jobs(session, search_filters(search, now=now), limit=limit)
    canonical_url = str(request.url.replace(query="", fragment=""))

    def fallback_link(job: Job) -> str:
        return str(request.url_for("get_job", job_id=job.id))

    document = render_atom_feed(
        [(job, page.postings[job.id]) for job in page.items],
        feed_id=f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_URL, canonical_url)}",
        title=f"{settings.app_name}: {search.name}",
        self_url=str(request.url),
        fallback_link=fallback_link,
        generated_at=now,
    )
    return Response(content=document, media_type=ATOM_MEDIA_TYPE)
