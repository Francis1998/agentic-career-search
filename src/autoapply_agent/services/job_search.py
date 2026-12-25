"""JobSpy-style search, filters and pagination over persisted jobs.

``GET /jobs``, ``GET /jobs/export``, ``GET /jobs/feed.atom`` and saved searches all build
their queries here, so every surface applies exactly the same filter semantics.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

from sqlalchemy import ColumnElement, and_, func, not_, or_, select, true, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from autoapply_agent.db.models import Job
from autoapply_agent.services.compensation import normalize_currency
from autoapply_agent.services.cross_source_dedup import normalize_company, normalize_title

REMOTE_LOCATION_KEYWORDS: tuple[str, ...] = (
    "remote",
    "anywhere",
    "work from home",
    "wfh",
    "telecommute",
    "distributed",
)
"""Case-insensitive substrings of ``Job.location`` that mark a job as remote."""

_BATCH_SIZE = 500
# A run of "+" or "#" right after a letter or digit that ends the word: part of a name
# (C++, C#, F#, A+), not punctuation. A "+" between two words is still punctuation.
_WORD_FINAL_SYMBOLS = re.compile(r"(?<=[^\W_])([+#]+)(?![+#]|[^\W_])")


class JobSort(StrEnum):
    """Supported result orderings."""

    NEWEST = "newest"
    SCORE = "score"
    SALARY = "salary"


@dataclass(slots=True, frozen=True)
class JobSearchFilters:
    """Filters shared by the list, export and feed endpoints.

    Attributes:
        q: Whitespace-separated terms; each must match title, company or location.
        company: Case-insensitive substring of the company.
        location: Case-insensitive substring of the location.
        remote: ``True``/``False`` to keep only remote/non-remote jobs (see
            :func:`is_remote_location`); ``None`` keeps both.
        min_score: Minimum deterministic score (inclusive).
        source_config_id: Only jobs captured from this source config.
        run_id: Only jobs captured by this run.
        created_after: Only jobs captured at or after this instant.
        min_salary: Only jobs whose annualized pay reaches it (``salary_max_annual >=``);
            needs ``salary_currency``.
        max_salary: Only jobs whose annualized pay starts at or below it
            (``salary_min_annual <=``); needs ``salary_currency``.
        salary_currency: Only jobs paying in this ISO 4217 currency.
        has_salary: ``True``/``False`` to keep only jobs with/without captured pay.
        sort: Result ordering (``salary`` needs ``salary_currency``).
        dedupe: Collapse repeated captures and cross-source mirrors.
    """

    q: str | None = None
    company: str | None = None
    location: str | None = None
    remote: bool | None = None
    min_score: float | None = None
    source_config_id: int | None = None
    run_id: str | None = None
    created_after: datetime | None = None
    min_salary: int | None = None
    max_salary: int | None = None
    salary_currency: str | None = None
    has_salary: bool | None = None
    sort: JobSort = JobSort.NEWEST
    dedupe: bool = False


@dataclass(slots=True, frozen=True)
class PostingIdentity:
    """Identity of one posting, resolved over its whole capture history.

    Attributes:
        url: URL of the posting's first capture.
        first_seen: UTC time of that first capture.
    """

    url: str
    first_seen: datetime


@dataclass(slots=True, frozen=True)
class JobSearchPage:
    """One page of matching jobs plus the total number of matches.

    Attributes:
        total: Number of matches before ``limit``/``offset``.
        items: Jobs on this page.
        postings: With ``dedupe``, the posting identity of every job on the page.
    """

    total: int
    items: list[Job]
    postings: dict[int, PostingIdentity] = field(default_factory=dict)


def as_utc(value: datetime) -> datetime:
    """Return ``value`` as an aware UTC datetime.

    Args:
        value: Aware or naive datetime; naive values (SQLite drops tzinfo) are UTC.

    Returns:
        Timezone-aware UTC datetime.
    """

    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def capture_window_start(
    created_after: datetime | None, hours_old: int | None, *, now: datetime
) -> datetime | None:
    """Combine the ``created_after`` and ``hours_old`` filters into one UTC lower bound.

    Args:
        created_after: Aware or naive (UTC) instant, possibly missing.
        hours_old: Maximum capture age in hours, possibly missing.
        now: Current time, the reference for ``hours_old``.

    Returns:
        The later of the two bounds, or None when neither is set.

    Raises:
        OverflowError: If ``created_after`` falls outside the supported UTC range.
    """

    bounds: list[datetime] = []
    if created_after is not None:
        bounds.append(as_utc(created_after))
    if hours_old is not None:
        bounds.append(now - timedelta(hours=hours_old))
    return max(bounds) if bounds else None


def salary_filter_error(filters: JobSearchFilters) -> tuple[str, str] | None:
    """Explain why the salary filters cannot run, so each surface reports it its way.

    Pay is only compared within one currency: ``min_salary``, ``max_salary`` and
    ``sort=salary`` need ``salary_currency`` (amounts are never converted).

    Args:
        filters: Requested filters.

    Returns:
        ``(parameter, message)`` for the first problem, or None when the filters are valid.
    """

    if filters.salary_currency is None:
        for name, used in (
            ("min_salary", filters.min_salary is not None),
            ("max_salary", filters.max_salary is not None),
            ("sort", filters.sort == JobSort.SALARY),
        ):
            if used:
                label = "sort=salary" if name == "sort" else name
                return (
                    "salary_currency",
                    f"{label} needs salary_currency (an ISO 4217 code such as USD): pay is "
                    "only compared within one currency",
                )
    if (
        filters.min_salary is not None
        and filters.max_salary is not None
        and filters.min_salary > filters.max_salary
    ):
        return ("max_salary", "max_salary must be greater than or equal to min_salary")
    return None


class JobFilterError(ValueError):
    """A filter combination that cannot run; each surface reports it in its own shape.

    Args:
        parameter: Name of the filter to blame.
        message: What is wrong with it.
        kind: Machine-readable error type.
    """

    def __init__(self, parameter: str, message: str, *, kind: str = "value_error") -> None:
        super().__init__(message)
        self.parameter = parameter
        self.message = message
        self.kind = kind


def resolve_filters(
    *,
    now: datetime,
    created_after: datetime | None = None,
    hours_old: int | None = None,
    salary_currency: str | None = None,
    **filters: Any,
) -> JobSearchFilters:
    """Turn the request parameters of ``GET /jobs`` into filters.

    The single place that combines ``created_after`` with ``hours_old`` and checks the pay
    filters, shared by the query string of ``GET /jobs`` and by saved searches.

    Args:
        now: Current time, the reference for ``hours_old``.
        created_after: Capture-time lower bound.
        hours_old: Capture-age upper bound in hours.
        salary_currency: ISO 4217 code in any case.
        **filters: The remaining :class:`JobSearchFilters` fields.

    Returns:
        Filters; ``created_after`` and ``hours_old`` combine into the later bound.

    Raises:
        JobFilterError: If ``created_after`` falls outside the UTC range, the currency is not
            ISO 4217, a pay bound comes without a currency or the pay bounds are reversed.
    """

    try:
        window_start = capture_window_start(created_after, hours_old, now=now)
    except OverflowError as exc:
        # Only ``created_after`` can overflow: ``hours_old`` is bounded to one year.
        raise JobFilterError(
            "created_after",
            "Datetime is outside the supported UTC range",
            kind="datetime_utc_range",
        ) from exc
    currency = normalize_currency(salary_currency)
    if salary_currency is not None and currency is None:
        raise JobFilterError("salary_currency", "Unknown ISO 4217 currency code")
    resolved = JobSearchFilters(created_after=window_start, salary_currency=currency, **filters)
    problem = salary_filter_error(resolved)
    if problem is not None:
        raise JobFilterError(*problem)
    return resolved


def is_remote_location(location: str | None) -> bool:
    """Apply the remote rule used by the ``remote`` filter to one location.

    Args:
        location: Normalized job location, possibly missing.

    Returns:
        True when the location contains one of :data:`REMOTE_LOCATION_KEYWORDS`.
    """

    lowered = (location or "").lower()
    return any(keyword in lowered for keyword in REMOTE_LOCATION_KEYWORDS)


def _title_identity(title: str) -> str:
    """Normalize a title for :func:`posting_key`, keeping ``+``/``#`` that end a word.

    :func:`normalize_title` treats every symbol as punctuation, which would make
    ``C++``, ``C#`` and ``C`` the same word; the symbols are kept between the
    normalized pieces instead. Separators are dropped, as in :func:`posting_key`.
    """

    pieces = _WORD_FINAL_SYMBOLS.split(unicodedata.normalize("NFKC", title))
    # re.split with one group alternates text (even indexes) and symbol runs (odd).
    return "".join(
        piece if index % 2 else normalize_title(piece).replace(" ", "")
        for index, piece in enumerate(pieces)
    )


def posting_key(title: str, company: str | None, location: str | None) -> str:
    """Build the identity used to collapse one posting mirrored across sources.

    Reuses the Unicode-aware title/company normalization of :mod:`cross_source_dedup`
    (case, punctuation and legal suffixes ignored) and adds the location, so
    same-title openings in different cities stay distinct. Token separators are
    dropped too, so ``Front-end``/``Frontend`` and ``ソフトウェア・エンジニア``/
    ``ソフトウェアエンジニア`` mirrors match. A ``+`` or ``#`` that ends a word of the
    title is kept, so ``C++``, ``C#`` and ``C`` roles stay three postings.

    Args:
        title: Job title.
        company: Company name, possibly missing.
        location: Job location, possibly missing.

    Returns:
        ``"{title}|{company}|{location}"`` normalized key.
    """

    parts = (
        _title_identity(title),
        normalize_company(company).replace(" ", ""),
        normalize_title(location or "").replace(" ", ""),
    )
    return "|".join(parts)


def build_conditions(filters: JobSearchFilters) -> list[ColumnElement[bool]]:
    """Translate filters into SQL ``WHERE`` conditions (combined with AND).

    Text matches are case-insensitive substring matches with LIKE wildcards escaped.

    Args:
        filters: Requested filters.

    Returns:
        SQLAlchemy boolean conditions.
    """

    conditions: list[ColumnElement[bool]] = []
    for term in (filters.q or "").split():
        conditions.append(
            or_(
                Job.title.icontains(term, autoescape=True),
                Job.company.icontains(term, autoescape=True),
                Job.location.icontains(term, autoescape=True),
            )
        )
    if filters.company and filters.company.strip():
        conditions.append(Job.company.icontains(filters.company.strip(), autoescape=True))
    if filters.location and filters.location.strip():
        conditions.append(Job.location.icontains(filters.location.strip(), autoescape=True))
    if filters.remote is not None:
        remote_match = or_(
            *(
                Job.location.icontains(keyword, autoescape=True)
                for keyword in REMOTE_LOCATION_KEYWORDS
            )
        )
        conditions.append(
            remote_match if filters.remote else or_(Job.location.is_(None), not_(remote_match))
        )
    if filters.min_score is not None:
        conditions.append(Job.score >= filters.min_score)
    if filters.source_config_id is not None:
        conditions.append(Job.source_config_id == filters.source_config_id)
    if filters.run_id:
        conditions.append(Job.run_id == filters.run_id)
    if filters.created_after is not None:
        conditions.append(Job.created_at >= as_utc(filters.created_after))
    if filters.salary_currency is not None:
        conditions.append(Job.salary_currency == filters.salary_currency)
    if filters.has_salary is not None:
        conditions.append(
            Job.salary_currency.is_not(None)
            if filters.has_salary
            else Job.salary_currency.is_(None)
        )
    # Overlap semantics: the job's range [min, max] reaches into [min_salary, max_salary].
    if filters.min_salary is not None:
        conditions.append(Job.salary_max_annual >= filters.min_salary)
    if filters.max_salary is not None:
        conditions.append(Job.salary_min_annual <= filters.max_salary)
    return conditions


def _order_by(sort: JobSort) -> tuple[ColumnElement[Any], ...]:
    """Return ``ORDER BY`` clauses; ``id`` breaks ties so pagination is stable."""

    if sort == JobSort.SCORE:
        return (Job.score.desc(), Job.created_at.desc(), Job.id.desc())
    if sort == JobSort.SALARY:
        return (Job.salary_max_annual.desc().nulls_last(), Job.created_at.desc(), Job.id.desc())
    return (Job.created_at.desc(), Job.id.desc())


def _after(job: Job, sort: JobSort) -> ColumnElement[bool]:
    """Keyset condition selecting the rows that sort after ``job``.

    A row-value comparison over the ``ORDER BY`` columns, so SQLite and PostgreSQL
    seek through ``ix_jobs_created_at_id`` / ``ix_jobs_score_created_at_id`` instead
    of rescanning and sorting the table for every batch.
    """

    if sort == JobSort.SCORE:
        return tuple_(Job.score, Job.created_at, Job.id) < (job.score, job.created_at, job.id)
    if sort == JobSort.SALARY:
        # NULLS LAST: after a row without pay come only older rows without pay; after a
        # row with pay come lower pay, then every row without pay.
        if job.salary_max_annual is None:
            return and_(
                Job.salary_max_annual.is_(None),
                tuple_(Job.created_at, Job.id) < (job.created_at, job.id),
            )
        return or_(
            Job.salary_max_annual.is_(None),
            tuple_(Job.salary_max_annual, Job.created_at, Job.id)
            < (job.salary_max_annual, job.created_at, job.id),
        )
    return tuple_(Job.created_at, Job.id) < (job.created_at, job.id)


class PostingIndex:
    """Groups stored jobs into distinct postings, whatever the filters are.

    Feed it every stored job in capture order (``created_at``, then ``id``). A job joins the
    posting of an earlier job with the same URL (case-insensitive) or the same
    :func:`posting_key`; when the two lookups find different postings, the one first seen
    earlier wins. A job's posting depends only on earlier captures, so it never changes as
    new captures arrive.
    """

    def __init__(self) -> None:
        self._by_url: dict[str, PostingIdentity] = {}
        self._by_key: dict[str, PostingIdentity] = {}
        self._order: dict[PostingIdentity, int] = {}

    def add(
        self,
        *,
        url: str,
        title: str,
        company: str | None,
        location: str | None,
        created_at: datetime,
    ) -> PostingIdentity:
        """Assign the next job in capture order to its posting."""

        url_key = url.strip().lower()
        key = posting_key(title, company, location)
        lookups = (self._by_url.get(url_key), self._by_key.get(key))
        known = [found for found in lookups if found is not None]
        if known:
            identity = min(known, key=self._order.__getitem__)
        else:
            identity = PostingIdentity(url=url, first_seen=as_utc(created_at))
            self._order[identity] = len(self._order)
        self._by_url.setdefault(url_key, identity)
        self._by_key.setdefault(key, identity)
        return identity


async def _distinct_postings(
    session: AsyncSession, filters: JobSearchFilters
) -> list[tuple[int, PostingIdentity]]:
    """Collapse matching jobs into distinct postings, in the requested order.

    Identity ignores the filters (see :class:`PostingIndex`). The filters only decide
    which postings match and which capture represents each one (the first matching
    capture), so a posting keeps its identity when, for example, ``hours_old`` drops its
    oldest captures. Only narrow columns are loaded.

    Args:
        session: Active async DB session.
        filters: Requested filters and sort.

    Returns:
        ``(representative job id, posting identity)`` pairs; ``newest`` orders by
        first capture time, ``score`` by the representative's score and ``salary`` by
        its annualized maximum (no pay last).
    """

    conditions = build_conditions(filters)
    matches = and_(*conditions) if conditions else true()
    statement = select(
        Job.id,
        Job.url,
        Job.title,
        Job.company,
        Job.location,
        Job.score,
        Job.salary_max_annual,
        Job.created_at,
        matches,
    ).order_by(Job.created_at.asc(), Job.id.asc())
    index = PostingIndex()
    representatives: dict[PostingIdentity, tuple[int, float, int | None]] = {}
    for row in (await session.execute(statement)).all():
        job_id, url, title, company, location, score, salary, created_at, matched = row
        identity = index.add(
            url=url, title=title, company=company, location=location, created_at=created_at
        )
        if matched and identity not in representatives:
            representatives[identity] = (job_id, score, salary)

    if filters.sort == JobSort.SCORE:
        order = sorted(
            representatives.items(),
            key=lambda item: (item[1][1], item[0].first_seen, item[1][0]),
            reverse=True,
        )
    elif filters.sort == JobSort.SALARY:
        order = sorted(
            representatives.items(),
            key=lambda item: (
                item[1][2] is not None,
                item[1][2] or 0,
                item[0].first_seen,
                item[1][0],
            ),
            reverse=True,
        )
    else:
        order = sorted(
            representatives.items(),
            key=lambda item: (item[0].first_seen, item[1][0]),
            reverse=True,
        )
    return [(job_id, identity) for identity, (job_id, _, _) in order]


async def load_jobs_in_order(session: AsyncSession, job_ids: Sequence[int]) -> list[Job]:
    """Load jobs by id, preserving the order of ``job_ids``."""

    if not job_ids:
        return []
    rows = await session.scalars(select(Job).where(Job.id.in_(job_ids)))
    by_id = {job.id: job for job in rows}
    return [by_id[job_id] for job_id in job_ids if job_id in by_id]


async def search_jobs(
    session: AsyncSession,
    filters: JobSearchFilters,
    *,
    limit: int,
    offset: int = 0,
) -> JobSearchPage:
    """Return one page of matching jobs and the total match count.

    Args:
        session: Active async DB session.
        filters: Requested filters, sort and dedupe mode.
        limit: Maximum number of jobs in the page.
        offset: Number of matches to skip.

    Returns:
        Page of jobs plus the total number of matches.
    """

    if filters.dedupe:
        postings = await _distinct_postings(session, filters)
        page = postings[offset : offset + limit]
        return JobSearchPage(
            total=len(postings),
            items=await load_jobs_in_order(session, [job_id for job_id, _ in page]),
            postings=dict(page),
        )

    conditions = build_conditions(filters)
    total = await session.scalar(select(func.count()).select_from(Job).where(*conditions))
    rows = await session.scalars(
        select(Job)
        .where(*conditions)
        .order_by(*_order_by(filters.sort))
        .offset(offset)
        .limit(limit)
    )
    return JobSearchPage(total=int(total or 0), items=list(rows))


async def iter_jobs(
    session: AsyncSession,
    filters: JobSearchFilters,
    *,
    limit: int | None = None,
) -> AsyncIterator[Job]:
    """Stream every matching job in the requested order (used by exports).

    Args:
        session: Active async DB session, kept open while iterating.
        filters: Requested filters, sort and dedupe mode.
        limit: Optional maximum number of jobs.

    Yields:
        Matching jobs, fetched in keyset batches of 500.
    """

    if filters.dedupe:
        job_ids = [job_id for job_id, _ in await _distinct_postings(session, filters)]
        if limit is not None:
            job_ids = job_ids[:limit]
        for start in range(0, len(job_ids), _BATCH_SIZE):
            for job in await load_jobs_in_order(session, job_ids[start : start + _BATCH_SIZE]):
                yield job
        return

    # Keyset batches, each fully fetched before its rows are yielded: no cursor stays
    # open while a slow client consumes the export, so SQLite writers are not blocked.
    conditions = build_conditions(filters)
    remaining = limit
    last: Job | None = None
    while remaining is None or remaining > 0:
        batch_size = _BATCH_SIZE if remaining is None else min(_BATCH_SIZE, remaining)
        statement = select(Job).where(*conditions).order_by(*_order_by(filters.sort))
        if last is not None:
            statement = statement.where(_after(last, filters.sort))
        batch = list(await session.scalars(statement.limit(batch_size)))
        for job in batch:
            yield job
        if len(batch) < batch_size:
            return
        last = batch[-1]
        if remaining is not None:
            remaining -= len(batch)
