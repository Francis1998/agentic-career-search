"""Tell whether postings are still on their board, from complete lists recorded by runs.

Evidence comes from one place only: a :class:`~autoapply_agent.db.models.SourceRead`, the
complete list of a board as the vendor's list endpoint stated it. It proves that a posting was
listed and, in a completed run, that another one was not. Captured jobs prove neither.

A posting is ``gone`` after two lists without it, at least :data:`MISSING_SPAN` apart. A list
counts as later than another only if it was both read and stored later, so overlapping runs and
a clock that is set back prove nothing.
"""

from __future__ import annotations

from bisect import bisect_right
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from itertools import pairwise

from sqlalchemy import and_, func, insert, select
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.ext.asyncio import AsyncSession

from autoapply_agent.adapters.board_api import BoardList
from autoapply_agent.db.models import (
    Application,
    Job,
    ListedPosting,
    PostingSighting,
    Run,
    RunStatus,
    SourceConfig,
    SourceRead,
)
from autoapply_agent.services.application_stages import ApplicationStage
from autoapply_agent.services.job_search import as_utc, posting_key

MISSING_SPAN = timedelta(hours=1)
"""Time between two lists that both lack a posting before it is gone.

One list can be cached or catch a posting being edited, and two quick manual runs are one look.
"""

MAX_EVALUATED = 2_000
"""Postings, or tracked applications, that one request looks at."""
_BATCH = 200
_ID_BATCH = 1_000


class PostingStatus(StrEnum):
    """Whether a posting is on its board."""

    OPEN = "open"
    GONE = "gone"
    UNKNOWN = "unknown"


class StatusReason(StrEnum):
    """What a :class:`PostingStatus` rests on."""

    LISTED = "listed"
    MISSING = "missing"
    MISSING_UNCONFIRMED = "missing_unconfirmed"
    BOARD_NOT_READ_ANYMORE = "board_not_read_anymore"
    NEVER_ON_A_COMPLETE_LIST = "never_on_a_complete_list"


async def record_board_list(
    session: AsyncSession,
    board_list: BoardList,
    *,
    run_id: str,
    source_config_id: int,
    base_url: str,
) -> None:
    """Store which postings a board listed (the caller commits).

    An empty list is not stored: a board that was moved or closed answers the same way. Nor is
    one whose clock ran backwards.
    """

    board = board_list.board
    listed = {posting.external_id: posting for posting in board_list.postings}
    started_at, finished_at = board_list.started_at, board_list.finished_at
    if not listed or finished_at < started_at:
        return
    latest = await session.scalar(
        select(func.max(SourceRead.finished_at)).where(SourceRead.board == board)
    )
    # A slow run can be stored after a newer one: it must not bring old titles back.
    newest = latest is None or finished_at >= as_utc(latest)
    known: dict[str, ListedPosting] = {}
    # Sorted, so that two workers that store the same board lock the rows in the same order.
    ids = sorted(listed)
    postgres = session.get_bind().dialect.name == "postgresql"
    for start in range(0, len(ids), _BATCH):
        batch = ids[start : start + _BATCH]
        rows = [
            {
                "board": board,
                "external_id": external_id,
                "title": listed[external_id].title,
                "company": listed[external_id].company,
                "location": listed[external_id].location,
                "url": listed[external_id].url,
            }
            for external_id in batch
        ]
        add = postgresql.insert(ListedPosting) if postgres else sqlite.insert(ListedPosting)
        await session.execute(add.values(rows).on_conflict_do_nothing())
        for posting in await session.scalars(
            select(ListedPosting)
            .where(ListedPosting.board == board, ListedPosting.external_id.in_(batch))
            .order_by(ListedPosting.external_id)
        ):
            known[posting.external_id] = posting
            if newest:
                now = listed[posting.external_id]
                posting.title, posting.url = now.title, now.url
                posting.company, posting.location = now.company, now.location
    read = SourceRead(
        run_id=run_id,
        source_config_id=source_config_id,
        base_url=base_url,
        board=board,
        started_at=started_at,
        finished_at=finished_at,
    )
    session.add(read)
    await session.flush()
    await session.execute(
        insert(PostingSighting),
        [{"posting_id": known[item].id, "source_read_id": read.id} for item in ids],
    )


@dataclass(slots=True, frozen=True)
class Read:
    """One recorded list of a board, with UTC times. ``id`` is the order of storing."""

    id: int
    started_at: datetime
    finished_at: datetime
    completed: bool


@dataclass(slots=True, frozen=True)
class Interval:
    """A period in which a posting was listed, as far as the lists can tell."""

    first_seen_at: datetime
    last_seen_at: datetime


def proves_absence(missing: Sequence[Read]) -> bool:
    """Return whether consecutive lists without a posting show that it was gone.

    A list that started before the one stored before it means that the clock was set back; the
    time is then measured from there.
    """

    since: datetime | None = None
    previous: datetime | None = None
    for read in missing:
        if since is None or previous is None or read.started_at < previous:
            since = read.started_at
        elif read.started_at - since >= MISSING_SPAN:
            return True
        previous = read.started_at
    return False


def _missing_between(
    reads: Sequence[Read], seen: Read, seen_until: datetime, again: Read | None = None
) -> list[Read]:
    """Return the lists that lack a posting for certain after it was seen.

    Args:
        reads: Every list of the board, in the order of storing.
        seen: The list that had it.
        seen_until: The latest time any list so far had it.
        again: The next list that had it, if any.
    """

    missing = []
    for read in reads[bisect_right(reads, seen.id, key=lambda item: item.id) :]:
        if again is not None and read.id >= again.id:
            break
        in_time = again is None or read.finished_at < again.started_at
        if read.completed and read.started_at > seen_until and in_time:
            missing.append(read)
    return missing


def split_intervals(
    reads: Sequence[Read], sightings: Sequence[Read]
) -> tuple[list[Interval], list[Read]]:
    """Split the lists that had a posting wherever it is proven to have been gone.

    Args:
        reads: Every list of the board, in the order of storing.
        sightings: The ones that had the posting, in the same order; at least one.

    Returns:
        The intervals, oldest first, and the lists without it since the last one.
    """

    intervals: list[Interval] = []
    first, until = sightings[0].finished_at, sightings[0].finished_at
    for seen, again in pairwise(sightings):
        if proves_absence(_missing_between(reads, seen, until, again)):
            intervals.append(Interval(first, until))
            first = until = again.finished_at
        first, until = min(first, again.finished_at), max(until, again.finished_at)
    intervals.append(Interval(first, until))
    return intervals, _missing_between(reads, sightings[-1], until)


@dataclass(slots=True, frozen=True)
class Posting:
    """One posting of a board with its status and history.

    Attributes:
        id: Its row id; a later posting has a higher one.
        first_seen_at: When the first list had it.
        last_seen_at: When the last list had it.
        reads_seen: Lists that had it.
        missed_reads: Lists since then without it.
        gone_since: The first of those, once it is gone.
        checked_at: Latest list of its board from a completed run.
        came_back: Times it was gone and then listed again.
        times_listed: Separate periods in which this title, company and location was listed.
        first_listed_at: Start of the first of them.
        relisted_url: Address of the posting that followed this one, once it is gone.
    """

    id: int
    board: str
    external_id: str
    title: str
    company: str | None
    location: str | None
    url: str
    status: PostingStatus
    reason: StatusReason
    first_seen_at: datetime
    last_seen_at: datetime
    reads_seen: int
    missed_reads: int
    gone_since: datetime | None
    checked_at: datetime | None
    came_back: int
    times_listed: int
    first_listed_at: datetime
    relisted_url: str | None


@dataclass(slots=True, frozen=True)
class PostingPage:
    """Postings, and the ``before_id`` that continues the list (None at its end)."""

    postings: list[Posting]
    next_before_id: int | None


@dataclass(slots=True, frozen=True)
class TrackedPosting:
    """A tracked application, its job, and the posting behind it if a list ever had it."""

    application_id: int
    stage: ApplicationStage
    job_id: int
    title: str
    company: str | None
    url: str
    status: PostingStatus
    reason: StatusReason
    posting: Posting | None


@dataclass(slots=True, frozen=True)
class TrackedPostings:
    """Tracked applications by the status of their posting.

    ``checked`` of the ``total`` matching applications were looked at (the newest ones);
    ``counts`` covers those, ``items`` the requested status among them.
    """

    total: int
    checked: int
    counts: dict[PostingStatus, int]
    items: list[TrackedPosting]


class _Boards:
    """Evaluates postings in batches; the lists of each board are loaded once."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._reads: dict[str, list[Read]] = {}
        self._current: set[str] = set()

    async def evaluate(self, rows: Sequence[ListedPosting]) -> dict[int, Posting]:
        """Return the state of each posting, by row id."""

        # Lists first: one stored during the request may then add a sighting that is not among
        # them, which is harmless. The other way round it would seem to lack the posting.
        await self._load_reads({row.board for row in rows})
        titles: dict[str, set[str]] = defaultdict(set)
        for row in rows:
            titles[row.board].add(row.title)
        # The title as written is part of the key: the query finds no other spelling, so the
        # result must not depend on which titles share a batch.
        same_job: dict[tuple[str, str, str], list[ListedPosting]] = defaultdict(list)
        for board, names in titles.items():
            for row in await self._session.scalars(
                select(ListedPosting).where(
                    ListedPosting.board == board, ListedPosting.title.in_(names)
                )
            ):
                same_job[_job_key(row)].append(row)
        sightings = await self._load_sightings(
            {row.id for group in same_job.values() for row in group} | {row.id for row in rows}
        )
        histories: dict[int, tuple[list[Interval], list[Read]]] = {}
        postings: dict[int, Posting] = {}
        for row in rows:
            group = {other.id: other for other in [row, *same_job[_job_key(row)]]}
            reads = self._reads[row.board]
            for other_id in group:
                if other_id not in histories and sightings[other_id]:
                    histories[other_id] = split_intervals(reads, sightings[other_id])
            if row.id in histories:
                postings[row.id] = self._describe(row, group, histories, sightings[row.id])
        return postings

    def _describe(
        self,
        row: ListedPosting,
        group: dict[int, ListedPosting],
        histories: dict[int, tuple[list[Interval], list[Read]]],
        sightings: list[Read],
    ) -> Posting:
        intervals, missing = histories[row.id]
        last_seen_at = intervals[-1].last_seen_at
        completed = [read for read in self._reads[row.board] if read.completed]
        gone = proves_absence(missing)
        if gone:
            status, reason = PostingStatus.GONE, StatusReason.MISSING
        elif row.board not in self._current:
            status, reason = PostingStatus.UNKNOWN, StatusReason.BOARD_NOT_READ_ANYMORE
        elif completed and completed[-1].id > sightings[-1].id:
            status, reason = PostingStatus.UNKNOWN, StatusReason.MISSING_UNCONFIRMED
        else:
            status, reason = PostingStatus.OPEN, StatusReason.LISTED
        listings = sorted(
            (interval.first_seen_at, interval.last_seen_at)
            for other_id in group
            if other_id in histories
            for interval in histories[other_id][0]
        )
        periods, end = 1, listings[0][1]
        for first, last in listings[1:]:
            # The list that has the later posting lacks the earlier one: it began after its end.
            periods += first > end
            end = max(end, last)
        followers = [
            (histories[other_id][0][-1].first_seen_at, other.url)
            for other_id, other in group.items()
            if other_id in histories and histories[other_id][0][-1].first_seen_at > last_seen_at
        ]
        return Posting(
            id=row.id,
            board=row.board,
            external_id=row.external_id,
            title=row.title,
            company=row.company,
            location=row.location,
            url=row.url,
            status=status,
            reason=reason,
            first_seen_at=intervals[0].first_seen_at,
            last_seen_at=last_seen_at,
            reads_seen=len(sightings),
            missed_reads=len(missing),
            gone_since=min(read.started_at for read in missing) if gone else None,
            checked_at=completed[-1].finished_at if completed else None,
            came_back=len(intervals) - 1,
            times_listed=periods,
            first_listed_at=listings[0][0],
            relisted_url=max(followers)[1] if gone and followers else None,
        )

    async def _load_reads(self, boards: Iterable[str]) -> None:
        missing = [board for board in boards if board not in self._reads]
        if not missing:
            return
        self._reads.update({board: [] for board in missing})
        rows = await self._session.execute(
            select(
                SourceRead.board,
                SourceRead.id,
                SourceRead.started_at,
                SourceRead.finished_at,
                Run.status,
                SourceRead.base_url == SourceConfig.base_url,
            )
            .join(Run, Run.id == SourceRead.run_id)
            .join(SourceConfig, SourceConfig.id == SourceRead.source_config_id)
            .where(SourceRead.board.in_(missing))
            .order_by(SourceRead.id)
        )
        for board, read_id, started_at, finished_at, status, current in rows.all():
            if current:
                self._current.add(board)
            # A run that failed or was cancelled later proves no absence.
            completed = status == RunStatus.COMPLETED.value
            self._reads[board].append(
                Read(read_id, as_utc(started_at), as_utc(finished_at), completed)
            )

    async def _load_sightings(self, posting_ids: set[int]) -> dict[int, list[Read]]:
        """Return the lists that had each posting, in the order of storing."""

        known = {read.id: read for reads in self._reads.values() for read in reads}
        found: dict[int, list[int]] = defaultdict(list)
        ids = sorted(posting_ids)
        for start in range(0, len(ids), _ID_BATCH):
            rows = await self._session.execute(
                select(PostingSighting.posting_id, PostingSighting.source_read_id)
                .where(PostingSighting.posting_id.in_(ids[start : start + _ID_BATCH]))
                .order_by(PostingSighting.posting_id, PostingSighting.source_read_id)
            )
            for posting_id, read_id in rows.all():
                found[posting_id].append(read_id)
        unknown = sorted({item for items in found.values() for item in items} - known.keys())
        for start in range(0, len(unknown), _ID_BATCH):
            rows = await self._session.execute(
                select(SourceRead.id, SourceRead.started_at, SourceRead.finished_at).where(
                    SourceRead.id.in_(unknown[start : start + _ID_BATCH])
                )
            )
            for read_id, started_at, finished_at in rows.all():
                known[read_id] = Read(read_id, as_utc(started_at), as_utc(finished_at), False)
        return defaultdict(
            list, {key: [known[item] for item in items] for key, items in found.items()}
        )


def _job_key(row: ListedPosting) -> tuple[str, str, str]:
    return row.board, row.title, posting_key(row.title, row.company, row.location)


async def list_postings(
    session: AsyncSession,
    *,
    status: PostingStatus | None,
    source_config_id: int | None,
    reposted: bool | None,
    limit: int,
    before_id: int | None,
) -> PostingPage:
    """List the postings of the boards with complete lists, newest first.

    One call looks at :data:`MAX_EVALUATED` postings at most, so a page of a rare status can
    be short, or empty, while ``next_before_id`` still continues the list.

    Args:
        session: Active async DB session.
        status: Only postings with this status.
        source_config_id: Only postings of the boards this source has read.
        reposted: Only postings whose job was (True) or was not (False) listed in more than one
            period.
        limit: Postings to return.
        before_id: Only postings with a lower id.
    """

    query = select(ListedPosting).order_by(ListedPosting.id.desc()).limit(_BATCH)
    if source_config_id is not None:
        query = query.where(
            ListedPosting.board.in_(
                select(SourceRead.board).where(SourceRead.source_config_id == source_config_id)
            )
        )
    boards = _Boards(session)
    found: list[Posting] = []
    cursor = before_id
    for _ in range(MAX_EVALUATED // _BATCH):
        page = query if cursor is None else query.where(ListedPosting.id < cursor)
        rows = list(await session.scalars(page))
        postings = await boards.evaluate(rows)
        for row in rows:
            cursor = row.id
            posting = postings.get(row.id)
            if posting is None or (status is not None and posting.status is not status):
                continue
            if reposted is not None and (posting.times_listed > 1) is not reposted:
                continue
            found.append(posting)
            if len(found) == limit:
                return PostingPage(found, cursor)
        if len(rows) < _BATCH:
            return PostingPage(found, None)
    return PostingPage(found, cursor)


async def tracked_postings(
    session: AsyncSession,
    *,
    status: PostingStatus,
    stages: Sequence[ApplicationStage],
    limit: int,
    offset: int,
) -> TrackedPostings:
    """Check the postings behind tracked applications. Nothing is written.

    Args:
        session: Active async DB session.
        status: Status of the postings to return.
        stages: Application stages to check; archived applications are left out.
        limit: Applications to return, furthest stage first, then newest.
        offset: Applications with this status to skip.
    """

    in_scope = and_(
        Application.archived.is_(False), Application.stage.in_([stage.value for stage in stages])
    )
    total = await session.scalar(select(func.count()).select_from(Application).where(in_scope))
    rows = (
        await session.execute(
            select(
                Application.id,
                Application.stage,
                Job.id,
                Job.title,
                Job.company,
                Job.url,
                Job.source_config_id,
                Job.external_id,
                Job.created_at,
            )
            .join(Job, Job.id == Application.job_id)
            .where(in_scope)
            .order_by(Application.id.desc())
            .limit(MAX_EVALUATED)
        )
    ).all()
    boards = _Boards(session)
    tracked: list[TrackedPosting] = []
    for start in range(0, len(rows), _BATCH):
        batch = rows[start : start + _BATCH]
        captured = await _find_captured(session, [row[2] for row in batch])
        same_id = await _find_same_id(
            session, {(row[6], row[7]) for row in batch if row[2] not in captured}
        )
        linked = {
            row[2]: [item for item in same_id[row[6], row[7]] if item.url == row[5]]
            for row in batch
        }
        states = await boards.evaluate(
            [*captured.values(), *(item for items in linked.values() for item in items)]
        )
        for application_id, stage, job_id, title, company, url, *_, captured_at in batch:
            posting: Posting | None = None
            if job_id in captured:
                posting = states.get(captured[job_id].id)
            elif len(linked[job_id]) == 1:
                posting = states.get(linked[job_id][0].id)
                # The job was captured after the posting had ended on that board.
                ended = posting.gone_since if posting else None
                if ended is not None and ended <= as_utc(captured_at):
                    posting = None
            tracked.append(
                TrackedPosting(
                    application_id=application_id,
                    stage=ApplicationStage(stage),
                    job_id=job_id,
                    title=title,
                    company=company,
                    url=url,
                    status=posting.status if posting else PostingStatus.UNKNOWN,
                    reason=posting.reason if posting else StatusReason.NEVER_ON_A_COMPLETE_LIST,
                    posting=posting,
                )
            )
    counts = Counter(item.status for item in tracked)
    order = list(ApplicationStage)
    items = sorted(
        (item for item in tracked if item.status is status),
        key=lambda item: (-order.index(item.stage), -item.application_id),
    )
    return TrackedPostings(
        total=total or 0,
        checked=len(rows),
        counts={value: counts[value] for value in PostingStatus},
        items=items[offset : offset + limit],
    )


async def _find_captured(session: AsyncSession, job_ids: Sequence[int]) -> dict[int, ListedPosting]:
    """Find the postings of jobs whose own run recorded the board's list with that job on it."""

    rows = await session.execute(
        select(Job.id, ListedPosting)
        .join(
            SourceRead,
            and_(
                SourceRead.run_id == Job.run_id,
                SourceRead.source_config_id == Job.source_config_id,
            ),
        )
        .join(
            ListedPosting,
            and_(
                ListedPosting.board == SourceRead.board,
                ListedPosting.external_id == Job.external_id,
            ),
        )
        .join(
            PostingSighting,
            and_(
                PostingSighting.posting_id == ListedPosting.id,
                PostingSighting.source_read_id == SourceRead.id,
            ),
        )
        .where(Job.id.in_(job_ids))
    )
    return {job_id: posting for job_id, posting in rows.all()}


async def _find_same_id(
    session: AsyncSession, jobs: set[tuple[int | None, str | None]]
) -> dict[tuple[int | None, str | None], list[ListedPosting]]:
    """Find the listed postings with a job's id on the boards its source has read.

    The id alone is no proof: the source can have been moved to another company since.
    """

    ids_by_source: dict[int, set[str]] = defaultdict(set)
    for source, external_id in jobs:
        if source is not None and external_id:
            ids_by_source[source].add(external_id)
    found: dict[tuple[int | None, str | None], list[ListedPosting]] = defaultdict(list)
    for source, external_ids in ids_by_source.items():
        boards = select(SourceRead.board).where(SourceRead.source_config_id == source)
        for posting in await session.scalars(
            select(ListedPosting).where(
                ListedPosting.board.in_(boards), ListedPosting.external_id.in_(external_ids)
            )
        ):
            found[source, posting.external_id].append(posting)
    return found
