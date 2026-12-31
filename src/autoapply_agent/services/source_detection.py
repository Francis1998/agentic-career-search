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
_REGION_LOCALE = re.compile(r"[a-z]{2}-[a-z]{2}", re.IGNORECASE)
_WORKDAY_LOCALE = re.compile(r"[a-z]{2}(?:-[A-Za-z]{2})?")
_WORKDAY_HOST = re.compile(r"[a-z0-9-]+\.wd[0-9]{1,4}\.myworkdayjobs\.com")
_ICIMS_PORTAL = re.compile(r"(?:[a-z]*careers|jobs)-(?P<company>[a-z0-9-]+)")
_VENDOR_LABELS = frozenset(
    "about account accounts admin api app assets auth blog cdn community developer developers "
    "docs go help info login mail marketing my partners resources sso static status support "
    "www".split()
)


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
    """A company or site name that is safe to put back into a path, else None."""

    return value if len(value) <= MAX_COMPANY_CHARS and _SLUG.fullmatch(value) else None


def _by_subdomain(path: str) -> Callable[[_Link], Iterable[_Found]]:
    """Boards at ``https://{company}.vendor.example{path}``."""

    def read(link: _Link) -> Iterable[_Found]:
        company = link.host.partition(".")[0]
        if _LABEL.fullmatch(company) and company not in _VENDOR_LABELS:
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
        company = _slug(link.segment(0))
        if company and company.lower() not in reserved:
            yield _in_path(link, company)

    return read


def _read_greenhouse(link: _Link) -> Iterable[_Found]:
    """``/{company}``, or ``/embed/job_board?for={company}`` for an embedded board.

    A link that names two companies gives both boards. The one in the path comes first,
    because that is the page the link opens.
    """

    region = "eu" if ".eu." in link.host else ""
    company = _slug(link.segment(0))
    if company and company.lower() != "embed":
        yield _in_path(link, company, scope=region)
    for value in parse_qs(link.query).get("for", []):
        embedded = _slug(value)
        if embedded:
            base_url = f"https://{link.host}/{embedded}"
            named_by = Evidence("query", embedded, "the 'for' parameter names the company")
            yield _Found(embedded, base_url, (region, embedded.lower()), (named_by,))


def _read_lever(link: _Link) -> Iterable[_Found]:
    """``/{company}``; the EU host holds other companies than the global one."""

    company = _slug(link.segment(0))
    if company:
        yield _in_path(link, company, scope="eu" if ".eu." in link.host else "")


def _read_ashby(link: _Link) -> Iterable[_Found]:
    """``/{company}``, where the company may hold spaces (``/The%20Browser%20Company``)."""

    company = link.segment(0)
    if len(company) <= MAX_COMPANY_CHARS and _NAME.fullmatch(company):
        base_url = f"https://{link.host}/{quote(company, safe='')}"
        yield _Found(company, base_url, (company.lower(),), (_company_in("path", company),))


def _read_jobvite(link: _Link) -> Iterable[_Found]:
    """``/{company}`` or ``/careers/{company}``."""

    company = _slug(link.segment(1 if link.segment(0).lower() == "careers" else 0))
    if company and company.lower() not in {"job", "jobs", "search"}:
        yield _in_path(link, company)


def _read_jobscore(link: _Link) -> Iterable[_Found]:
    """``/careers/{company}``."""

    company = _slug(link.segment(1))
    if company and link.segment(0).lower() == "careers":
        yield _in_path(link, company, prefix="/careers/")


def _read_rippling(link: _Link) -> Iterable[_Found]:
    """``/{company}/jobs``, optionally below a locale such as ``/en-GB``."""

    index = 1 if _REGION_LOCALE.fullmatch(link.segment(0)) else 0
    company = _slug(link.segment(index))
    if company and link.segment(index + 1).lower() == "jobs":
        yield _in_path(link, company, suffix="/jobs")


def _read_icims(link: _Link) -> Iterable[_Found]:
    """``careers-{company}.icims.com``; a company can run several portals."""

    portal = link.host.partition(".")[0]
    match = _ICIMS_PORTAL.fullmatch(portal)
    if match and _LABEL.fullmatch(portal):
        company = match["company"]
        base_url = f"https://{link.host}/jobs/search"
        yield _Found(company, base_url, (portal,), (_company_in("host", company),))


def _read_workday(link: _Link) -> Iterable[_Found]:
    """``{company}.wd5.myworkdayjobs.com/{locale?}/{site}``; the adapter needs the site."""

    company = link.host.partition(".")[0]
    has_locale = bool(_WORKDAY_LOCALE.fullmatch(link.segment(0)))
    site = _slug(link.segment(1 if has_locale else 0))
    if site and site.lower() not in {"wday", "cxs", "job", "jobs"} and _LABEL.fullmatch(company):
        path = f"{link.segment(0)}/{site}" if has_locale else site
        named_by = (_company_in("host", company), Evidence("path", site, "names the careers site"))
        yield _Found(company, f"https://{link.host}/{path}", (link.host, site.lower()), named_by)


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
    """``{company}.zohorecruit.com/jobs/Careers``; a portal with another name is not known."""

    if link.segment(1).lower() in {"", "careers"}:
        yield from _by_subdomain("/jobs/Careers")(link)


def _read_comeet(link: _Link) -> Iterable[_Found]:
    """``/jobs/{company}/{company id}``; both are needed."""

    company, company_id = _slug(link.segment(1)), _slug(link.segment(2))
    if link.segment(0).lower() == "jobs" and company and company_id:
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
        _by_path("api", "j"),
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
        _by_subdomain("/"),
        domains=("recruitee.com",),
    ),
    System(
        SourceType.TEAMTAILOR,
        "Teamtailor",
        "https://{company}.teamtailor.com/jobs",
        _by_subdomain("/jobs"),
        domains=("teamtailor.com",),
    ),
    System(
        SourceType.PERSONIO,
        "Personio",
        "https://{company}.jobs.personio.de/",
        _by_subdomain("/"),
        domains=("jobs.personio.de", "jobs.personio.com"),
    ),
    System(
        SourceType.BAMBOOHR,
        "BambooHR",
        "https://{company}.bamboohr.com/careers",
        _by_subdomain("/careers"),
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
        _by_subdomain("/apply"),
        domains=("applytojob.com",),
    ),
    System(
        SourceType.BREEZYHR,
        "Breezy HR",
        "https://{company}.breezy.hr/",
        _by_subdomain("/"),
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
        _by_subdomain("/jobs"),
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
        _by_subdomain("/"),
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
        _by_path("careers", "jobs", "openings"),
        hosts=("jobs.gem.com",),
        live="rarely",
    ),
    System(
        SourceType.EIGHTFOLD,
        "Eightfold",
        "https://{company}.eightfold.ai/careers",
        _by_subdomain("/careers"),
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
        _by_subdomain("/"),
        domains=("softgarden.io",),
    ),
    System(
        SourceType.APPLICANTPRO,
        "ApplicantPro",
        "https://{company}.applicantpro.com/jobs/",
        _by_subdomain("/jobs/"),
        domains=("applicantpro.com",),
        live="rarely",
    ),
    System(
        SourceType.CAREERPLUG,
        "CareerPlug",
        "https://{company}.careerplug.com/jobs/",
        _by_subdomain("/jobs/"),
        domains=("careerplug.com",),
    ),
)
"""Systems in the order they are documented. No host belongs to two of them."""


def _segment(raw: str) -> str | None:
    """Decode one path segment once; None if it hides a separator or another encoding."""

    try:
        text = unquote_to_bytes(raw).decode("utf-8")
    except UnicodeDecodeError:
        return None
    hidden = any(char in "/\\%?#;" or not char.isprintable() for char in text)
    return None if hidden or text in {".", ".."} else text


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


def board_keys(base_url: str) -> frozenset[tuple[str, ...]]:
    """Keys of the boards a stored ``base_url`` names; empty if none is recognised."""

    try:
        return frozenset(board.key for board in detect(base_url).boards)
    except InvalidLinkError:
        return frozenset()


def suggest_name(board: Board, taken: Collection[str]) -> str:
    """A source name that is not in use: the company, then with the source type and a number.

    Args:
        board: Detected board.
        taken: Names of the existing sources.

    Returns:
        Name of at least two characters.
    """

    used = {name.casefold() for name in taken}
    with_type = f"{board.company}-{board.source_type.value}"
    names = [with_type, *(f"{with_type}-{number}" for number in range(2, len(used) + 3))]
    if len(board.company) > 1:
        names.insert(0, board.company)
    return next(name for name in names if name.casefold() not in used)
