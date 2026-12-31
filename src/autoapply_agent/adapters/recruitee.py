"""Recruitee public careers site adapter.

Recruitee (``{company}.recruitee.com``) is a widely adopted applicant tracking
system. Its public careers site renders each posting as an anchor whose href
follows the ``/o/{slug}`` shape, where ``slug`` is the offer's stable,
human-readable identifier (a lowercase, hyphenated token). This adapter targets
that structure with a primary CSS selector and a resilient fallback that
recognises posting anchors purely by their URL shape, mirroring the greenhouse,
lever, ashby, and workable adapters. A site drawn by JavaScript has no such anchors;
its postings then come from the public Careers Site API, which also supplies every
description.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from urllib.parse import quote, urljoin, urlparse

from bs4 import BeautifulSoup

from autoapply_agent.adapters.base import (
    JobCandidate,
    company_from_url,
    find_location_text,
    is_host_or_subdomain,
)
from autoapply_agent.adapters.board_api import (
    BoardApiAdapter,
    BoardPosting,
    build_posting,
    records,
)

_SLUG_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]*$")
_CONTAINER_CLASS_PATTERN = re.compile("offer|job|opening", re.IGNORECASE)


class RecruiteeAdapter(BoardApiAdapter):
    """Fetch jobs from public Recruitee careers site pages."""

    adapter_name = "recruitee"

    def _parse_html(self, base_url: str, html: str, max_jobs: int) -> list[JobCandidate]:
        """Parse Recruitee careers HTML into job candidates.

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
                    raw={"source": "recruitee"},
                )
            )
            if len(jobs) >= max_jobs:
                break

        return jobs

    def _board_api_url(self, base_url: str) -> str | None:
        """Careers Site API of a site hosted on ``{company}.recruitee.com``."""

        host = (urlparse(base_url).hostname or "").lower()
        if host in ("recruitee.com", "www.recruitee.com") or not is_host_or_subdomain(
            host, "recruitee.com"
        ):
            return None
        return f"https://{host}/api/offers/"

    def _is_board_path(self, segments: list[str]) -> bool:
        """The site's home page lists every job, also in another language (``/l/de``)."""

        return not segments or (len(segments) == 2 and segments[0] == "l")

    def _tenant(self, url: str) -> str:
        """Name the site by its host: every company has its own."""

        return (urlparse(url).hostname or "").lower()

    def _board_records(self, document: object) -> list[dict[str, object]]:
        """Return the ``offers`` of a Careers Site API response."""

        return records(document, "offers")

    def _board_posting(self, base_url: str, record: dict[str, object]) -> BoardPosting | None:
        """Read one published offer; description and requirements are two fields.

        ``careers_url`` can name the company's own domain. The link on the hosted site
        leads there too, and it is the one that a page of that site has.
        """

        slug = record.get("slug")
        if record.get("status") not in (None, "published") or not isinstance(slug, str):
            return None
        return build_posting(
            external_id=slug,
            title=record.get("title"),
            url=record.get("careers_url"),
            page_url=f"https://{(urlparse(base_url).hostname or '').lower()}/o/{quote(slug)}",
            location=record.get("location"),
            company=company_from_url(base_url),
            markup=[record.get("description"), record.get("requirements")],
            remote=record.get("remote") is True,
        )

    @classmethod
    def _is_posting_href(cls, href: str | None) -> bool:
        """Report whether an href points at a Recruitee posting.

        Recruitee posting URLs carry an ``/o/{slug}`` path segment pair, where
        ``slug`` is a lowercase, hyphenated identifier. Careers-site navigation
        links (about, teams, external redirects) never match that shape.

        Args:
            href: Candidate href value.

        Returns:
            True when the URL exposes an ``/o/{slug}`` segment pair.
        """

        return cls._extract_external_id(href) is not None

    @staticmethod
    def _extract_external_id(job_url: str | None) -> str | None:
        """Extract the posting slug from a Recruitee URL.

        Args:
            job_url: Recruitee job URL or href.

        Returns:
            Slug string when the ``/o/{slug}`` shape is present.
        """

        if not job_url:
            return None
        parts = [part for part in urlparse(job_url).path.split("/") if part]
        for index, part in enumerate(parts[:-1]):
            if part == "o":
                candidate = parts[index + 1]
                if _SLUG_PATTERN.match(candidate):
                    return candidate
        return None

    @staticmethod
    def _extract_location(anchor: object) -> str | None:
        """Resolve a posting location from an anchor's surrounding markup.

        Recruitee groups a posting's metadata (department, location) alongside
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
