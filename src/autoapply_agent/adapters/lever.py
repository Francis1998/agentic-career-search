"""Lever public postings adapter."""

from __future__ import annotations

import re
from collections.abc import Sequence
from html import escape
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from autoapply_agent.adapters.base import (
    JobCandidate,
    company_from_url,
    is_host_or_subdomain,
    mark_remote,
)
from autoapply_agent.adapters.board_api import (
    BoardApiAdapter,
    BoardPosting,
    board_token,
    build_posting,
    records,
)

_POSTING_ID_PATTERN = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)

_SITE_URL = re.compile(r"https://jobs\.(?:eu\.)?lever\.co/[\w.-]+/?")
"""A Lever site and nothing else: no posting, team, location or other filter."""


class LeverAdapter(BoardApiAdapter):
    """Fetch jobs from public Lever postings pages, descriptions from the Postings API."""

    adapter_name = "lever"
    _api_filters = frozenset({"location", "commitment", "team", "department", "level"})

    def _parse_html(self, base_url: str, html: str, max_jobs: int) -> list[JobCandidate]:
        """Parse Lever postings HTML.

        Args:
            base_url: Source URL.
            html: Page HTML content.
            max_jobs: Maximum number of jobs.

        Returns:
            Parsed jobs list.
        """

        if max_jobs <= 0:
            return []
        soup = BeautifulSoup(html, "html.parser")
        # Live boards render an Apply button linking to the posting URL itself before
        # the title anchor. Title anchors go first so URL de-duplication keeps them;
        # other non-Apply posting links follow, so postings without one still count.
        title_anchors = soup.select("div.posting a.posting-title")
        preferred = {id(anchor) for anchor in title_anchors}
        anchors = [
            *title_anchors,
            *(
                anchor
                for anchor in soup.select("div.posting a")
                if id(anchor) not in preferred
                and "posting-btn-submit" not in (anchor.get("class") or [])
            ),
        ]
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
            # The title anchor also wraps the categories (workplace, commitment,
            # location); the posting name alone is the title.
            title_node = anchor.select_one('[data-qa="posting-name"], h5')
            title = (title_node or anchor).get_text(" ", strip=True)
            if not href or not title:
                continue
            absolute_url = urljoin(base_url, href)
            if self._is_apply_link(absolute_url):
                continue
            if absolute_url in seen_urls:
                continue
            seen_urls.add(absolute_url)

            posting_root = anchor.find_parent(class_="posting")
            location_text = None
            if posting_root is not None:
                location_node = posting_root.select_one(
                    "span.sort-by-location"
                ) or posting_root.select_one("div.posting-categories")
                if location_node is not None:
                    location_text = location_node.get_text(" ", strip=True)
                workplace_node = posting_root.select_one(".workplaceTypes")
                if workplace_node is not None:
                    location_text = self._apply_workplace(
                        location_text, workplace_node.get_text(" ", strip=True)
                    )

            jobs.append(
                JobCandidate(
                    external_id=self._extract_external_id(absolute_url),
                    title=title,
                    location=location_text,
                    company=self._company(base_url),
                    url=absolute_url,
                    raw={"source": "lever"},
                )
            )
            if len(jobs) >= max_jobs:
                break

        return jobs

    def _board_api_url(self, base_url: str) -> str | None:
        """Postings API list of the site, on the instance (global or EU) that hosts it."""

        api_host = {"jobs.lever.co": "api.lever.co", "jobs.eu.lever.co": "api.eu.lever.co"}.get(
            (urlparse(base_url).hostname or "").lower()
        )
        site = board_token(base_url)
        if api_host is None or site is None:
            return None
        return f"https://{api_host}/v0/postings/{site}?mode=json"

    def _is_whole_board(
        self, base_url: str, document: object, postings: list[BoardPosting]
    ) -> bool:
        """The Postings API returns every public posting unless ``limit`` or ``skip`` is set."""

        site = self._tenant(base_url)
        return (
            _SITE_URL.fullmatch(base_url) is not None
            and isinstance(document, list)
            and len(document) == len(postings)
            and all(self._tenant(posting.vendor_url) == site for posting in postings)
        )

    def _board_records(self, document: object) -> list[dict[str, object]]:
        """Return the postings of a Postings API response, which is a plain list."""

        return records(document)

    def _board_posting(self, base_url: str, record: dict[str, object]) -> BoardPosting | None:
        """Read one posting: description, titled lists, closing text, pay text."""

        categories, sections = record.get("categories"), record.get("lists")
        markup = [record.get("description")]
        for section in sections if isinstance(sections, list) else []:
            if isinstance(section, dict):
                heading = section.get("text")
                markup.append(escape(heading) if isinstance(heading, str) else None)
                markup.append(section.get("content"))
        return build_posting(
            external_id=record.get("id"),
            title=record.get("text"),
            url=record.get("hostedUrl"),
            location=categories.get("location") if isinstance(categories, dict) else None,
            company=self._company(base_url),
            markup=[*markup, record.get("additional"), record.get("salaryDescription")],
            remote=record.get("workplaceType") == "remote",
        )

    @staticmethod
    def _apply_workplace(location: str | None, workplace: str) -> str | None:
        """Fold Lever's ``Remote`` workplace label into the posting location.

        Live boards render each posting's workplace type (the postings API's
        ``workplaceType``: ``remote``, ``hybrid``, ``onsite`` or ``unspecified``) as a
        label such as ``Remote —`` beside the location rather than in it, so a remote
        posting located ``London`` failed the remote rule behind the ``remote`` filter,
        the CSV ``remote`` column and the feed summary. Hybrid and on-site roles require
        office presence and keep their location; ``unspecified`` postings have no label.

        Args:
            location: Location text, possibly missing.
            workplace: Text of the posting's ``workplaceTypes`` label.

        Returns:
            ``Remote - {location}`` (or ``Remote``) for remote postings whose location
            does not already say remote, else ``location`` unchanged.
        """

        if workplace.strip(" \u00a0\u2014\u2013-").casefold() != "remote":
            return location
        return mark_remote(location)

    @staticmethod
    def _company(base_url: str) -> str:
        """Name the employer of a board: its token on ``jobs.lever.co/{company}``.

        Args:
            base_url: Source URL.

        Returns:
            Board token, or the host-based company identifier elsewhere.
        """

        parsed = urlparse(base_url)
        segments = [part for part in parsed.path.split("/") if part]
        if is_host_or_subdomain(parsed.hostname, "lever.co") and segments:
            return segments[0]
        return company_from_url(base_url)

    @classmethod
    def _looks_like_posting_href(cls, href: str) -> bool:
        """Report whether a fallback anchor href points at a Lever posting.

        Lever posting URLs follow the ``/{company}/{postingId}`` shape where
        ``postingId`` is a UUID (``jobs.lever.co/acme/2fc6...``); the path does
        not contain a ``jobs`` segment. The previous ``"/jobs/" in href``
        substring test therefore never matched real Lever postings when the
        primary ``div.posting`` selector was absent (for example, alternative or
        client-rendered board markup), silently dropping every posting. This
        recognises the true posting shape (a trailing UUID segment) while still
        accepting an explicit whole ``jobs`` path segment used by some embedded
        board variants.

        Args:
            href: Candidate anchor href value.

        Returns:
            True when the href exposes a trailing UUID segment or a ``jobs``
            path segment.
        """

        parts = [part for part in urlparse(href).path.split("/") if part]
        if not parts:
            return False
        if _POSTING_ID_PATTERN.match(parts[-1]):
            return True
        return "jobs" in parts

    @staticmethod
    def _is_apply_link(job_url: str) -> bool:
        """Report whether a Lever URL points at an apply action, not a posting.

        Lever list pages render an ``Apply`` button anchor inside each
        ``div.posting`` alongside the posting-title link. Its href is the
        posting URL with a trailing ``/apply`` segment. Treating it as a
        distinct posting produces a phantom job titled ``Apply`` that shares the
        real posting's location. Such anchors must be ignored.

        Args:
            job_url: Absolute candidate URL.

        Returns:
            True when the URL's final path segment is ``apply``.
        """

        parts = [part for part in urlparse(job_url).path.split("/") if part]
        return bool(parts) and parts[-1].lower() == "apply"

    @staticmethod
    def _extract_external_id(job_url: str) -> str | None:
        """Extract a stable external id from a Lever URL.

        Args:
            job_url: Lever job URL.

        Returns:
            External id string when inferable.
        """

        parsed = urlparse(job_url)
        parts = [part for part in parsed.path.split("/") if part]
        if not parts:
            return None
        return parts[-1]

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
