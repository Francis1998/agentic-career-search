"""Greenhouse public board adapter."""

from __future__ import annotations

import re
from collections.abc import Sequence
from html import unescape
from urllib.parse import parse_qs, urljoin, urlparse

from bs4 import BeautifulSoup

from autoapply_agent.adapters.base import (
    JobCandidate,
    company_from_url,
    is_host_or_subdomain,
)
from autoapply_agent.adapters.board_api import (
    BoardApiAdapter,
    BoardPosting,
    build_posting,
    encode_token,
    records,
)

_BLOCK_NAME = r"/?(?:p|div|ul|ol|li|br|h[1-6]|table|section)\b"
_BLOCK = re.compile(rf"<{_BLOCK_NAME}", re.IGNORECASE)
_ESCAPED_BLOCK = re.compile(rf"&lt;{_BLOCK_NAME}", re.IGNORECASE)
_BOARD_URL = re.compile(
    r"https://(?:job-)?boards\.greenhouse\.io/"
    r"(?:(?!embed/?$)[\w-]+/?|embed/job_board/?\?for=[\w-]+)"
)
"""A Greenhouse board and nothing else: no job, department or other filter."""
_PAY_RANGE_BLOCK = re.compile(r"</div>\s*<div class=\"pay-range\">")
"""Greenhouse's pay block: the range's name in one ``div``, its amounts in the next."""


class GreenhouseAdapter(BoardApiAdapter):
    """Fetch jobs from public Greenhouse board pages, descriptions from the Job Board API."""

    adapter_name = "greenhouse"

    def _parse_html(self, base_url: str, html: str, max_jobs: int) -> list[JobCandidate]:
        """Parse Greenhouse HTML into job candidates.

        Args:
            base_url: Source URL.
            html: Page HTML body.
            max_jobs: Maximum number of jobs.

        Returns:
            Parsed jobs list.
        """

        if max_jobs <= 0:
            return []
        soup = BeautifulSoup(html, "html.parser")
        anchors = list(soup.select("div.opening a, section.opening a, a.opening, tr.job-post a"))
        if not anchors:
            fallback_anchors = list(soup.select("a[href]"))
            anchors = []
            for anchor in fallback_anchors:
                href = self._normalize_href(anchor.get("href"))
                if isinstance(href, str) and self._looks_like_posting_href(href):
                    anchors.append(anchor)

        jobs: list[JobCandidate] = []
        seen_urls: set[str] = set()
        for anchor in anchors:
            href = self._normalize_href(anchor.get("href"))
            # job-boards.greenhouse.io rows put the title and the location in sibling
            # paragraphs inside the posting anchor.
            title_node = anchor.select_one("p.body--medium")
            title = (title_node or anchor).get_text(" ", strip=True)
            if not href or not title:
                continue
            absolute_url = urljoin(base_url, href)
            if absolute_url in seen_urls:
                continue
            seen_urls.add(absolute_url)

            location_text = None
            location_node = anchor.select_one("p.body--metadata")
            opening_root = anchor.find_parent(class_="opening")
            if location_node is None and opening_root is not None:
                location_node = opening_root.select_one("span.location")
            if location_node is not None:
                location_text = location_node.get_text(" ", strip=True) or None

            jobs.append(
                JobCandidate(
                    external_id=self._extract_external_id(absolute_url),
                    title=title,
                    location=location_text,
                    company=self._company(base_url),
                    url=absolute_url,
                    raw={"source": "greenhouse"},
                )
            )
            if len(jobs) >= max_jobs:
                break

        return jobs

    def _board_api_url(self, base_url: str) -> str | None:
        """Job Board API list; ``content=true`` is what adds the descriptions."""

        token = encode_token(self._board_name(base_url) or "")
        if token is None:
            return None
        return f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true"

    def _is_board_path(self, segments: list[str]) -> bool:
        """Boards are ``/{board}`` or the embedded ``/embed/job_board``."""

        return len(segments) == 1 or segments == ["embed", "job_board"]

    def _tenant(self, url: str) -> str:
        """Name a hosted board by its board name, any other site by its host."""

        return (self._board_name(url) or urlparse(url).hostname or "").lower()

    def _is_whole_board(
        self, base_url: str, document: object, postings: list[BoardPosting]
    ) -> bool:
        """The Job Board API returns every job and states their number in ``meta.total``.

        A job can link to the company's own site, but not to another Greenhouse board.
        """

        if _BOARD_URL.fullmatch(base_url) is None or not isinstance(document, dict):
            return False
        meta, listed = document.get("meta"), document.get("jobs")
        total = meta.get("total") if isinstance(meta, dict) else None
        # ``type``, because True is an int as well.
        return (
            isinstance(listed, list)
            and type(total) is int
            and total == len(listed) == len(postings)
            and all(type(job.get("id")) is int for job in listed)
            and all(
                (self._board_name(posting.vendor_url) or self._board_name(base_url) or "").lower()
                == self._tenant(base_url)
                for posting in postings
            )
        )

    def _board_records(self, document: object) -> list[dict[str, object]]:
        """Return the ``jobs`` of a Job Board API response."""

        return records(document, "jobs")

    def _board_posting(self, base_url: str, record: dict[str, object]) -> BoardPosting | None:
        """Read one Job Board API job."""

        number, place, content = record.get("id"), record.get("location"), record.get("content")
        return build_posting(
            external_id=str(number) if isinstance(number, int) else number,
            title=record.get("title"),
            url=record.get("absolute_url"),
            location=place.get("name") if isinstance(place, dict) else None,
            company=self._company(base_url),
            markup=[self._content_markup(content)] if isinstance(content, str) else [],
        )

    @staticmethod
    def _content_markup(content: str) -> str:
        """Turn the API's ``content`` into HTML.

        It is HTML that was escaped, once on the boards checked and twice in Greenhouse's
        own documentation. A second round is needed only if the first one left escaped
        block elements and no real ones, so ``List&lt;String&gt;`` in a text stays as it is.

        A pay range is put on the line of its name (``US Salary Range: $90,000 - $120,000``),
        because an amount counts as pay only next to words that say so.
        """

        markup = unescape(content)
        if _ESCAPED_BLOCK.search(markup) and not _BLOCK.search(markup):
            markup = unescape(markup)
        return _PAY_RANGE_BLOCK.sub(": ", markup)

    @classmethod
    def _company(cls, base_url: str) -> str:
        """Name the employer: the board name on Greenhouse-hosted boards, else the host.

        Args:
            base_url: Source URL.

        Returns:
            Board name, or the host-based company identifier.
        """

        return cls._board_name(base_url) or company_from_url(base_url)

    @staticmethod
    def _board_name(base_url: str) -> str | None:
        """Name the board of a Greenhouse-hosted URL; None on self-hosted career sites.

        ``boards.greenhouse.io/gitlab``, ``job-boards.greenhouse.io/gitlab`` and the
        embed form ``boards.greenhouse.io/embed/job_board?for=gitlab`` all belong to
        ``gitlab``.

        Args:
            base_url: Source URL.

        Returns:
            Board name (Greenhouse calls it the board token).
        """

        parsed = urlparse(base_url)
        if not is_host_or_subdomain(parsed.hostname, "greenhouse.io"):
            return None
        board = parse_qs(parsed.query).get("for", [""])[0]
        segments = [part for part in parsed.path.split("/") if part]
        if not board and segments and segments[0] != "embed":
            board = segments[0]
        return board or None

    @staticmethod
    def _looks_like_posting_href(href: str) -> bool:
        """Report whether a fallback anchor href points at a Greenhouse posting.

        Greenhouse posting URLs expose a ``jobs`` path segment
        (``/{board}/jobs/{id}``) or a ``gh_jid`` query parameter (embedded
        boards). Matching the bare substring ``/job`` was too loose: careers
        navigation links such as ``/job_alerts`` or ``/jobseekers/faq`` contain
        it and surfaced as phantom job candidates. Requiring a whole ``jobs``
        path segment (or the ``gh_jid`` query parameter) keeps only true
        postings.

        Args:
            href: Candidate anchor href value.

        Returns:
            True when the href exposes a ``jobs`` path segment or ``gh_jid``.
        """

        parsed = urlparse(href)
        segments = [part for part in parsed.path.split("/") if part]
        if "jobs" in segments:
            return True
        return "gh_jid" in parse_qs(parsed.query)

    @staticmethod
    def _extract_external_id(job_url: str) -> str | None:
        """Extract external ID from Greenhouse URL/query.

        Args:
            job_url: Job posting URL.

        Returns:
            Parsed external job id when present.
        """

        parsed = urlparse(job_url)
        query_map = parse_qs(parsed.query)
        for key in ("gh_jid", "jid"):
            value = query_map.get(key)
            if value:
                return value[0]

        path_parts = [part for part in parsed.path.split("/") if part]
        if path_parts:
            trailing = path_parts[-1]
            if trailing.isdigit():
                return trailing
        return None

    @staticmethod
    def _normalize_href(href_value: str | Sequence[str] | None) -> str | None:
        """Normalize BeautifulSoup href values to a single URL string.

        Args:
            href_value: Href value that can be string, list-like, or missing.

        Returns:
            Normalized URL string when present.
        """

        if isinstance(href_value, str):
            return href_value
        if isinstance(href_value, Sequence):
            for item in href_value:
                if isinstance(item, str) and item:
                    return item
        return None
