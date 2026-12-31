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
from abc import abstractmethod
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace
from urllib.parse import quote, unquote, urlsplit

import httpx

from autoapply_agent.adapters.base import (
    CareerSourceAdapter,
    JobCandidate,
    SourceAdapterError,
    mark_remote,
)
from autoapply_agent.adapters.description import (
    MAX_DESCRIPTION_CHARS,
    description_text,
    printable,
)
from autoapply_agent.services.compensation import compensation_from_text

logger = logging.getLogger(__name__)

MAX_BOARD_RESPONSE_BYTES = 32 * 1024 * 1024
"""Largest decompressed list response that is read (a board of 875 jobs measured 15 MB)."""
_MAX_FIELD_CHARS = 256
_MAX_URL_CHARS = 1024


@dataclass(slots=True, frozen=True)
class BoardPosting:
    """One posting of a list response; ``markup`` holds its description parts as HTML."""

    external_id: str
    title: str
    url: str
    location: str | None
    company: str | None
    markup: tuple[str, ...]


class BoardApiAdapter(CareerSourceAdapter):
    """Board-page adapter that also reads the vendor's list endpoint.

    The page stays the source of titles, links, locations and ids, so jobs keep their
    identity. The list endpoint adds the description and the pay it states. When the page
    lists no posting, because the board is drawn by JavaScript, the postings themselves
    come from the endpoint.
    """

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

    @abstractmethod
    def _board_postings(self, base_url: str, document: object) -> Iterator[BoardPosting]:
        """Read the postings of a decoded list response, skipping unusable ones."""

    async def fetch_jobs(
        self, base_url: str, timeout_seconds: float, max_jobs: int
    ) -> list[JobCandidate]:
        """Fetch a board's jobs, with descriptions where the list endpoint has them.

        Args:
            base_url: Board URL.
            timeout_seconds: Timeout of the page request, and total time allowed for the
                list request.
            max_jobs: Maximum number of jobs.

        Returns:
            Parsed job candidates. If the list request fails, they carry titles only.

        Raises:
            SourceAdapterError: If the page request fails, or if the page lists no
                posting and the list request fails.
        """

        html = await self._request_html(base_url, timeout_seconds, self._user_agent)
        jobs = self._parse_html(base_url, html, max_jobs)
        api_url = self._board_api_url(base_url)
        if api_url is None or max_jobs <= 0:
            return jobs
        try:
            document = await self._request_board(api_url, timeout_seconds)
            postings = list(self._board_postings(base_url, document))
        except SourceAdapterError as exc:
            if not jobs:
                raise
            logger.warning("descriptions_unavailable adapter=%s error=%s", self.adapter_name, exc)
            return jobs
        if not jobs:
            jobs = self._listed(postings, max_jobs)
        # Cleaning up to max_jobs descriptions takes a while; keep the event loop free.
        return await asyncio.to_thread(self._described, jobs, postings)

    async def _request_board(self, api_url: str, timeout_seconds: float) -> object:
        """Fetch and decode a list response within a total time and size.

        Raises:
            SourceAdapterError: If the request fails or the response is unusable.
        """

        headers = {"User-Agent": self._user_agent, "Accept": "application/json"}
        body = bytearray()
        try:
            async with (
                asyncio.timeout(timeout_seconds),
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
        except (TimeoutError, httpx.TimeoutException) as exc:
            raise SourceAdapterError(f"request timed out for {api_url}") from exc
        except httpx.HTTPStatusError as exc:
            raise SourceAdapterError(
                f"http error {exc.response.status_code} for {api_url}"
            ) from exc
        except httpx.RequestError as exc:
            raise SourceAdapterError(f"request failed for {api_url}: {exc!s}") from exc
        try:
            return json.loads(body)
        except (ValueError, RecursionError) as exc:
            raise SourceAdapterError(f"invalid JSON from {api_url}") from exc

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

    @staticmethod
    def _described(jobs: list[JobCandidate], postings: list[BoardPosting]) -> list[JobCandidate]:
        """Add each job's description, and the pay it states, matched by posting id."""

        markup = {posting.external_id: posting.markup for posting in postings}
        described = []
        for job in jobs:
            text = description_text("\n<br>".join(markup.get(job.external_id or "", ())))
            if text:
                # Pay is often stated last, so it is read before the text is cut.
                job = replace(
                    job,
                    raw={
                        **(job.raw or {}),
                        "description": text[:MAX_DESCRIPTION_CHARS].rstrip(),
                    },
                    compensation=job.compensation or compensation_from_text(text),
                )
            described.append(job)
        return described


def board_token(base_url: str) -> str | None:
    """First path segment of a board URL, percent-encoded for use in an API path.

    Args:
        base_url: Board URL such as ``https://jobs.ashbyhq.com/acme``.

    Returns:
        The encoded segment, or None without one (``.`` and ``..`` are not boards).
    """

    segments = [part for part in urlsplit(base_url).path.split("/") if part]
    return encode_token(unquote(segments[0])) if segments else None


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


def build_posting(
    *,
    external_id: object,
    title: object,
    url: object,
    location: object,
    company: object,
    markup: Iterable[object],
    remote: bool = False,
) -> BoardPosting | None:
    """Build a posting from response values, or None without an id, title or web link."""

    title_text = text_field(title)
    if not isinstance(external_id, str) or not external_id or title_text is None:
        return None
    if not isinstance(url, str) or len(url) > _MAX_URL_CHARS:
        return None
    try:
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            return None
    except ValueError:
        return None
    place = text_field(location)
    return BoardPosting(
        external_id=external_id,
        title=title_text,
        url=url,
        location=mark_remote(place) if remote else place,
        company=text_field(company),
        markup=tuple(part for part in markup if isinstance(part, str)),
    )
