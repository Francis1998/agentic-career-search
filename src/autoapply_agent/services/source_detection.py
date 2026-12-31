"""Work out the source type and ``base_url`` of a job board from a pasted link.

Only the text of the link is read: nothing is requested, so a hostile link cannot make the
server call anything. A host has to equal one of the known board hosts, or be exactly one
label below a known domain; containing a known name is not enough. The query string is never
returned, stored or logged, because it can hold tokens. The one value read from it is
Greenhouse's ``for`` parameter, which is the public name of an embedded board.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass
from itertools import count
from typing import Literal
from urllib.parse import SplitResult, parse_qs, quote, unquote_to_bytes, urlsplit

from autoapply_agent.db.models import SourceType

MAX_URL_CHARS = 2048
MAX_COMPANY_CHARS = 80

_FORBIDDEN = re.compile(r"[\x00-\x20\x7f-\xa0\\]")
_HOST_WITHOUT_SCHEME = re.compile(r"[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+(?:[/?#]|$)")
_PLAIN_HOST = re.compile(r"[a-z0-9.-]{1,253}")
_LABEL = re.compile(r"(?!xn--)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_NAME = re.compile(r"[^\W_](?:[\w .&'+,()-]*[\w.+)])?", re.ASCII)
_JOB_ID = re.compile(
    r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"  # Lever, Ashby, Rippling
    r"|[0-9]{6,}(?:-.*)?"  # Greenhouse, SmartRecruiters
    r"|[0-9A-F]{10}"  # Workable
    r"|am9icG9zdD.*"  # Gem: "jobpost:" in base64
)
_COMEET_ID = re.compile(r"[0-9a-fA-F]{1,8}\.[0-9a-fA-F]{1,8}")
_LANGUAGE = re.compile(r"([a-z]{2})(?:-([a-z]{2}))?", re.IGNORECASE)
_WORKDAY_LANGUAGE = re.compile(r"[a-z]{2}(?:-[A-Za-z]{2})?")
_WORKDAY_WORDS = frozenset({"cxs", "details", "job", "jobs", "wday"})
_WORKDAY_HOST = re.compile(r"[a-z0-9-]+\.wd[0-9]{1,4}\.myworkdayjobs\.com")
_ICIMS_PORTAL = re.compile(r"(?:[a-z]*careers|jobs)-(?P<company>[a-z0-9-]+)")
_VENDOR_LABELS = frozenset(
    "about academy account accounts admin analytics api app assets auth billing blog cdn community "
    "content dashboard dev developer developers docs documentation download downloads email events "
    "files forum go help images info integrations kb knowledge landing learn learning legal login "
    "mail marketing marketplace media my newsroom oauth onboarding partner partners preview press "
    "resources sandbox secure security signin signup sso staging static status store support "
    "tracking trust webhooks www".split()
)
"""Subdomains that hold a vendor's own services, not the board of a company."""
_PATH_WORDS = frozenset(
    {"api", "application", "apply", "careers", "embed", "job", "jobs", "search"}
)
"""First path segments that are part of a board's own addresses, not a company."""


class InvalidLinkError(ValueError):
    """The text is not a link to a public web page. The message never repeats the text."""


_WARNINGS = {
    "rarely": "This adapter reads job links from the page's HTML. On most public boards tried on "
    "2026-12-31 that HTML held none, so a run can find nothing. Check the first run before you "
    "rely on this source.",
    "unconfirmed": "The address follows the adapter and its tests, but on 2026-12-31 no public "
    "board of this system could be read to confirm it. Check the first run before you rely on "
    "this source.",
}


@dataclass(frozen=True, slots=True)
class Evidence:
    """One part of the link and what it told us."""

    part: str
    value: str
    meaning: str


@dataclass(frozen=True, slots=True)
class Board:
    """A job board named by a link.

    ``key`` is equal for two links to the same board, however they are written.
    """

    source_type: SourceType
    system: str
    base_url: str
    company: str
    key: tuple[str, ...]
    decided_by: tuple[Evidence, ...]
    warning: str | None = None


@dataclass(frozen=True, slots=True)
class Detection:
    """What a link says: the boards it names, or the system whose link form it breaks."""

    host: str
    boards: tuple[Board, ...] = ()
    system: System | None = None


@dataclass(frozen=True, slots=True)
class _Link:
    """A validated link: lower-case host, decoded path segments (None = unusable), query."""

    host: str
    segments: tuple[str | None, ...]
    query: str

    def segment(self, index: int) -> str:
        """The path segment at ``index``, or an empty string."""

        value = self.segments[index] if index < len(self.segments) else None
        return value or ""


@dataclass(frozen=True, slots=True)
class _Found:
    """The company a link names, the board address, its identity and what named it."""

    company: str
    base_url: str
    key: tuple[str, ...]
    named_by: tuple[Evidence, ...]


@dataclass(frozen=True, slots=True)
class System:
    """One applicant-tracking system whose public board links can be recognised.

    Args:
        source_type: Adapter that reads the board.
        label: Name of the system.
        form: Link form shown to people, with ``{company}`` in place of the company.
        read: Finds the boards named by a link on one of the hosts.
        hosts: Exact board hosts.
        domains: Domains whose direct subdomain is the company.
        host_pattern: Board hosts that are neither of the two.
        live: Whether the adapter returned jobs on public boards on 2026-12-31.
    """

    source_type: SourceType
    label: str
    form: str
    read: Callable[[_Link], Iterable[_Found]]
    hosts: tuple[str, ...] = ()
    domains: tuple[str, ...] = ()
    host_pattern: re.Pattern[str] | None = None
    live: Literal["yes", "rarely", "unconfirmed"] = "yes"

    def owns(self, host: str) -> bool:
        """Whether ``host`` is a board host of this system."""

        if self.host_pattern is not None:
            return self.host_pattern.fullmatch(host) is not None
        return host in self.hosts or host.partition(".")[2] in self.domains


def _company_in(part: str, company: str) -> Evidence:
    """Evidence that ``part`` of the link names the company."""

    return Evidence(part, company, "names the company")


def _slug(value: str) -> str | None:
    """A name that is safe to put back into a path, else None."""

    return value if len(value) <= MAX_COMPANY_CHARS and _SLUG.fullmatch(value) else None


def _is_company(value: str) -> bool:
    """Whether a path segment can be a company; a job id or ``/jobs`` means it is missing."""

    return value.lower() not in _PATH_WORDS and not _JOB_ID.fullmatch(value)


def _company(value: str) -> str | None:
    """The company named by a path segment or parameter, else None."""

    company = _slug(value)
    return company if company and _is_company(company) else None


def _section(link: _Link) -> str:
    """The first path segment after an optional language; empty for the start page."""

    segments = link.segments
    if segments and segments[0] and _LANGUAGE.fullmatch(segments[0]):
        segments = segments[1:]
    return (segments[0] or "?").lower() if segments else ""


def _by_subdomain(
    path: str, *sections: str, services: Collection[str] = ()
) -> Callable[[_Link], Iterable[_Found]]:
    """Boards at ``https://{company}.vendor.example{path}``.

    Args:
        path: Path of the board.
        sections: First path segments of careers pages; ``""`` if the start page is one.
        services: The vendor's own subdomains, besides the usual ones.
    """

    def read(link: _Link) -> Iterable[_Found]:
        company = link.host.partition(".")[0]
        own = company in _VENDOR_LABELS or company in services
        if _LABEL.fullmatch(company) and not own and _section(link) in sections:
            base_url = f"https://{link.host}{path}"
            yield _Found(company, base_url, (company,), (_company_in("host", company),))

    return read


def _in_path(
    link: _Link, company: str, *, prefix: str = "/", suffix: str = "", scope: str = ""
) -> _Found:
    """A board at ``https://host{prefix}{company}{suffix}``; ``scope`` tells regions apart."""

    base_url = f"https://{link.host}{prefix}{company}{suffix}"
    return _Found(company, base_url, (scope, company.lower()), (_company_in("path", company),))


def _by_path(*reserved: str) -> Callable[[_Link], Iterable[_Found]]:
    """Boards at ``https://host/{company}``, except for the ``reserved`` names."""

    def read(link: _Link) -> Iterable[_Found]:
        company = _company(link.segment(0))
        if company and company.lower() not in reserved:
            yield _in_path(link, company)

    return read


def _read_greenhouse(link: _Link) -> Iterable[_Found]:
    """``/{company}``, or ``/embed/job_board?for={company}`` for an embedded board.

    A link that names two companies gives both boards. The one in the path comes first,
    because that is the page the link opens.
    """

    region = "eu" if ".eu." in link.host else ""
    company = _company(link.segment(0))
    if company:
        yield _in_path(link, company, scope=region)
    for value in parse_qs(link.query).get("for", []):
        embedded = _company(value)
        if embedded:
            base_url = f"https://{link.host}/{embedded}"
            named_by = Evidence("query", embedded, "the 'for' parameter names the company")
            yield _Found(embedded, base_url, (region, embedded.lower()), (named_by,))


def _read_lever(link: _Link) -> Iterable[_Found]:
    """``/{company}``; the EU host holds other companies than the global one."""

    company = _company(link.segment(0))
    if company:
        yield _in_path(link, company, scope="eu" if ".eu." in link.host else "")


def _read_ashby(link: _Link) -> Iterable[_Found]:
    """``/{company}``, where the company may hold spaces (``/The%20Browser%20Company``)."""

    company = link.segment(0)
    if len(company) <= MAX_COMPANY_CHARS and _NAME.fullmatch(company) and _is_company(company):
        base_url = f"https://{link.host}/{quote(company, safe='')}"
        yield _Found(company, base_url, (company.lower(),), (_company_in("path", company),))


def _read_jobvite(link: _Link) -> Iterable[_Found]:
    """``/{company}`` or ``/careers/{company}``."""

    company = _company(link.segment(1 if link.segment(0).lower() == "careers" else 0))
    if company:
        yield _in_path(link, company)


def _read_jobscore(link: _Link) -> Iterable[_Found]:
    """``/careers/{company}``."""

    company = _company(link.segment(1))
    if company and link.segment(0).lower() == "careers":
        yield _in_path(link, company, prefix="/careers/")


def _read_rippling(link: _Link) -> Iterable[_Found]:
    """``/{company}/jobs``, optionally below a language such as ``/en-GB``.

    A company can look like a language (``/we-do/jobs``), so that form is tried first. Only
    ``/en-GB/jobs``, written as Rippling writes a language, is a link without a company.
    """

    first = link.segment(0)
    language, _, region = first.partition("-")
    index = 0
    if _LANGUAGE.fullmatch(first) and region and link.segment(1).lower() != "jobs":
        index = 1
    elif _LANGUAGE.fullmatch(first) and language.islower() and region.isupper():
        return
    company = _company(link.segment(index))
    if company and link.segment(index + 1).lower() == "jobs":
        yield _in_path(link, company, suffix="/jobs")


def _read_icims(link: _Link) -> Iterable[_Found]:
    """``careers-{company}.icims.com``; a company can run several portals."""

    portal = link.host.partition(".")[0]
    match = _ICIMS_PORTAL.fullmatch(portal)
    if match and _LABEL.fullmatch(portal) and _section(link) in {"", "jobs"}:
        company = match["company"]
        if company not in _VENDOR_LABELS:
            base_url = f"https://{link.host}/jobs/search"
            yield _Found(company, base_url, (portal,), (_company_in("host", company),))


def _workday_site(value: str) -> str | None:
    """The careers site named by a path segment, else None."""

    site = _slug(value)
    return site if site and site.lower() not in _WORKDAY_WORDS else None


def _read_workday(link: _Link) -> Iterable[_Found]:
    """``{company}.wd5.myworkdayjobs.com/{language?}/{site}``; the adapter needs the site.

    The adapter knows a language only as ``en`` or ``en-US``, so other spellings are
    rewritten. Two capitals can also be a site: ``/US/job/...`` has no site after them.
    """

    company = link.host.partition(".")[0]
    first, site, path = link.segment(0), _workday_site(link.segment(0)), ""
    match = _LANGUAGE.fullmatch(first)
    if match:
        after = _workday_site(link.segment(1))
        if match[2] or first.islower() or after:
            region = f"-{match[2].upper()}" if match[2] else ""
            site, path = after, f"{match[1].lower()}{region}/"
    if site and _LABEL.fullmatch(company):
        named_by = (_company_in("host", company), Evidence("path", site, "names the careers site"))
        base_url = f"https://{link.host}/{path}{site}"
        yield _Found(company, base_url, (link.host, site.lower()), named_by)


def _read_taleo(link: _Link) -> Iterable[_Found]:
    """``{company}.taleo.net/careersection/{section}/...``."""

    company = link.host.partition(".")[0]
    section = _slug(link.segment(1))
    if (
        section
        and link.segment(0).lower() == "careersection"
        and section.lower() != "rest"
        and not section.lower().endswith(".ftl")
        and _LABEL.fullmatch(company)
        and company not in _VENDOR_LABELS
    ):
        base_url = f"https://{link.host}/careersection/{section}/jobsearch.ftl"
        named_by = (
            _company_in("host", company),
            Evidence("path", section, "names the career section"),
        )
        yield _Found(company, base_url, (company, section.lower()), named_by)


def _read_zoho(link: _Link) -> Iterable[_Found]:
    """``{company}.zohorecruit.com/jobs/Careers`` and the job links its adapter documents.

    ``/jobs/{name}`` can be a job or a portal with another name, whose address is not known.
    It is taken as a job only if it holds a digit.
    """

    name = link.segment(1)
    if _section(link) != "jobs" or name.lower() in {"", "careers"} or re.search(r"[0-9]", name):
        yield from _by_subdomain("/jobs/Careers", "", "jobs", "job", "careers")(link)


def _read_comeet(link: _Link) -> Iterable[_Found]:
    """``/jobs/{company}/{company id}``; both are needed."""

    company, company_id = _company(link.segment(1)), _slug(link.segment(2))
    if (
        link.segment(0).lower() == "jobs"
        and company
        and company_id
        and not _COMEET_ID.fullmatch(company)
    ):
        yield _in_path(
            link, company, prefix="/jobs/", suffix=f"/{company_id}", scope=company_id.lower()
        )


SYSTEMS: tuple[System, ...] = (
    System(
        SourceType.GREENHOUSE,
        "Greenhouse",
        "https://job-boards.greenhouse.io/{company}",
        _read_greenhouse,
        hosts=(
            "boards.greenhouse.io",
            "job-boards.greenhouse.io",
            "boards.eu.greenhouse.io",
            "job-boards.eu.greenhouse.io",
        ),
    ),
    System(
        SourceType.LEVER,
        "Lever",
        "https://jobs.lever.co/{company}",
        _read_lever,
        hosts=("jobs.lever.co", "jobs.eu.lever.co"),
    ),
    System(
        SourceType.ASHBY,
        "Ashby",
        "https://jobs.ashbyhq.com/{company}",
        _read_ashby,
        hosts=("jobs.ashbyhq.com",),
        live="rarely",
    ),
    System(
        SourceType.WORKDAY,
        "Workday",
        "https://{company}.wd5.myworkdayjobs.com/en-US/{site}",
        _read_workday,
        host_pattern=_WORKDAY_HOST,
    ),
    System(
        SourceType.WORKABLE,
        "Workable",
        "https://apply.workable.com/{company}",
        _by_path("j"),
        hosts=("apply.workable.com",),
        live="rarely",
    ),
    System(
        SourceType.SMARTRECRUITERS,
        "SmartRecruiters",
        "https://jobs.smartrecruiters.com/{company}",
        _by_path("oneclick-ui"),
        hosts=("jobs.smartrecruiters.com", "careers.smartrecruiters.com"),
        live="rarely",
    ),
    System(
        SourceType.RECRUITEE,
        "Recruitee",
        "https://{company}.recruitee.com/",
        _by_subdomain(
            "/", "", "jobs", "l", "o", services=("interactive", "tagging-server", "viewbox")
        ),
        domains=("recruitee.com",),
    ),
    System(
        SourceType.TEAMTAILOR,
        "Teamtailor",
        "https://{company}.teamtailor.com/jobs",
        _by_subdomain(
            "/jobs", "", "departments", "jobs", "locations", services=("au", "eu2", "tt-parser-ecs")
        ),
        domains=("teamtailor.com",),
    ),
    System(
        SourceType.PERSONIO,
        "Personio",
        "https://{company}.jobs.personio.de/",
        _by_subdomain("/", "", "job"),
        domains=("jobs.personio.de", "jobs.personio.com"),
    ),
    System(
        SourceType.BAMBOOHR,
        "BambooHR",
        "https://{company}.bamboohr.com/careers",
        _by_subdomain(
            "/careers",
            "careers",
            "jobs",
            services=("ilove", "partnertrust", "payrollengine", "payrollservices"),
        ),
        domains=("bamboohr.com",),
    ),
    System(
        SourceType.JOBVITE,
        "Jobvite",
        "https://jobs.jobvite.com/{company}",
        _read_jobvite,
        hosts=("jobs.jobvite.com",),
    ),
    System(
        SourceType.ICIMS,
        "iCIMS",
        "https://careers-{company}.icims.com/jobs/search",
        _read_icims,
        domains=("icims.com",),
        live="unconfirmed",
    ),
    System(
        SourceType.ORACLE_TALEO,
        "Oracle Taleo",
        "https://{company}.taleo.net/careersection/{section}/jobsearch.ftl",
        _read_taleo,
        domains=("taleo.net",),
        live="rarely",
    ),
    System(
        SourceType.JAZZHR,
        "JazzHR",
        "https://{company}.applytojob.com/apply",
        _by_subdomain("/apply", "", "apply"),
        domains=("applytojob.com",),
    ),
    System(
        SourceType.BREEZYHR,
        "Breezy HR",
        "https://{company}.breezy.hr/",
        _by_subdomain("/", "", "p", services=("assets-cdn", "attachments-cdn", "gallery-cdn")),
        domains=("breezy.hr",),
    ),
    System(
        SourceType.ZOHO_RECRUIT,
        "Zoho Recruit",
        "https://{company}.zohorecruit.com/jobs/Careers",
        _read_zoho,
        domains=("zohorecruit.com",),
        live="rarely",
    ),
    System(
        SourceType.FRESHTEAM,
        "Freshteam",
        "https://{company}.freshteam.com/jobs",
        _by_subdomain("/jobs", "jobs"),
        domains=("freshteam.com",),
    ),
    System(
        SourceType.RIPPLING,
        "Rippling",
        "https://ats.rippling.com/{company}/jobs",
        _read_rippling,
        hosts=("ats.rippling.com",),
        live="rarely",
    ),
    System(
        SourceType.PINPOINT,
        "Pinpoint",
        "https://{company}.pinpointhq.com/",
        _by_subdomain("/", "", "jobs", "postings"),
        domains=("pinpointhq.com",),
        live="rarely",
    ),
    System(
        SourceType.COMEET,
        "Comeet",
        "https://www.comeet.com/jobs/{company}/{company id}",
        _read_comeet,
        hosts=("www.comeet.com", "www.comeet.co"),
        live="rarely",
    ),
    System(
        SourceType.GEM,
        "Gem",
        "https://jobs.gem.com/{company}",
        _by_path("openings"),
        hosts=("jobs.gem.com",),
        live="rarely",
    ),
    System(
        SourceType.EIGHTFOLD,
        "Eightfold",
        "https://{company}.eightfold.ai/careers",
        _by_subdomain("/careers", "career_detail", "careers", "jobs", "position"),
        domains=("eightfold.ai",),
        live="rarely",
    ),
    System(
        SourceType.JOBSCORE,
        "JobScore",
        "https://careers.jobscore.com/careers/{company}",
        _read_jobscore,
        hosts=("careers.jobscore.com",),
    ),
    System(
        SourceType.SOFTGARDEN,
        "softgarden",
        "https://{company}.softgarden.io/",
        _by_subdomain("/", "", "job", "jobs", "position", "vacancies", "vacancy"),
        domains=("softgarden.io",),
    ),
    System(
        SourceType.APPLICANTPRO,
        "ApplicantPro",
        "https://{company}.applicantpro.com/jobs/",
        _by_subdomain("/jobs/", "", "careers", "job", "jobs", "openings"),
        domains=("applicantpro.com",),
        live="rarely",
    ),
    System(
        SourceType.CAREERPLUG,
        "CareerPlug",
        "https://{company}.careerplug.com/jobs/",
        _by_subdomain("/jobs/", "", "careers", "job", "jobs", "listings"),
        domains=("careerplug.com",),
    ),
)
"""Systems in the order they are documented. No host belongs to two of them."""


def _has_dot_segment(path: str) -> bool:
    """Whether resolving the path would drop a segment, also behind an encoding."""

    parts = re.split(rb"[/\\]", unquote_to_bytes(path))
    return b"." in parts or b".." in parts


def _segment(raw: str) -> str | None:
    """Decode one path segment once; None if it hides a separator or another encoding."""

    try:
        text = unquote_to_bytes(raw).decode("utf-8")
    except UnicodeDecodeError:
        return None
    hidden = any(char in "/\\%?#;" or not char.isprintable() for char in text)
    return None if hidden else text


def _split(text: str) -> SplitResult:
    """Split a pasted link, adding ``https://`` when it starts with a host name."""

    candidate = text.strip()
    if not candidate:
        raise InvalidLinkError("Paste the link of a job board or of one job.")
    if len(candidate) > MAX_URL_CHARS:
        raise InvalidLinkError(f"The link is longer than {MAX_URL_CHARS} characters.")
    if _FORBIDDEN.search(candidate) or any("\ud800" <= char <= "\udfff" for char in candidate):
        raise InvalidLinkError("The link must not hold spaces, backslashes or control characters.")
    if _HOST_WITHOUT_SCHEME.match(candidate):
        candidate = f"https://{candidate}"
    try:
        parts = urlsplit(candidate)
        port = parts.port
    except ValueError:
        raise InvalidLinkError("This is not a valid web address.") from None
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise InvalidLinkError("The link must start with https:// or http:// and name a host.")
    if "@" in parts.netloc:
        raise InvalidLinkError("Remove the user name and password from the link.")
    if port not in {None, 443 if parts.scheme == "https" else 80}:
        raise InvalidLinkError("Public job boards do not use a port number. Remove it.")
    if _has_dot_segment(parts.path):
        raise InvalidLinkError("The path must not hold '.' or '..'. Open the link and copy it.")
    return parts


def detect(text: str) -> Detection:
    """Find the job boards named by a pasted link, without any network request.

    Args:
        text: Link to a job board or to one job on it.

    Returns:
        The boards in a fixed order (more than one if the link is ambiguous). Without boards,
        ``system`` is set if the host is a known one but the link lacks the expected form.

    Raises:
        InvalidLinkError: If the text is not an ``http(s)`` link to a public host.
    """

    parts = _split(text)
    link = _Link(
        host=(parts.hostname or "").removesuffix("."),
        segments=tuple(_segment(raw) for raw in parts.path.split("/") if raw),
        query=parts.query,
    )
    system = next((item for item in SYSTEMS if item.owns(link.host)), None)
    if system is None:
        return Detection(link.host if _PLAIN_HOST.fullmatch(link.host) else "This host")
    boards: dict[tuple[str, ...], Board] = {}
    for found in system.read(link):
        board = Board(
            source_type=system.source_type,
            system=system.label,
            base_url=found.base_url,
            company=found.company,
            key=(system.source_type.value, *found.key),
            decided_by=(
                Evidence("host", link.host, f"board host of {system.label}"),
                *found.named_by,
            ),
            warning=_WARNINGS.get(system.live),
        )
        boards.setdefault(board.key, board)
    return Detection(link.host, tuple(boards.values()), system)


def stored_key(base_url: str) -> tuple[str, ...] | None:
    """Key of the one board that the adapter of a stored source opens, else None.

    The page at the address decides: the company in the path comes before others that the
    link names, and an embedded board with several names is not guessed.
    """

    try:
        stored = urlsplit(base_url)
        if (stored.hostname or "").endswith(".bamboohr.com"):
            base_url = f"https://{stored.hostname}/careers"  # The adapter uses only the host.
        boards = detect(base_url).boards
    except ValueError:
        return None
    if not boards or (len(boards) > 1 and boards[0].decided_by[1].part == "query"):
        return None
    if boards[0].source_type is SourceType.WORKDAY:
        # The adapter takes a language in another spelling (EN-US, en%2DUS) as the site.
        has_language = urlsplit(boards[0].base_url).path.count("/") > 1
        first = stored.path.strip("/").partition("/")[0]
        if has_language and not _WORKDAY_LANGUAGE.fullmatch(first):
            return None
    return boards[0].key


def suggest_name(board: Board, used: Collection[str]) -> str:
    """A source name that is not in use: the company, then with the source type and a number.

    Args:
        board: Detected board.
        used: Case-folded names of the existing sources.

    Returns:
        Name of at least two characters.
    """

    with_type = f"{board.company}-{board.source_type.value}"
    if len(board.company) > 1 and board.company.casefold() not in used:
        return board.company
    if with_type.casefold() not in used:
        return with_type
    return next(
        name
        for name in (f"{with_type}-{number}" for number in count(2))
        if name.casefold() not in used
    )
