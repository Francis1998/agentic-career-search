"""Generic schema.org JobPosting adapter driven by embedded JSON-LD.

Most modern applicant tracking systems (Greenhouse, Lever, Ashby,
SmartRecruiters, Workable, ...) emit `schema.org/JobPosting` structured data in
``<script type="application/ld+json">`` blocks so their postings surface in
Google Jobs. Parsing that standardized payload gives a single, vendor-neutral
adapter that works against any board publishing the contract, instead of one
bespoke DOM scraper per provider.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Iterable, Iterator
from html import unescape
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup
from pydantic import AnyHttpUrl

from autoapply_agent.adapters.base import CareerSourceAdapter, JobCandidate, company_from_url
from autoapply_agent.services.compensation import (
    Compensation,
    compensation_from_monetary_amount,
    compensation_from_text,
)

_JOB_POSTING_TYPE = "JobPosting"
_TELECOMMUTE = "TELECOMMUTE"
_ADDRESS_FIELDS = ("addressLocality", "addressRegion", "addressCountry")
MAX_DESCRIPTION_CHARS = 10_000
"""Characters of a posting's description kept in ``Job.raw["description"]``."""
_MAX_DESCRIPTION_HTML_CHARS = 200_000
_ESCAPED_TAG = re.compile(r"&(?:amp;)*lt;/?[a-z]", re.IGNORECASE)
_BLOCK_TAGS = (
    *("p", "br", "li", "ul", "ol", "div", "section", "article", "table", "tr", "td", "th"),
    *("h1", "h2", "h3", "h4", "h5", "h6"),
)


class JsonLdAdapter(CareerSourceAdapter):
    """Extract job candidates from schema.org JobPosting JSON-LD blocks."""

    adapter_name = "jsonld"

    def __init__(self, user_agent: str) -> None:
        """Create adapter instance.

        Args:
            user_agent: HTTP user agent string.
        """

        self._user_agent = user_agent

    async def fetch_jobs(
        self, base_url: str, timeout_seconds: float, max_jobs: int
    ) -> list[JobCandidate]:
        """Fetch a page and parse embedded JobPosting JSON-LD.

        Args:
            base_url: Source URL.
            timeout_seconds: Request timeout in seconds.
            max_jobs: Maximum number of jobs.

        Returns:
            Parsed job candidates.
        """

        html = await self._request_html(base_url, timeout_seconds, self._user_agent)
        return self._parse_html(base_url, html, max_jobs)

    def _parse_html(self, base_url: str, html: str, max_jobs: int) -> list[JobCandidate]:
        """Parse JobPosting JSON-LD blocks from page HTML.

        Malformed JSON-LD blocks are skipped so a single invalid script does not
        discard valid postings elsewhere on the page.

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
        jobs: list[JobCandidate] = []
        seen_keys: set[tuple[str, str]] = set()
        for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
            raw_text = script.string or script.get_text()
            if not raw_text or not raw_text.strip():
                continue
            try:
                document = json.loads(raw_text)
            except (json.JSONDecodeError, ValueError):
                continue

            for node in self._iter_job_postings(document):
                candidate = self._build_candidate(base_url, node)
                if candidate is None:
                    continue
                # Postings that omit their own ``url`` all fall back to
                # ``base_url``; keying dedup solely on the URL would collapse
                # such distinct postings into one. A posting that carries its
                # own URL is still deduplicated by that URL alone (the URL is
                # the posting identity), while url-less postings are kept apart
                # by title so genuinely distinct roles all survive.
                dedup_key = (
                    (candidate.url, "")
                    if candidate.url != base_url
                    else (base_url, candidate.title)
                )
                if dedup_key in seen_keys:
                    continue
                seen_keys.add(dedup_key)
                jobs.append(candidate)
                if len(jobs) >= max_jobs:
                    return jobs

        return jobs

    @classmethod
    def _iter_job_postings(cls, node: object) -> Iterator[dict[str, object]]:
        """Yield JobPosting dicts from an arbitrarily nested JSON-LD document.

        Handles bare objects, arrays of postings, ``@graph`` containers, and
        ``ItemList`` wrappers by descending into non-JobPosting containers.

        Args:
            node: Any decoded JSON-LD fragment.

        Yields:
            Objects whose ``@type`` is (or contains) ``JobPosting``.
        """

        if isinstance(node, list):
            for item in node:
                yield from cls._iter_job_postings(item)
            return
        if not isinstance(node, dict):
            return
        if cls._is_job_posting(node):
            yield node
            return
        for key, value in node.items():
            if key == "@type":
                continue
            if isinstance(value, (list, dict)):
                yield from cls._iter_job_postings(value)

    @classmethod
    def _is_job_posting(cls, node: dict[str, object]) -> bool:
        """Report whether a JSON-LD object declares the JobPosting type.

        A ``@type`` may be expressed as the bare term (``JobPosting``), a
        fully-qualified IRI (``https://schema.org/JobPosting``), or a
        context-prefixed CURIE (``schema:JobPosting``); all three are valid
        schema.org expressions of the same type, so each must be recognised to
        avoid silently dropping otherwise valid postings.

        Args:
            node: Decoded JSON-LD object.

        Returns:
            True when ``@type`` equals or includes ``JobPosting``.
        """

        node_type = node.get("@type")
        if isinstance(node_type, str):
            return cls._type_term(node_type) == _JOB_POSTING_TYPE
        if isinstance(node_type, list):
            return any(
                isinstance(item, str) and cls._type_term(item) == _JOB_POSTING_TYPE
                for item in node_type
            )
        return False

    @staticmethod
    def _type_term(node_type: str) -> str:
        """Reduce a JSON-LD ``@type`` value to its bare local term.

        The local term is the segment after the final ``/`` (IRI form) or ``:``
        (CURIE form), so ``https://schema.org/JobPosting`` and
        ``schema:JobPosting`` both reduce to ``JobPosting`` while a bare term is
        returned unchanged.

        Args:
            node_type: A single ``@type`` string value.

        Returns:
            The local term with surrounding whitespace stripped.
        """

        term = node_type.strip()
        for separator in ("/", ":"):
            term = term.rsplit(separator, 1)[-1]
        return term

    @classmethod
    def _build_candidate(cls, base_url: str, node: dict[str, object]) -> JobCandidate | None:
        """Build a JobCandidate from a JobPosting object.

        Args:
            base_url: Source URL used for relative URL resolution and fallbacks.
            node: Decoded JobPosting object.

        Returns:
            JobCandidate when a usable title is present, else None.
        """

        title = node.get("title")
        if not isinstance(title, str) or not title.strip():
            return None

        office = cls._extract_location(node.get("jobLocation"))
        regions = cls._extract_regions(node.get("applicantLocationRequirements"))
        location = (
            cls._remote_location(office, regions)
            if cls._is_remote_posting(node, regions)
            else office
        )

        company = cls._extract_company(node.get("hiringOrganization")) or company_from_url(base_url)

        raw: dict[str, object] = {"source": "jsonld"}
        description = cls._extract_description(node.get("description"))
        if description:
            raw["description"] = description

        return JobCandidate(
            external_id=cls._extract_identifier(node.get("identifier")),
            title=title.strip(),
            location=location,
            company=company,
            url=cls._posting_url(base_url, node.get("url")),
            raw=raw,
            compensation=cls._extract_compensation(node),
        )

    @classmethod
    def _extract_description(cls, value: object) -> str:
        """Reduce a posting's description to bounded plain text.

        Resume matching and the skill-demand report read this text. HTML is dropped, one
        line is kept per paragraph or list item, and characters that JSON responses or
        PostgreSQL cannot carry (control characters, unpaired surrogates) are removed.

        Args:
            value: Raw ``description`` value: text or a list of texts, often HTML.

        Returns:
            At most ``MAX_DESCRIPTION_CHARS`` characters, or an empty string.
        """

        markup = "\n".join(cls._texts(value))[:_MAX_DESCRIPTION_HTML_CHARS]
        for _ in range(3):  # Boards escape the HTML once, sometimes twice.
            if not _ESCAPED_TAG.search(markup):
                break
            markup = unescape(markup)
        soup = BeautifulSoup(f"<div>{markup}</div>", "html.parser")
        for hidden in soup(["script", "style"]):
            hidden.decompose()
        for block in soup(_BLOCK_TAGS):
            block.insert_before("\n")
            block.append("\n")
        text = soup.get_text()
        printable = "".join(
            char
            for char in text
            if char.isspace() or unicodedata.category(char) not in ("Cc", "Cs")
        )
        lines = (" ".join(line.split()) for line in printable.split("\n"))
        return "\n".join(line for line in lines if line)[:MAX_DESCRIPTION_CHARS].rstrip()

    @staticmethod
    def _posting_url(base_url: str, value: object) -> str:
        """Resolve the first posting link (text or a JSON-LD IRI reference)."""

        for item in value if isinstance(value, list) else [value]:
            ref = item.get("@id") if isinstance(item, dict) else item
            if not isinstance(ref, str):
                continue
            ref = ref.strip()
            if not ref or ref.startswith("_:"):
                continue
            try:
                reference = urlsplit(ref)
                if reference.scheme or ref.startswith("//"):
                    # An explicit authority must not borrow the board's host.
                    if not reference.hostname:
                        continue
                    _ = reference.port  # urlsplit validates the supplied port on access.
                url = urljoin(base_url, ref)
                # Validate without reserializing: the joined spelling is the job's identity.
                AnyHttpUrl(url)
                return url
            except ValueError:
                continue
        return base_url

    @classmethod
    def _extract_compensation(cls, node: dict[str, object]) -> Compensation | None:
        """Read the posting's pay: ``baseSalary`` first, else a range in ``description``.

        ``baseSalary`` is a schema.org ``MonetaryAmount``; its currency falls back to
        the posting's ``salaryCurrency``. ``estimatedSalary`` is a third-party estimate,
        not the employer's pay, so it is ignored. The description is HTML (often
        entity-escaped) and is reduced to text by the extractor.

        Args:
            node: Decoded JobPosting object.

        Returns:
            The pay range, or None when the posting states none unambiguously.
        """

        structured = compensation_from_monetary_amount(
            node.get("baseSalary"), default_currency=node.get("salaryCurrency")
        )
        if structured is not None:
            return structured
        descriptions = cls._texts(node.get("description"))
        return compensation_from_text("\n".join(descriptions)) if descriptions else None

    @classmethod
    def _is_remote_posting(cls, node: dict[str, object], regions: list[str]) -> bool:
        """Report whether a posting can be done fully remotely.

        Google's work-from-home markup sets ``jobLocationType: TELECOMMUTE``, also when
        the job can alternatively be done at the office given in ``jobLocation``, and
        still accepts the older ``jobLocation.additionalProperty`` ``TELECOMMUTE``.
        ``TELECOMMUTE`` means 100% remote, so hybrid and on-site postings never carry
        it. schema.org's own example marks a telecommute job with
        ``applicantLocationRequirements`` alone, so remote-eligible regions count as
        remote too when the posting lists no ``jobLocation`` at all (a Place is an
        office even when no address can be read from it) and declares no
        ``jobLocationType``.

        Args:
            node: Decoded JobPosting object.
            regions: Remote-eligible regions from ``applicantLocationRequirements``.

        Returns:
            True when the posting is remote (possibly besides an office option).
        """

        job_location_type = node.get("jobLocationType")
        if cls._is_remote(job_location_type):
            return True
        job_location = node.get("jobLocation")
        if cls._has_telecommute_property(job_location):
            return True
        return bool(regions) and cls._is_blank(job_location) and not cls._texts(job_location_type)

    @classmethod
    def _is_remote(cls, job_location_type: object) -> bool:
        """Report whether a ``jobLocationType`` value denotes a remote role.

        JSON-LD permits any property to be expressed either as a scalar or as an
        array of values, so ``TELECOMMUTE`` may arrive as the bare string, an
        IRI (``https://schema.org/Telecommute``), a CURIE
        (``schema:Telecommute``), or wrapped in a list. All forms must be
        recognised via the same local-term reduction used for ``@type``.

        Args:
            job_location_type: Raw ``jobLocationType`` value from a posting.

        Returns:
            True when any value's local term equals ``TELECOMMUTE``
            (case-insensitive).
        """

        return any(
            cls._type_term(value).upper() == _TELECOMMUTE for value in cls._texts(job_location_type)
        )

    @classmethod
    def _has_telecommute_property(cls, job_location: object) -> bool:
        """Report whether a ``jobLocation`` carries the legacy ``TELECOMMUTE`` flag.

        Google's original markup flagged work-from-home jobs on the Place itself,
        ``"additionalProperty": {"@type": "PropertyValue", "value": "TELECOMMUTE"}``,
        and still supports that form next to ``jobLocationType``.

        Args:
            job_location: A ``Place`` object or list of ``Place`` objects.

        Returns:
            True when a Place has an ``additionalProperty`` valued ``TELECOMMUTE``.
        """

        places = job_location if isinstance(job_location, list) else [job_location]
        for place in places:
            if not isinstance(place, dict):
                continue
            properties = place.get("additionalProperty")
            for item in properties if isinstance(properties, list) else [properties]:
                if isinstance(item, dict) and cls._is_remote(item.get("value")):
                    return True
        return False

    @classmethod
    def _extract_regions(cls, requirements: object) -> list[str]:
        """Collect the remote-eligible regions named by ``applicantLocationRequirements``.

        Args:
            requirements: An ``AdministrativeArea`` (``Country``, ``State``, ...)
                object, its name as text, or a list of either.

        Returns:
            Region names in document order, without blanks or duplicates.
        """

        items = requirements if isinstance(requirements, list) else [requirements]
        names = [
            name
            for item in items
            for name in cls._texts(item.get("name") if isinstance(item, dict) else item)
        ]
        return cls._unique(names)

    @classmethod
    def _remote_location(cls, office: str | None, regions: list[str]) -> str:
        """Fold remote status into the location, as ``Remote - London`` on Lever boards.

        Args:
            office: Location resolved from ``jobLocation``, if any.
            regions: Remote-eligible regions from ``applicantLocationRequirements``.

        Returns:
            ``Remote - {office} / {regions...}``, ``Remote`` without any place, or the
            places alone when they already say remote.
        """

        places = " / ".join(cls._unique([office, *regions] if office else regions))
        if not places:
            return "Remote"
        if "remote" in places.casefold():
            return places
        return f"Remote - {places}"

    @staticmethod
    def _texts(value: object) -> list[str]:
        """Return the non-blank strings of a JSON-LD value given as text or a list."""

        items = value if isinstance(value, list) else [value]
        return [item.strip() for item in items if isinstance(item, str) and item.strip()]

    @classmethod
    def _is_blank(cls, value: object) -> bool:
        """Report whether a JSON-LD value is missing, empty or only blank text."""

        if isinstance(value, str):
            return not value.strip()
        if isinstance(value, list):
            return all(cls._is_blank(item) for item in value)
        return not value

    @staticmethod
    def _unique(values: Iterable[str]) -> list[str]:
        """Drop case-insensitive duplicates, keeping the first spelling and the order."""

        seen: set[str] = set()
        unique: list[str] = []
        for value in values:
            if value.casefold() not in seen:
                seen.add(value.casefold())
                unique.append(value)
        return unique

    @staticmethod
    def _extract_identifier(identifier: object) -> str | None:
        """Extract an external id from a schema.org identifier value.

        Args:
            identifier: Either a string or a ``PropertyValue`` object.

        Returns:
            Identifier string when present.
        """

        if isinstance(identifier, str):
            return identifier.strip() or None
        if isinstance(identifier, dict):
            value = identifier.get("value")
            if isinstance(value, (str, int)) and str(value).strip():
                return str(value).strip()
        return None

    @classmethod
    def _extract_company(cls, organization: object) -> str | None:
        """Extract a hiring organization name.

        JSON-LD permits any property to be expressed either as a scalar or as an
        array of values, so ``hiringOrganization`` may arrive as a bare string,
        an ``Organization`` object, or a (possibly single-element) list wrapping
        either form. All must be handled or a wrapped organization name is
        silently dropped and the posting falls back to the host-derived company.

        Args:
            organization: A string, an ``Organization`` object, or a list of
                such values.

        Returns:
            First resolvable company name, else None.
        """

        if isinstance(organization, list):
            for item in organization:
                resolved = cls._extract_company(item)
                if resolved:
                    return resolved
            return None
        if isinstance(organization, str):
            return organization.strip() or None
        if isinstance(organization, dict):
            name = organization.get("name")
            if isinstance(name, str) and name.strip():
                return name.strip()
        return None

    @classmethod
    def _extract_location(cls, job_location: object) -> str | None:
        """Extract a human-readable location from a jobLocation value.

        Args:
            job_location: A ``Place`` object or list of ``Place`` objects.

        Returns:
            First resolvable location string, else None.
        """

        if isinstance(job_location, list):
            for item in job_location:
                resolved = cls._place_to_string(item)
                if resolved:
                    return resolved
            return None
        return cls._place_to_string(job_location)

    @classmethod
    def _place_to_string(cls, place: object) -> str | None:
        """Convert a schema.org Place into a compact location string.

        JSON-LD permits any property as an array, so ``address`` may be a bare
        string, a ``PostalAddress`` object, or a (possibly single-element) list
        of those. All three shapes are resolved; the first usable entry wins.

        Args:
            place: A ``Place`` object.

        Returns:
            ``Locality, Region, Country`` style string when derivable.
        """

        if not isinstance(place, dict):
            return None
        return cls._address_to_string(place.get("address"))

    @classmethod
    def _address_to_string(cls, address: object) -> str | None:
        """Resolve a PostalAddress value that may be a string, object, or list.

        Args:
            address: A schema.org ``address`` property value.

        Returns:
            Compact location string when derivable, else None.
        """

        if isinstance(address, list):
            for item in address:
                resolved = cls._address_to_string(item)
                if resolved:
                    return resolved
            return None
        if isinstance(address, str):
            return address.strip() or None
        if not isinstance(address, dict):
            return None
        parts = [
            address[field].strip()
            for field in _ADDRESS_FIELDS
            if isinstance(address.get(field), str) and address[field].strip()
        ]
        return ", ".join(parts) or None
