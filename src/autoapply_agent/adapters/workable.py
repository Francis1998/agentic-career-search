"""Workable public job board adapter.

Workable (``apply.workable.com/{company}``) is a widely adopted applicant
tracking system. Its public board renders each posting as an anchor whose href
follows the ``/{company}/j/{shortcode}`` shape, where ``shortcode`` is the
posting's stable identifier (an uppercase alphanumeric token). This adapter
targets that structure with a primary CSS selector and a resilient fallback
that recognises posting anchors purely by their URL shape, mirroring the
greenhouse, lever, and ashby adapters. A board drawn by JavaScript has no such
anchors; its postings then come from Workable's public account endpoint, which also
supplies every description.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from autoapply_agent.adapters.base import (
    JobCandidate,
    company_from_url,
    find_location_text,
)
from autoapply_agent.adapters.board_api import (
    BoardApiAdapter,
    BoardPosting,
    board_token,
    build_posting,
    records,
)

_SHORTCODE_PATTERN = re.compile(r"^[0-9A-Z]{6,}$")
_CONTAINER_CLASS_PATTERN = re.compile("posting|job|opening", re.IGNORECASE)


class WorkableAdapter(BoardApiAdapter):
    """Fetch jobs from public Workable job board pages."""

    adapter_name = "workable"

    def _parse_html(self, base_url: str, html: str, max_jobs: int) -> list[JobCandidate]:
        """Parse Workable board HTML into job candidates.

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
        anchors = [
            anchor
            for anchor in soup.select("a[href]")
            if self._is_posting_href(self._normalize_href(anchor.get("href")))
        ]

        jobs: list[JobCandidate] = []
        seen_urls: set[str] = set()
        for anchor in anchors:
            href = self._normalize_href(anchor.get("href"))
            title = anchor.get_text(" ", strip=True)
            if not href or not title:
                continue
            absolute_url = urljoin(base_url, href)
            if absolute_url in seen_urls:
                continue
            seen_urls.add(absolute_url)

            jobs.append(
                JobCandidate(
                    external_id=self._extract_external_id(absolute_url),
                    title=title,
                    location=self._extract_location(anchor),
                    company=company_from_url(base_url),
                    url=absolute_url,
                    raw={"source": "workable"},
                )
            )
            if len(jobs) >= max_jobs:
                break

        return jobs

    def _board_api_url(self, base_url: str) -> str | None:
        """Public account endpoint; ``details=true`` is what adds the descriptions."""

        account = board_token(base_url)
        if (urlparse(base_url).hostname or "").lower() != "apply.workable.com" or account in (
            None,
            "api",
            "j",
        ):
            return None
        return f"https://www.workable.com/api/accounts/{account}?details=true"

    def _board_postings(self, base_url: str, document: object) -> Iterator[BoardPosting]:
        """Read the account's published jobs; the account names the employer."""

        jobs = records(document, "jobs")
        company = document.get("name") if isinstance(document, dict) else None
        for job in jobs:
            place = [job.get(part) for part in ("city", "state", "country")]
            posting = build_posting(
                external_id=job.get("shortcode"),
                title=job.get("title"),
                url=job.get("url"),
                location=", ".join(part for part in place if isinstance(part, str) and part),
                company=company or company_from_url(base_url),
                markup=[job.get("description")],
                remote=job.get("telecommuting") is True,
            )
            if posting is not None:
                yield posting

    @classmethod
    def _is_posting_href(cls, href: str | None) -> bool:
        """Report whether an href points at a Workable posting.

        Workable posting URLs carry a ``/j/{shortcode}`` path segment pair,
        where ``shortcode`` is an uppercase alphanumeric identifier. Board
        navigation links (about, departments, external redirects) never match
        that shape.

        Args:
            href: Candidate href value.

        Returns:
            True when the URL exposes a ``/j/{shortcode}`` segment pair.
        """

        return cls._extract_external_id(href) is not None

    @staticmethod
    def _extract_external_id(job_url: str | None) -> str | None:
        """Extract the posting shortcode from a Workable URL.

        Args:
            job_url: Workable job URL or href.

        Returns:
            Shortcode string when the ``/j/{shortcode}`` shape is present.
        """

        if not job_url:
            return None
        parts = [part for part in urlparse(job_url).path.split("/") if part]
        for index, part in enumerate(parts[:-1]):
            if part == "j":
                candidate = parts[index + 1]
                if _SHORTCODE_PATTERN.match(candidate):
                    return candidate
        return None

    @staticmethod
    def _extract_location(anchor: object) -> str | None:
        """Resolve a posting location from an anchor's surrounding markup.

        Workable groups a posting's metadata (department, location) alongside
        the title anchor. The location is looked up within the anchor's nearest
        posting container so a posting without its own location does not inherit
        a sibling's location.

        Args:
            anchor: BeautifulSoup anchor element for the posting.

        Returns:
            Location text when discoverable, else None.
        """

        return find_location_text(anchor, _CONTAINER_CLASS_PATTERN)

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
