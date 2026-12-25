"""Saved searches: named ``GET /jobs`` filters plus the jobs acknowledged for each.

A saved search matches exactly what ``GET /jobs?<filters>&dedupe=true`` returns: the same
:func:`~autoapply_agent.services.job_search.resolve_filters` and
:func:`~autoapply_agent.services.job_search.build_conditions` decide which jobs match, and the
same :class:`~autoapply_agent.services.job_search.PostingIndex` groups the captures of one
posting. "New" means that no capture of the posting has been acknowledged for this search.

Acknowledgements are stored per job instead of as one "seen up to here" marker, because no
single position is safe:

* a job can be committed after another one with a later timestamp or id, so it would land
  behind a marker that has already moved;
* a posting first captured last week can start to match today (a later capture states pay,
  or the filters were widened), and its first-seen position is behind the marker too.

A set of acknowledged jobs only grows, so two clients can acknowledge in any order without
undoing each other or covering a job neither of them was shown.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import DateTime, case, delete, func, literal, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from autoapply_agent.db.models import Job, SavedSearch, SavedSearchSeen
from autoapply_agent.services.job_search import (
    JobSearchFilters,
    PostingIdentity,
    PostingIndex,
    as_utc,
    build_conditions,
    load_jobs_in_order,
    resolve_filters,
)

MAX_SAVED_SEARCHES = 100
MAX_SEEN_JOB_IDS = 500

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


class SavedSearchNotFoundError(LookupError):
    """No saved search has this id."""


class SavedSearchLimitError(Exception):
    """The installation already keeps :data:`MAX_SAVED_SEARCHES` saved searches."""


@dataclass(slots=True, frozen=True)
class NewMatchCursor:
    """Position of one posting in the newest-first order, as an opaque page token."""

    first_seen: datetime
    job_id: int

    def encode(self) -> str:
        """Return ``<first seen, microseconds since 1970>.<job id>``."""

        return f"{(self.first_seen - _EPOCH) // timedelta(microseconds=1)}.{self.job_id}"

    @classmethod
    def decode(cls, token: str) -> NewMatchCursor:
        """Parse a token made by :meth:`encode`.

        Raises:
            ValueError: If the token is malformed or out of range.
        """

        micros, separator, job_id = token.partition(".")
        if not (separator and micros.isdecimal() and job_id.isdecimal()):
            raise ValueError("malformed cursor")
        try:
            return cls(_EPOCH + timedelta(microseconds=int(micros)), int(job_id))
        except OverflowError as exc:
            raise ValueError("cursor out of range") from exc


@dataclass(slots=True, frozen=True)
class SearchMatches:
    """What one saved search matches right now.

    Attributes:
        match_count: Distinct postings matching the filters.
        new: ``(job id, posting)`` of every matching posting that was not acknowledged,
            newest first; the job is the posting's first matching capture.
    """

    match_count: int
    new: list[tuple[int, PostingIdentity]]


@dataclass(slots=True, frozen=True)
class NewMatchesPage:
    """One page of new matches.

    Attributes:
        match_count: Distinct postings matching the filters.
        new_count: New ones among them, on every page.
        items: Jobs on this page with their posting, newest first.
        next_cursor: Token of the next page, or None on the last one.
    """

    match_count: int
    new_count: int
    items: list[tuple[Job, PostingIdentity]]
    next_cursor: str | None


@dataclass(slots=True, frozen=True)
class SeenResult:
    """Outcome of one acknowledgement.

    Attributes:
        acknowledged: Jobs recorded by this call.
        already_acknowledged: Jobs an earlier call had recorded.
        unknown_job_ids: Requested ids no stored job has.
        last_seen_at: Time of the latest acknowledgement of this search.
    """

    acknowledged: int
    already_acknowledged: int
    unknown_job_ids: list[int]
    last_seen_at: datetime


def search_filters(search: SavedSearch, *, now: datetime) -> JobSearchFilters:
    """The stored parameters as the filters ``GET /jobs?dedupe=true`` would use at ``now``."""

    stored = dict(search.filters)
    created_after = stored.pop("created_after", None)
    return resolve_filters(
        now=now,
        created_after=(
            datetime.fromisoformat(created_after) if isinstance(created_after, str) else None
        ),
        dedupe=True,
        **stored,  # type: ignore[arg-type]
    )


async def get_saved_search(session: AsyncSession, search_id: int) -> SavedSearch:
    """Load one saved search.

    Raises:
        SavedSearchNotFoundError: If there is none with this id.
    """

    search = await session.get(SavedSearch, search_id, populate_existing=True)
    if search is None:
        raise SavedSearchNotFoundError(search_id)
    return search


async def list_saved_searches(
    session: AsyncSession, *, limit: int, offset: int = 0
) -> tuple[int, list[SavedSearch]]:
    """Return the number of saved searches and one page of them, oldest first.

    Ordered by id, which never changes: renaming or acknowledging does not move a search
    to another page.
    """

    total = await session.scalar(select(func.count()).select_from(SavedSearch))
    page = await session.scalars(
        select(SavedSearch).order_by(SavedSearch.id.asc()).offset(offset).limit(limit)
    )
    return int(total or 0), list(page)


async def create_saved_search(
    session: AsyncSession,
    *,
    name: str,
    filters: dict[str, object],
    mark_existing_seen: bool,
    now: datetime,
) -> SavedSearch:
    """Save a search (the caller commits).

    Args:
        session: Active async DB session.
        name: Unique name.
        filters: Validated request parameters, JSON-ready.
        mark_existing_seen: Acknowledge everything that matches at this moment, so only
            later matches count as new.
        now: Creation instant.

    Returns:
        The new saved search.

    Raises:
        SavedSearchLimitError: If :data:`MAX_SAVED_SEARCHES` are saved already.
        sqlalchemy.exc.IntegrityError: If the name is taken.
    """

    search = SavedSearch(name=name, filters=filters, created_at=now, updated_at=now)
    session.add(search)
    await session.flush()
    # Counted after the insert: SQLite then holds the write lock, so the limit is exact.
    if (await session.scalar(select(func.count()).select_from(SavedSearch)) or 0) > (
        MAX_SAVED_SEARCHES
    ):
        raise SavedSearchLimitError
    if mark_existing_seen:
        [matches] = await find_matches(session, [search], now=now)
        job_ids = [job_id for job_id, _ in matches.new]
        for start in range(0, len(job_ids), MAX_SEEN_JOB_IDS):
            await _record_seen(
                session, search.id, job_ids[start : start + MAX_SEEN_JOB_IDS], now=now
            )
        search.last_seen_at = now
        await session.flush()
    return search


async def update_saved_search(
    session: AsyncSession, search_id: int, changes: dict[str, object], *, now: datetime
) -> None:
    """Rename a search or replace its filters; acknowledgements are kept.

    Raises:
        SavedSearchNotFoundError: If there is none with this id.
        sqlalchemy.exc.IntegrityError: If the name is taken.
    """

    if not changes:
        await get_saved_search(session, search_id)
        return
    updated = await session.scalar(
        update(SavedSearch)
        .where(SavedSearch.id == search_id)
        .values(**changes, updated_at=now)
        .returning(SavedSearch.id)
    )
    if updated is None:
        raise SavedSearchNotFoundError(search_id)


async def delete_saved_search(session: AsyncSession, search_id: int) -> None:
    """Delete a search and its acknowledgements; jobs are kept.

    Raises:
        SavedSearchNotFoundError: If there is none with this id.
    """

    # Explicit: the app does not turn on SQLite foreign keys, so nothing cascades there.
    await session.execute(
        delete(SavedSearchSeen).where(SavedSearchSeen.saved_search_id == search_id)
    )
    deleted = await session.scalar(
        delete(SavedSearch).where(SavedSearch.id == search_id).returning(SavedSearch.id)
    )
    if deleted is None:
        raise SavedSearchNotFoundError(search_id)


async def find_matches(
    session: AsyncSession, searches: Sequence[SavedSearch], *, now: datetime
) -> list[SearchMatches]:
    """Evaluate saved searches against every stored job, without writing anything.

    Postings are grouped once and shared by all ``searches``. Acknowledgements are read
    first: one that is committed meanwhile makes a job show up once more, never disappear.

    Args:
        session: Active async DB session.
        searches: Saved searches to evaluate.
        now: Reference time of ``hours_old``.

    Returns:
        The matches of each search, in the order of ``searches``.
    """

    if not searches:
        return []
    acknowledged: dict[int, list[tuple[int, datetime]]] = {search.id: [] for search in searches}
    seen_rows = await session.execute(
        select(
            SavedSearchSeen.saved_search_id, SavedSearchSeen.job_id, SavedSearchSeen.seen_at
        ).where(SavedSearchSeen.saved_search_id.in_(acknowledged))
    )
    for search_id, job_id, seen_at in seen_rows:
        acknowledged[search_id].append((job_id, as_utc(seen_at)))

    index = PostingIndex()
    postings: dict[int, PostingIdentity] = {}
    captured_at: dict[int, datetime] = {}
    captures = await session.execute(
        select(Job.id, Job.url, Job.title, Job.company, Job.location, Job.created_at).order_by(
            Job.created_at.asc(), Job.id.asc()
        )
    )
    for job_id, url, title, company, location, created_at in captures:
        postings[job_id] = index.add(
            url=url, title=title, company=company, location=location, created_at=created_at
        )
        captured_at[job_id] = as_utc(created_at)

    results: list[SearchMatches] = []
    for search in searches:
        seen = {
            postings[job_id]
            for job_id, seen_at in acknowledged[search.id]
            if job_id in postings and captured_at[job_id] <= seen_at
        }
        matching_ids = await session.scalars(
            select(Job.id)
            .where(*build_conditions(search_filters(search, now=now)))
            .order_by(Job.created_at.asc(), Job.id.asc())
        )
        representatives: dict[PostingIdentity, int] = {}
        for job_id in matching_ids:
            # A job committed after the captures were read is picked up by the next read.
            if job_id in postings:
                representatives.setdefault(postings[job_id], job_id)
        new = [
            (job_id, posting) for posting, job_id in representatives.items() if posting not in seen
        ]
        new.sort(key=lambda item: (item[1].first_seen, item[0]), reverse=True)
        results.append(SearchMatches(match_count=len(representatives), new=new))
    return results


async def list_new_matches(
    session: AsyncSession,
    search: SavedSearch,
    *,
    limit: int,
    cursor: NewMatchCursor | None = None,
    now: datetime,
) -> NewMatchesPage:
    """Return one page of the postings that match and were not acknowledged, newest first.

    Pages continue from a position, not from an offset, so acknowledging one page before
    asking for the next does not skip anything. Reading never acknowledges.

    Args:
        session: Active async DB session.
        search: Saved search to evaluate.
        limit: Maximum number of jobs.
        cursor: Position after which the page starts; None for the first page.
        now: Reference time of ``hours_old``.

    Returns:
        The page with the counts over all pages.
    """

    [matches] = await find_matches(session, [search], now=now)
    remaining = matches.new
    if cursor is not None:
        position = (cursor.first_seen, cursor.job_id)
        remaining = [item for item in remaining if (item[1].first_seen, item[0]) < position]
    page = remaining[:limit]
    next_cursor = None
    if len(remaining) > limit:
        last_id, last_posting = page[-1]
        next_cursor = NewMatchCursor(last_posting.first_seen, last_id).encode()
    by_id = dict(page)
    jobs = await load_jobs_in_order(session, [job_id for job_id, _ in page])
    return NewMatchesPage(
        match_count=matches.match_count,
        new_count=len(matches.new),
        items=[(job, by_id[job.id]) for job in jobs],
        next_cursor=next_cursor,
    )


async def acknowledge_jobs(
    session: AsyncSession, search_id: int, job_ids: Sequence[int], *, now: datetime
) -> SeenResult:
    """Record that the user has seen these jobs for this search (the caller commits).

    Idempotent. Only the listed jobs are recorded (which covers the other captures of the
    same postings), so a match the client was never shown stays new. Ids that no longer
    exist are reported instead of failing the rest.

    Args:
        session: Active async DB session.
        search_id: Saved search.
        job_ids: Jobs the client was shown.
        now: Acknowledgement instant.

    Returns:
        How many jobs were recorded now, earlier, or not found.

    Raises:
        SavedSearchNotFoundError: If there is no saved search with this id.
    """

    # First statement of the transaction: it locks the search (SQLite: the database), so
    # concurrent acknowledgements and a deletion of the same search run one after another.
    last_seen_at = await session.scalar(
        update(SavedSearch)
        .where(SavedSearch.id == search_id)
        .values(
            last_seen_at=case(
                (SavedSearch.last_seen_at > now, SavedSearch.last_seen_at),
                else_=literal(now, DateTime(timezone=True)),
            )
        )
        .returning(SavedSearch.last_seen_at)
    )
    if last_seen_at is None:
        raise SavedSearchNotFoundError(search_id)

    requested = list(dict.fromkeys(job_ids))
    known, acknowledged = await _record_seen(session, search_id, requested, now=now)
    return SeenResult(
        acknowledged=acknowledged,
        already_acknowledged=len(known) - acknowledged,
        unknown_job_ids=[job_id for job_id in requested if job_id not in known],
        last_seen_at=as_utc(last_seen_at),
    )


async def _record_seen(
    session: AsyncSession, search_id: int, job_ids: Sequence[int], *, now: datetime
) -> tuple[set[int], int]:
    """Store missing acknowledgements; return the ids that exist and how many were stored."""

    jobs = await session.execute(select(Job.id, Job.created_at).where(Job.id.in_(job_ids)))
    captured_at = {job_id: as_utc(created_at) for job_id, created_at in jobs}
    recorded = await session.scalars(
        select(SavedSearchSeen)
        .where(SavedSearchSeen.saved_search_id == search_id, SavedSearchSeen.job_id.in_(job_ids))
        .execution_options(populate_existing=True)
    )
    existing = {row.job_id: row for row in recorded}
    stored = 0
    for job_id, created_at in captured_at.items():
        seen_at = max(now, created_at)
        row = existing.get(job_id)
        if row is None:
            session.add(SavedSearchSeen(saved_search_id=search_id, job_id=job_id, seen_at=seen_at))
        elif as_utc(row.seen_at) < created_at:
            row.seen_at = seen_at  # Left over from a deleted job that had the same id.
        else:
            continue
        stored += 1
    await session.flush()
    return set(captured_at), stored
