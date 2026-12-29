"""Saved searches: named ``GET /jobs`` filters plus what was acknowledged for each.

The filters mean what they mean for ``GET /jobs``: both use
:func:`~autoapply_agent.services.job_search.resolve_filters` and
:func:`~autoapply_agent.services.job_search.build_conditions`.

What was acknowledged is remembered as a :func:`seen_key`, a digest of the title, company and
location the user was shown. A job is hidden only if exactly that key was acknowledged for this
search, so nothing that happens to other rows can hide it:

* there is no "seen up to here" position that a late commit or a back-dated capture could fall
  behind;
* no row id is stored, so deleting a copy changes nothing and a reused id inherits nothing;
* postings are not linked through a shared URL, so a capture that mixes two of them cannot pass
  the state of one on to the other.

When it is unclear whether two captures are the same job, their keys differ and the job is
shown again.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import DateTime, case, delete, func, literal, select, update
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.ext.asyncio import AsyncSession

from autoapply_agent.db.models import Job, SavedSearch, SavedSearchSeen
from autoapply_agent.services.job_search import (
    JobSearchFilters,
    as_utc,
    build_conditions,
    resolve_filters,
)

# "Booking.com" fits too: its jobs are then told apart by URL, which is the safe side.
_HOST = re.compile(r"\S+\.\S+")

MAX_SAVED_SEARCHES = 100
_CREATE_LOCK_ID = 0x5361_7665  # PostgreSQL advisory lock of this app's saved searches.
MAX_SEEN_KEYS = 500
"""Largest page of new matches, and most keys one acknowledgement takes."""

SEEN_KEY_CHARS = 32
SEEN_KEY_PATTERN = f"^[0-9a-f]{{{SEEN_KEY_CHARS}}}$"


class SavedSearchNotFoundError(LookupError):
    """No saved search has this id."""


class SavedSearchLimitError(Exception):
    """The installation already keeps :data:`MAX_SAVED_SEARCHES` saved searches."""


def _plain(text: str | None) -> str:
    """Ignore case, spacing and Unicode compatibility forms, and nothing else."""

    folded = unicodedata.normalize("NFKC", text or "").casefold()
    return " ".join(unicodedata.normalize("NFKC", folded).split())


def seen_key(*, title: str, company: str | None, location: str | None, url: str) -> str:
    """Identify what the user is shown: the job's title, company and location.

    Stricter than :func:`~autoapply_agent.services.job_search.posting_key`: symbols, flags and
    legal suffixes count, because a job shown twice is better than a job that stays hidden
    (``C++`` and ``C#``, "Co-op Bank" and "OP Bank").

    The URL is part of the key when the other three are too little to recognize a job by: one
    is missing, or the company is only a web host. Most adapters store the host of the board,
    so all employers on ``jobs.ashbyhq.com`` have the same "company".

    Keys are stored, so a change to the rules shows every acknowledged job once more.

    Args:
        title: Job title.
        company: Company name, possibly missing.
        location: Job location, possibly missing.
        url: Job URL.

    Returns:
        :data:`SEEN_KEY_CHARS` lowercase hexadecimal characters.
    """

    identity = [_plain(title), _plain(company), _plain(location)]
    if not all(identity) or identity[1] == "unknown" or _HOST.fullmatch(identity[1]):
        identity.append(url.strip())
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()[:SEEN_KEY_CHARS]


@dataclass(slots=True, frozen=True)
class Match:
    """One distinct job that matches a saved search.

    Attributes:
        seen_key: Its :func:`seen_key`.
        job_id: The first matching capture, which is the one to show.
        first_seen: UTC time of the first capture with this key, whether it matches or not.
    """

    seen_key: str
    job_id: int
    first_seen: datetime


@dataclass(slots=True, frozen=True)
class SearchMatches:
    """What one saved search matches right now, newest first.

    Attributes:
        matching: Every distinct job that matches the filters.
        new: Those that were not acknowledged.
    """

    matching: list[Match]
    new: list[Match]


@dataclass(slots=True, frozen=True)
class NewMatchesPage:
    """The newest new matches.

    Attributes:
        match_count: Distinct jobs matching the filters.
        new_count: New ones among them, including those beyond the limit.
        items: Jobs to show with their match, newest first.
    """

    match_count: int
    new_count: int
    items: list[tuple[Job, Match]]


@dataclass(slots=True, frozen=True)
class SeenResult:
    """Outcome of one acknowledgement.

    Attributes:
        acknowledged: Keys recorded by this call.
        already_acknowledged: Keys an earlier call had recorded.
        not_matching: Requested keys of no job that matches the search; not recorded.
        last_seen_at: Time of the latest acknowledgement of this search.
    """

    acknowledged: int
    already_acknowledged: int
    not_matching: list[str]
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

    # Creations run one after another, so the limit is exact. SQLite serializes writers itself,
    # from the insert on, which is why the count comes after it.
    if session.get_bind().dialect.name == "postgresql":
        await session.execute(select(func.pg_advisory_xact_lock(_CREATE_LOCK_ID)))
    search = SavedSearch(name=name, filters=filters, created_at=now, updated_at=now)
    session.add(search)
    await session.flush()
    if (await session.scalar(select(func.count()).select_from(SavedSearch)) or 0) > (
        MAX_SAVED_SEARCHES
    ):
        raise SavedSearchLimitError
    if mark_existing_seen:
        matches = await find_matches(session, search, now=now)
        await _record_seen(session, search.id, [match.seen_key for match in matches.new], now=now)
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


async def iter_matches(
    session: AsyncSession, searches: Sequence[SavedSearch], *, now: datetime
) -> AsyncIterator[tuple[SavedSearch, SearchMatches]]:
    """Evaluate saved searches against every stored job, without writing anything.

    One search at a time, so an overview can count the matches of one and drop them before the
    next. The stored jobs are read once for all of them.

    Args:
        session: Active async DB session.
        searches: Saved searches to evaluate.
        now: Reference time of ``hours_old``.

    Yields:
        Each search with its matches, in the order of ``searches``.
    """

    if not searches:
        return
    said = (Job.title, Job.company, Job.location, Job.url)
    keys: dict[tuple[str, str | None, str | None, str], str] = {}
    first_seen: dict[str, datetime] = {}
    captures = await session.execute(
        select(*said, Job.created_at).order_by(Job.created_at.asc(), Job.id.asc())
    )
    for title, company, location, url, created_at in captures:
        text = (title, company, location, url)
        if text not in keys:
            keys[text] = seen_key(title=title, company=company, location=location, url=url)
        first_seen.setdefault(keys[text], as_utc(created_at))

    for search in searches:
        acknowledged = set(
            await session.scalars(
                select(SavedSearchSeen.seen_key).where(SavedSearchSeen.saved_search_id == search.id)
            )
        )
        # The key comes from the row that passed the filters, not from an earlier read of the
        # same id: the row can change in between, and a key of a job that does not match must
        # never be acknowledged.
        rows = await session.execute(
            select(Job.id, *said, Job.created_at)
            .where(*build_conditions(search_filters(search, now=now)))
            .order_by(Job.created_at.asc(), Job.id.asc())
        )
        matches: dict[str, Match] = {}
        for job_id, title, company, location, url, created_at in rows:
            key = keys.get((title, company, location, url)) or seen_key(
                title=title, company=company, location=location, url=url
            )
            if key not in matches:
                matches[key] = Match(key, job_id, first_seen.get(key, as_utc(created_at)))
        matching = sorted(
            matches.values(), key=lambda match: (match.first_seen, match.job_id), reverse=True
        )
        new = [match for match in matching if match.seen_key not in acknowledged]
        yield search, SearchMatches(matching, new)


async def find_matches(
    session: AsyncSession, search: SavedSearch, *, now: datetime
) -> SearchMatches:
    """Evaluate one saved search, see :func:`iter_matches`."""

    [(_, matches)] = [item async for item in iter_matches(session, [search], now=now)]
    return matches


async def load_matches(
    session: AsyncSession, search: SavedSearch, matches: Sequence[Match], *, now: datetime
) -> list[tuple[Job, Match]]:
    """Load the job of each match, in the same order.

    A row that was edited or replaced since the matches were found (SQLite reuses ids) is left
    out until the next read if it does not match any more or has another key. With the old key,
    acknowledging it would hide a job that was not shown.
    """

    rows = await session.scalars(
        select(Job).where(
            Job.id.in_([match.job_id for match in matches]),
            *build_conditions(search_filters(search, now=now)),
        )
    )
    jobs = {
        seen_key(title=job.title, company=job.company, location=job.location, url=job.url): job
        for job in rows
    }
    return [(jobs[match.seen_key], match) for match in matches if match.seen_key in jobs]


async def list_new_matches(
    session: AsyncSession, search: SavedSearch, *, limit: int, now: datetime
) -> NewMatchesPage:
    """Return the newest matches that were not acknowledged. Reading never acknowledges.

    There is no page token: acknowledged jobs leave the list, so the next call returns the
    ones after them, and a position that later captures could shift is never needed.

    Args:
        session: Active async DB session.
        search: Saved search to evaluate.
        limit: Maximum number of jobs.
        now: Reference time of ``hours_old``.

    Returns:
        The jobs with the counts over all matches.
    """

    matches = await find_matches(session, search, now=now)
    return NewMatchesPage(
        match_count=len(matches.matching),
        new_count=len(matches.new),
        items=await load_matches(session, search, matches.new[:limit], now=now),
    )


async def acknowledge(
    session: AsyncSession, search_id: int, seen_keys: Sequence[str], *, now: datetime
) -> SeenResult:
    """Record that the user has seen the jobs with these keys (the caller commits).

    Idempotent. A key is recorded only while a job that matches the search has it, so a key
    from another search, or of a job that is gone, cannot hide anything later.

    Args:
        session: Active async DB session.
        search_id: Saved search.
        seen_keys: Keys of the jobs the user was shown.
        now: Acknowledgement instant.

    Returns:
        How many keys were recorded now or earlier, and which ones do not match.

    Raises:
        SavedSearchNotFoundError: If there is no saved search with this id.
    """

    # First statement of the transaction: it locks the search (SQLite: the database), so
    # concurrent acknowledgements, edits and a deletion of the search run one after another.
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

    requested = list(dict.fromkeys(seen_keys))
    already = set(
        await session.scalars(
            select(SavedSearchSeen.seen_key).where(
                SavedSearchSeen.saved_search_id == search_id,
                SavedSearchSeen.seen_key.in_(requested),
            )
        )
    )
    missing = [key for key in requested if key not in already]
    matching: set[str] = set()
    if missing:
        search = await get_saved_search(session, search_id)
        matches = await find_matches(session, search, now=now)
        matching = {match.seen_key for match in matches.matching}
    recorded = [key for key in missing if key in matching]
    acknowledged = await _record_seen(session, search_id, recorded, now=now)
    return SeenResult(
        acknowledged=acknowledged,
        already_acknowledged=len(already) + len(recorded) - acknowledged,
        not_matching=[key for key in missing if key not in matching],
        last_seen_at=as_utc(last_seen_at),
    )


async def _record_seen(
    session: AsyncSession, search_id: int, seen_keys: Sequence[str], *, now: datetime
) -> int:
    """Store keys, skip those a concurrent request stored first, and count the stored ones."""

    postgres = session.get_bind().dialect.name == "postgresql"
    stored = 0
    for start in range(0, len(seen_keys), MAX_SEEN_KEYS):
        rows = [
            {"saved_search_id": search_id, "seen_key": key, "seen_at": now}
            for key in seen_keys[start : start + MAX_SEEN_KEYS]
        ]
        insert = postgresql.insert(SavedSearchSeen) if postgres else sqlite.insert(SavedSearchSeen)
        inserted = await session.scalars(
            insert.values(rows).on_conflict_do_nothing().returning(SavedSearchSeen.seen_key)
        )
        stored += len(inserted.all())
    return stored
