"""Descriptions for hosted boards, read from the vendor's public list endpoint.

A board page lists titles, not descriptions. Greenhouse, Lever, Ashby, Recruitee and
Workable also publish every open posting of a board, description included, in one JSON
response. An adapter built on :class:`BoardApiAdapter` reads its page as before and then
makes that one extra request per board, never one per job.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from abc import abstractmethod
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any, TypeGuard
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit

import httpx

from autoapply_agent.adapters.base import (
    CANCEL_CHECK,
    CareerSourceAdapter,
    JobCandidate,
    SourceAdapterError,
    company_from_url,
    mark_remote,
)
from autoapply_agent.adapters.description import (
    MAX_DESCRIPTION_CHARS,
    description_text,
    printable,
)
from autoapply_agent.core.time import utc_now
from autoapply_agent.services.compensation import compensation_from_text

logger = logging.getLogger(__name__)

MAX_BOARD_RESPONSE_BYTES = 32 * 1024 * 1024
"""Largest decompressed list response that is read (a board of 875 jobs measured 15 MB)."""
_NEUTRAL_PARAMETERS = frozenset(
    {"b", "embed", "for", "gh_src", "lang", "lever-origin", "lever-source", "lever-via", "lng"}
)
"""Query parameters of a board address that do not choose which jobs it shows."""
_MAX_AGE_DIGITS = 6
"""An ``Age`` header with more digits means a copy that is weeks old, or nonsense."""
_MAX_FIELD_CHARS = 256
_MAX_URL_CHARS = 1024
_MAX_ID_CHARS = 128
"""The columns of ``Job`` hold no more."""


@dataclass(slots=True, frozen=True)
class BoardPosting:
    """One posting of a list response.

    ``url`` is the link that the board page has for it, ``vendor_url`` the one in the
    response, and ``markup`` holds the parts of the description as HTML.
    """

    external_id: str
    title: str
    url: str
    vendor_url: str
    location: str | None
    company: str | None
    markup: tuple[str, ...]


@dataclass(slots=True, frozen=True)
class BoardList:
    """Every posting of one board at one moment, as the vendor's list endpoint states it.

    ``board`` is the address of the list, which identifies the board. The times are those of
    the list request alone.
    """

    board: str
    postings: tuple[BoardPosting, ...]
    started_at: datetime
    finished_at: datetime


class WholeResponse(bytes):
    """Body of a plain ``200`` from the address that was asked, without a sign of more pages."""

    started_at: datetime
    finished_at: datetime


class ListedJobs(list[JobCandidate]):
    """Jobs of a source, with the complete list of its board that was read along with them.

    The jobs can be fewer: they come from the page and stop at the job limit.
    """

    def __init__(self, jobs: Iterable[JobCandidate], board_list: BoardList) -> None:
        super().__init__(jobs)
        self.board_list = board_list


class BoardApiAdapter(CareerSourceAdapter):
    """Board-page adapter that also reads the vendor's list endpoint.

    The page stays the source of titles, links, locations and ids, so jobs keep their
    identity. The list endpoint adds the description and the pay it states. When the page of
    a whole board lists no posting, because the board is drawn by JavaScript, the postings
    themselves come from the endpoint, with the links that such a page would have.
    """

    _api_filters: frozenset[str] = frozenset()
    """Filters that the board page and its list endpoint share, by the same name."""

    def __init__(self, user_agent: str) -> None:
        """Create adapter instance.

        Args:
            user_agent: HTTP user agent string.
        """

        self._user_agent = user_agent

    @abstractmethod
    def _parse_html(self, base_url: str, html: str, max_jobs: int) -> list[JobCandidate]:
        """Parse the board page into at most ``max_jobs`` candidates."""

    @abstractmethod
    def _board_api_url(self, base_url: str) -> str | None:
        """List endpoint of the board, or None when ``base_url`` is not a hosted board."""

    def _is_board_path(self, segments: list[str]) -> bool:
        """Whether a URL path is that of a whole board, not of one posting or section."""

        return len(segments) == 1

    def _whole_board_api_url(self, base_url: str) -> str | None:
        """List endpoint that returns exactly the jobs ``base_url`` shows, or None.

        A filtered address, or that of one posting, must not turn into every job of the
        company, so filters are passed on, and one the endpoint does not know gives None.
        """

        api_url = self._board_api_url(base_url)
        parts = urlsplit(base_url)
        filters = [
            (name, value)
            for name, value in parse_qsl(parts.query)
            if name not in _NEUTRAL_PARAMETERS and not name.startswith("utm_")
        ]
        if (
            api_url is None
            or not self._is_board_path([part for part in parts.path.split("/") if part])
            or any(name not in self._api_filters for name, _ in filters)
        ):
            return None
        if not filters:
            return api_url
        return f"{api_url}{'&' if '?' in api_url else '?'}{urlencode(filters, quote_via=quote)}"

    @abstractmethod
    def _board_records(self, document: object) -> list[dict[str, object]]:
        """Return the job objects of a decoded list response (see :func:`records`)."""

    @abstractmethod
    def _board_posting(self, base_url: str, record: dict[str, object]) -> BoardPosting | None:
        """Read one job object; None, or a ``ValueError``, skips that job alone."""

    def _is_whole_board(
        self, base_url: str, document: object, postings: list[BoardPosting]
    ) -> bool:
        """Say whether the source is a whole board and ``document`` states all of its postings.

        ``postings`` were read from the document and have different ids. A wrong yes makes
        listed postings look closed, so the default is no.
        """

        return False

    def _board_list(
        self,
        base_url: str,
        jobs: list[JobCandidate],
        body: bytes,
        document: object,
        postings: list[BoardPosting],
    ) -> BoardList | None:
        """Return the complete list of the board, or None if anything about it is in doubt."""

        api_url = self._board_api_url(base_url)
        ids = {posting.external_id for posting in postings}
        if (
            api_url is None
            or not isinstance(body, WholeResponse)
            or len(ids) != len(postings)
            or any(not external_id.strip() for external_id in ids)
            # The page shows a job that the list lacks, so the list is not complete.
            or any(job.external_id not in ids for job in jobs)
            or not self._is_whole_board(base_url, document, postings)
        ):
            return None
        try:
            boards = {self._tenant(base_url), *(self._tenant(item.vendor_url) for item in postings)}
            # A page with jobs of another board: their ids could mean something else here.
            if any(self._tenant(job.url) not in boards for job in jobs):
                return None
        except ValueError:
            return None
        board = api_url.partition("?")[0]
        return BoardList(board, tuple(postings), body.started_at, body.finished_at)

    def _tenant(self, url: str) -> str:
        """Name the board a link belongs to: its host and first path segment by default."""

        parts = urlsplit(url)
        segments = [part for part in parts.path.split("/") if part]
        return "/".join([parts.hostname or "", *map(unquote, segments[:1])]).lower()

    async def fetch_jobs(
        self, base_url: str, timeout_seconds: float, max_jobs: int
    ) -> list[JobCandidate]:
        """Fetch a board's jobs, with descriptions where the list endpoint has them.

        Args:
            base_url: Board URL.
            timeout_seconds: Timeout of the page request, and total time allowed for the
                list request and reading its response.
            max_jobs: Maximum number of jobs.

        Returns:
            Parsed job candidates, as :class:`ListedJobs` if the list endpoint stated the
            whole board. If the list request fails, they carry titles only.

        Raises:
            SourceAdapterError: If the page request fails, or if the page lists no
                posting and the list request fails.
        """

        html = await self._request_html(base_url, timeout_seconds, self._user_agent)
        jobs = self._parse_html(base_url, html, max_jobs)
        if max_jobs <= 0:
            return jobs
        hosted = self._board_api_url(base_url)
        api_url = hosted if jobs else self._whole_board_api_url(base_url)
        if api_url is None:
            if hosted is not None:
                logger.warning("board_filter_unsupported adapter=%s", self.adapter_name)
            return jobs
        cancelled = CANCEL_CHECK.get()
        if cancelled is not None and await cancelled():
            return jobs
        stop = threading.Event()
        try:
            async with asyncio.timeout(timeout_seconds):
                body = await self._request_board(api_url, timeout_seconds)
                # Decoding and cleaning a large board takes a while: keep the event loop free.
                return await asyncio.to_thread(self._merge, base_url, jobs, body, max_jobs, stop)
        except (SourceAdapterError, TimeoutError) as exc:
            reason = str(exc) or f"reading {api_url} took longer than {timeout_seconds:g} seconds"
            if not jobs:
                raise SourceAdapterError(reason) from exc
            logger.warning(
                "descriptions_unavailable adapter=%s error=%s", self.adapter_name, reason
            )
            return jobs
        finally:
            stop.set()  # A thread cannot be cancelled; it checks this and ends by itself.

    async def _request_board(self, api_url: str, timeout_seconds: float) -> bytes:
        """Fetch a list response of limited size.

        Returns:
            The body, as :class:`WholeResponse` unless it was redirected or is only a part.

        Raises:
            SourceAdapterError: If the request fails or the response is too large.
        """

        headers = {"User-Agent": self._user_agent, "Accept": "application/json"}
        body = bytearray()
        started_at = utc_now()
        try:
            async with (
                httpx.AsyncClient(
                    timeout=timeout_seconds, follow_redirects=True, headers=headers
                ) as client,
                client.stream("GET", api_url) as response,
            ):
                response.raise_for_status()
                async for chunk in response.aiter_bytes():
                    body += chunk
                    if len(body) > MAX_BOARD_RESPONSE_BYTES:
                        raise SourceAdapterError(
                            f"response is larger than {MAX_BOARD_RESPONSE_BYTES} bytes: {api_url}"
                        )
        except httpx.TimeoutException as exc:
            raise SourceAdapterError(f"request timed out for {api_url}") from exc
        except httpx.HTTPStatusError as exc:
            raise SourceAdapterError(
                f"http error {exc.response.status_code} for {api_url}"
            ) from exc
        except httpx.RequestError as exc:
            raise SourceAdapterError(f"request failed for {api_url}: {exc!s}") from exc
        age = response.headers.get("age", "0")
        if (
            response.status_code != httpx.codes.OK
            or response.history
            or "content-range" in response.headers
            or "link" in response.headers
            or not (age.isascii() and age.isdigit() and len(age) <= _MAX_AGE_DIGITS)
        ):
            return bytes(body)
        whole = WholeResponse(body)
        # A cached copy says what the board listed when the copy was made.
        whole.started_at = started_at - timedelta(seconds=int(age))
        whole.finished_at = utc_now()
        return whole

    def _merge(
        self,
        base_url: str,
        jobs: list[JobCandidate],
        body: bytes,
        max_jobs: int,
        stop: threading.Event,
    ) -> list[JobCandidate]:
        """Describe the page's jobs, or list the board's own when the page had none.

        Raises:
            SourceAdapterError: If the response is not the expected JSON, or ``stop`` is set.
        """

        def check(item: Any = None) -> Any:
            if stop.is_set():
                raise SourceAdapterError(f"reading the job list of {base_url} was stopped")
            return item

        try:
            # A Python hook also makes the C decoder release the interpreter lock regularly.
            document = json.loads(body, object_hook=check)
        except (ValueError, RecursionError) as exc:
            raise SourceAdapterError(f"invalid JSON in the job list of {base_url}") from exc
        postings = []
        for record in self._board_records(document):
            check()
            try:
                posting = self._board_posting(base_url, record)
            except ValueError:  # for example a link such as "https://[bad"
                continue
            if posting is not None:
                postings.append(posting)
        by_id: dict[str, list[BoardPosting]] = {}
        for posting in postings:
            by_id.setdefault(posting.external_id, []).append(posting)
        described = []
        for job in jobs or self._listed(postings, max_jobs):
            check()
            described.append(self._described(base_url, job, by_id.get(job.external_id or "", [])))
        board_list = self._board_list(base_url, jobs, body, document, postings)
        return described if board_list is None else ListedJobs(described, board_list)

    def _listed(self, postings: Iterable[BoardPosting], max_jobs: int) -> list[JobCandidate]:
        """Turn the first ``max_jobs`` distinct postings into candidates."""

        jobs: dict[str, JobCandidate] = {}
        for posting in postings:
            if len(jobs) >= max_jobs:
                break
            jobs.setdefault(
                posting.url,
                JobCandidate(
                    external_id=posting.external_id,
                    title=posting.title,
                    location=posting.location,
                    company=posting.company,
                    url=posting.url,
                    raw={"source": self.adapter_name},
                ),
            )
        return list(jobs.values())

    def _described(
        self, base_url: str, job: JobCandidate, same_id: list[BoardPosting]
    ) -> JobCandidate:
        """Add the description, and the pay it states, of the posting that is ``job``."""

        posting = self._posting_of(base_url, job, same_id)
        if posting is None:
            return job
        if job.url == posting.vendor_url:
            job = replace(job, url=posting.url)
        text = description_text("\n<br>".join(posting.markup))
        if not text:
            return job
        return replace(
            job,
            raw={**(job.raw or {}), "description": text[:MAX_DESCRIPTION_CHARS].rstrip()},
            # Pay is often stated last, so it is read before the text is cut.
            compensation=job.compensation or compensation_from_text(text),
        )

    def _posting_of(
        self, base_url: str, job: JobCandidate, same_id: list[BoardPosting]
    ) -> BoardPosting | None:
        """The one posting that is certainly ``job``, if any.

        An id can repeat on another company's board, and a page can link to such a board,
        so the job's link must also belong to this board.
        """

        if len({posting.markup for posting in same_id}) != 1:
            return None
        try:
            boards = {self._tenant(base_url), *(self._tenant(item.vendor_url) for item in same_id)}
            return same_id[0] if self._tenant(job.url) in boards else None
        except ValueError:
            return None


def board_token(base_url: str) -> str | None:
    """First path segment of a board URL, percent-encoded for use in an API path.

    Args:
        base_url: Board URL such as ``https://jobs.ashbyhq.com/acme``.

    Returns:
        The encoded segment, or None without one (``.`` and ``..`` are not boards).
    """

    segments = [part for part in urlsplit(base_url).path.split("/") if part]
    return encode_token(unquote(segments[0])) if segments else None


def board_company(base_url: str, board_host: str) -> str:
    """Name the employer: the board's name on ``board_host``, else the site's host.

    Every company shares the host of such boards, so the host would make equal titles of
    two companies look like one job.
    """

    segments = [part for part in urlsplit(base_url).path.split("/") if part]
    if segments and (urlsplit(base_url).hostname or "").lower() == board_host:
        return unquote(segments[0])
    return company_from_url(base_url)


def encode_token(token: str) -> str | None:
    """Percent-encode a board name for an API path; None if it cannot name a board."""

    return quote(token, safe="") if token.strip(". ") else None


def records(document: object, key: str | None = None) -> list[dict[str, object]]:
    """Return the posting objects of a list response.

    Args:
        document: Decoded response.
        key: Member that holds the list, or None when the response is the list.

    Returns:
        The objects of the list; other items are dropped.

    Raises:
        SourceAdapterError: If there is no such list.
    """

    items = document.get(key) if key is not None and isinstance(document, dict) else document
    if not isinstance(items, list):
        raise SourceAdapterError("the job list response has an unexpected shape")
    return [item for item in items if isinstance(item, dict)]


def text_field(value: object) -> str | None:
    """Clean a one-line value, or None when it is not a string or is blank."""

    if not isinstance(value, str):
        return None
    return " ".join(printable(value).split())[:_MAX_FIELD_CHARS] or None


def _is_identity(value: object, max_chars: int) -> TypeGuard[str]:
    """Whether an id or link can be stored as it is; changing it would name another job."""

    return isinstance(value, str) and 0 < len(value) <= max_chars and value.isprintable()


def build_posting(
    *,
    external_id: object,
    title: object,
    url: object,
    location: object,
    company: object,
    markup: Iterable[object],
    remote: bool = False,
    page_url: str | None = None,
) -> BoardPosting | None:
    """Build a posting from response values, or None without an id, title or web link.

    ``page_url`` is the link on the board page, if it differs from the response's ``url``:
    a job must keep one link, whichever of the two listed it.
    """

    title_text = text_field(title)
    if title_text is None or not _is_identity(external_id, _MAX_ID_CHARS):
        return None
    if not _is_identity(url, _MAX_URL_CHARS) or not _is_identity(page_url or url, _MAX_URL_CHARS):
        return None
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    place = text_field(location)
    return BoardPosting(
        external_id=external_id,
        title=title_text,
        url=page_url or url,
        vendor_url=url,
        location=mark_remote(place) if remote else place,
        company=text_field(company),
        markup=tuple(part for part in markup if isinstance(part, str)),
    )
