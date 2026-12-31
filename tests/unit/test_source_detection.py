"""Links are recognised from their text, and the matching adapter can use the result."""

from __future__ import annotations

import asyncio
import re
from functools import partial
from pathlib import Path
from typing import Any, NamedTuple

import httpx
import pytest

from autoapply_agent.adapters.workday import WorkdayAdapter
from autoapply_agent.core.config import Settings
from autoapply_agent.db.models import SourceType
from autoapply_agent.main import create_app
from autoapply_agent.schemas.source_configs import SourceConfigCreate
from autoapply_agent.services.source_detection import (
    MAX_COMPANY_CHARS,
    MAX_URL_CHARS,
    SYSTEMS,
    InvalidLinkError,
    System,
    detect,
    stored_key,
    suggest_name,
)

ROOT = Path(__file__).resolve().parents[2]
GUIDE = ROOT / "docs/guides/SOURCE_DETECTION_GUIDE.md"
UUID = "3681317a-0000-4000-8000-000000000001"


class Case(NamedTuple):
    """A link to one job, the source it needs and the request the adapter then sends."""

    source_type: SourceType
    job_url: str
    base_url: str
    request: str | None = None  # None: GET base_url
    other_links: tuple[str, ...] = ()


CASES = [
    Case(
        SourceType.GREENHOUSE,
        "https://boards.greenhouse.io/acme/jobs/123",
        "https://boards.greenhouse.io/acme",
        other_links=(
            "https://boards.greenhouse.io/embed/job_board?for=acme",
            "https://boards.greenhouse.io/embed/job_app?for=acme&token=123",
            "https://boards.greenhouse.io/acme?for=acme",
        ),
    ),
    Case(
        SourceType.GREENHOUSE,
        "https://job-boards.eu.greenhouse.io/acme/jobs/123",
        "https://job-boards.eu.greenhouse.io/acme",
    ),
    Case(
        SourceType.LEVER,
        f"https://jobs.lever.co/acme/{UUID}",
        "https://jobs.lever.co/acme",
        other_links=(f"https://jobs.lever.co/acme/{UUID}/apply",),
    ),
    Case(
        SourceType.LEVER, f"https://jobs.eu.lever.co/acme/{UUID}", "https://jobs.eu.lever.co/acme"
    ),
    Case(
        SourceType.ASHBY,
        f"https://jobs.ashbyhq.com/acme/{UUID}",
        "https://jobs.ashbyhq.com/acme",
        other_links=(f"https://jobs.ashbyhq.com/acme/{UUID}/application",),
    ),
    Case(
        SourceType.ASHBY,
        f"https://jobs.ashbyhq.com/The%20Acme%20Company/{UUID}",
        "https://jobs.ashbyhq.com/The%20Acme%20Company",
    ),
    Case(
        SourceType.WORKDAY,
        "https://acme.wd5.myworkdayjobs.com/en-US/External/job/Berlin/Engineer_R-12",
        "https://acme.wd5.myworkdayjobs.com/en-US/External",
        "POST https://acme.wd5.myworkdayjobs.com/wday/cxs/acme/External/jobs",
    ),
    Case(
        SourceType.WORKDAY,
        "https://acme.wd103.myworkdayjobs.com/External",
        "https://acme.wd103.myworkdayjobs.com/External",
        "POST https://acme.wd103.myworkdayjobs.com/wday/cxs/acme/External/jobs",
    ),
    Case(
        SourceType.WORKABLE,
        "https://apply.workable.com/acme/j/A1B2C3D4E5/",
        "https://apply.workable.com/acme",
    ),
    Case(
        SourceType.SMARTRECRUITERS,
        "https://jobs.smartrecruiters.com/AcmeInc/744000123456789-engineer",
        "https://jobs.smartrecruiters.com/AcmeInc",
        other_links=("https://careers.smartrecruiters.com/AcmeInc",),
    ),
    Case(
        SourceType.RECRUITEE, "https://acme.recruitee.com/o/engineer", "https://acme.recruitee.com/"
    ),
    Case(
        SourceType.TEAMTAILOR,
        "https://acme.teamtailor.com/jobs/3681317-engineer",
        "https://acme.teamtailor.com/jobs",
    ),
    Case(
        SourceType.PERSONIO,
        "https://acme.jobs.personio.de/job/4103",
        "https://acme.jobs.personio.de/",
        other_links=("https://acme.jobs.personio.com/job/4103",),
    ),
    Case(
        SourceType.BAMBOOHR,
        "https://acme.bamboohr.com/careers/501",
        "https://acme.bamboohr.com/careers",
        "GET https://acme.bamboohr.com/careers/list",
    ),
    Case(
        SourceType.JOBVITE,
        "https://jobs.jobvite.com/acme/job/oGhgBfwy",
        "https://jobs.jobvite.com/acme",
        other_links=("https://jobs.jobvite.com/careers/acme/job/oGhgBfwy",),
    ),
    Case(
        SourceType.ICIMS,
        "https://careers-acme.icims.com/jobs/2931/engineer/job",
        "https://careers-acme.icims.com/jobs/search",
    ),
    Case(
        SourceType.ORACLE_TALEO,
        "https://acme.taleo.net/careersection/ex/jobdetail.ftl?job=2400",
        "https://acme.taleo.net/careersection/ex/jobsearch.ftl",
    ),
    Case(
        SourceType.JAZZHR,
        "https://acme.applytojob.com/apply/AbC123xyz/Engineer",
        "https://acme.applytojob.com/apply",
    ),
    Case(
        SourceType.BREEZYHR,
        "https://acme.breezy.hr/p/8f092b537498-engineer",
        "https://acme.breezy.hr/",
    ),
    Case(
        SourceType.ZOHO_RECRUIT,
        "https://acme.zohorecruit.com/jobs/Careers/4501",
        "https://acme.zohorecruit.com/jobs/Careers",
    ),
    Case(
        SourceType.FRESHTEAM,
        "https://acme.freshteam.com/jobs/srhxZvjdJ2X-/engineer",
        "https://acme.freshteam.com/jobs",
    ),
    Case(
        SourceType.RIPPLING,
        f"https://ats.rippling.com/acme/jobs/{UUID}",
        "https://ats.rippling.com/acme/jobs",
        other_links=(f"https://ats.rippling.com/en-GB/acme/jobs/{UUID}",),
    ),
    Case(
        SourceType.PINPOINT,
        f"https://acme.pinpointhq.com/en/postings/{UUID}",
        "https://acme.pinpointhq.com/",
    ),
    Case(
        SourceType.COMEET,
        "https://www.comeet.com/jobs/acme/30.005/engineer/B1-23A",
        "https://www.comeet.com/jobs/acme/30.005",
        other_links=("https://www.comeet.co/jobs/acme/30.005",),
    ),
    Case(SourceType.GEM, "https://jobs.gem.com/acme/am9icG9zdDpFgfzk", "https://jobs.gem.com/acme"),
    Case(
        SourceType.EIGHTFOLD,
        "https://acme.eightfold.ai/careers/job/446700",
        "https://acme.eightfold.ai/careers",
    ),
    Case(
        SourceType.JOBSCORE,
        "https://careers.jobscore.com/careers/acme/jobs/engineer-dpi9LtxFTluy3Z",
        "https://careers.jobscore.com/careers/acme",
    ),
    Case(
        SourceType.SOFTGARDEN,
        "https://acme.softgarden.io/job/69118842/engineer",
        "https://acme.softgarden.io/",
    ),
    Case(
        SourceType.APPLICANTPRO,
        "https://acme.applicantpro.com/jobs/3412345",
        "https://acme.applicantpro.com/jobs/",
    ),
    Case(
        SourceType.CAREERPLUG,
        "https://acme.careerplug.com/jobs/2124001",
        "https://acme.careerplug.com/jobs/",
    ),
]
CASE_IDS = [f"{case.source_type.value}-{number}" for number, case in enumerate(CASES)]


def _only(url: str) -> Any:
    """The single board a link names."""

    boards = detect(url).boards
    assert len(boards) == 1, boards
    return boards[0]


def _board_link(system: System) -> str:
    """The documented link form of a system, filled in."""

    return re.sub(r"\{[^}]+\}", "acme", system.form)


@pytest.mark.parametrize("system", SYSTEMS, ids=lambda system: system.source_type.value)
def test_documented_form_is_recognised(system: System) -> None:
    """The link form shown in the guide and in messages is one the code accepts."""

    assert _only(_board_link(system)).base_url == _board_link(system)


@pytest.mark.parametrize("case", CASES, ids=CASE_IDS)
def test_job_and_board_links_give_the_adapters_base_url(case: Case) -> None:
    """A job link, its board and the other forms name one board with one base URL."""

    board = _only(case.job_url)

    assert (board.source_type, board.base_url) == (case.source_type, case.base_url)
    # The source stores exactly this text, so detecting it again finds the same board.
    body = SourceConfigCreate(name="acme", source_type=board.source_type, base_url=board.base_url)
    assert str(body.base_url) == case.base_url
    assert _only(case.base_url).base_url == case.base_url
    for link in (case.base_url, *case.other_links):
        assert _only(link).key == board.key, link


def test_every_system_has_a_case() -> None:
    """No system is claimed without an adapter check."""

    assert {case.source_type for case in CASES} == {system.source_type for system in SYSTEMS}
    assert len(SYSTEMS) == len({system.source_type for system in SYSTEMS})


@pytest.mark.parametrize("case", CASES, ids=CASE_IDS)
def test_adapter_of_a_run_reads_the_detected_board(
    case: Case, test_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The worker's own adapter requests the board and returns the job the link was for."""

    requests: list[str] = []
    job_path = "/job/Berlin/Engineer_R-12"

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(f"{request.method} {request.url}")
        if case.source_type is SourceType.WORKDAY:
            posting = {"title": "Engineer", "externalPath": job_path}
            return httpx.Response(200, json={"jobPostings": [posting]})
        if case.source_type is SourceType.BAMBOOHR:
            return httpx.Response(200, json={"result": [{"id": 501, "jobOpeningName": "Engineer"}]})
        return httpx.Response(200, html=f'<li><a href="{case.job_url}">Engineer</a></li>')

    async def fetch() -> list[Any]:
        app = create_app(test_settings.model_copy(update={"enable_worker": False}))
        async with app.router.lifespan_context(app):
            adapter = app.state.worker._adapters[case.source_type]
            jobs: list[Any] = await adapter.fetch_jobs(_only(case.job_url).base_url, 1.0, 10)
            return jobs

    transport = httpx.MockTransport(respond)
    monkeypatch.setattr(httpx, "AsyncClient", partial(httpx.AsyncClient, transport=transport))
    jobs = asyncio.run(fetch())

    assert requests[0] == (case.request or f"GET {case.base_url}")
    expected = case.job_url
    if case.source_type is SourceType.WORKDAY and job_path not in expected:
        expected = f"https://acme.wd103.myworkdayjobs.com/en-US/External{job_path}"
    assert [(job.title, job.url) for job in jobs] == [("Engineer", expected)]


@pytest.mark.parametrize(
    "url",
    [
        "HTTPS://JOBS.LEVER.CO/acme/",
        "http://jobs.lever.co/acme",
        "jobs.lever.co/acme",
        "  https://jobs.lever.co//acme//  ",
        "https://jobs.lever.co./acme",
        "https://jobs.lever.co:443/acme",
        "http://jobs.lever.co:80/acme",
        "https://jobs.lever.co/%61cme",
        "https://jobs.lever.co/acme?lever-source=mail&token=s3cret#apply",
        "jobs.lever.co/acme?next=https://evil.com/",
    ],
)
def test_other_spellings_of_a_link(url: str) -> None:
    """Case, slashes, default ports, encoding and tracking do not change the board."""

    assert _only(url).base_url == "https://jobs.lever.co/acme"


@pytest.mark.parametrize(
    "url",
    [
        "https://boards.greenhouse.io.evil.com/acme",
        "https://evil.com/boards.greenhouse.io/acme",
        "https://evil.com/?u=https://boards.greenhouse.io/acme",
        "https://evil.com#boards.greenhouse.io/acme",
        "https://boards-greenhouse.io/acme",
        "https://notboards.greenhouse.io/acme",
        "https://evilrecruitee.com/",
        "https://a.b.recruitee.com/",
        "https://recruitee.com/",
        "https://acme.wd5.myworkdayjobs.com.evil.com/en-US/External",
        "https://a.acme.wd5.myworkdayjobs.com/en-US/External",
        "https://jobs.l\u0435ver.co/acme",  # Cyrillic e
        "https://\uff4aobs.lever.co/acme",  # full-width j
        "https://jobs%2elever.co/acme",
        "https://127.0.0.1/acme",
        "https://2130706433/acme",
        "https://[::1]/acme",
        "https://careers.acme.com/jobs?gh_jid=123",
        "https://localhost/acme",
    ],
)
def test_only_exact_hosts_are_recognised(url: str) -> None:
    """A host that only looks like a board host, or hides one, is an unknown host."""

    detection = detect(url)

    assert (detection.boards, detection.system) == ((), None)


@pytest.mark.parametrize(
    "url",
    [
        "https://boards.greenhouse.io/",
        "https://boards.greenhouse.io/embed/job_app?token=123",
        "https://boards.greenhouse.io/embed/job_board?for=",
        "https://apply.workable.com/j/A1B2C3D4E5",
        "https://jobs.smartrecruiters.com/oneclick-ui/company/AcmeInc",
        "https://jobs.jobvite.com/careers",
        "https://www.bamboohr.com/careers",
        "https://xn--mller-kva.recruitee.com/",
        "https://acme.icims.com/jobs/search",
        "https://acme.wd5.myworkdayjobs.com/en-US",
        "https://acme.wd5.myworkdayjobs.com/wday/cxs/acme/External/jobs",
        "https://acme.taleo.net/careersection/jobsearch.ftl",
        "https://acme.zohorecruit.com/jobs/Interns",
        "https://ats.rippling.com/acme",
        "https://www.comeet.com/jobs/acme",
        "https://careers.jobscore.com/jobs/acme/feed.atom",
        "https://jobs.lever.co/acme%2Fother",
        "https://jobs.lever.co/%2561cme",
        "https://jobs.lever.co/acme;jsessionid=s3cret",
        "https://jobs.lever.co/%ff",
        "https://jobs.lever.co/%00",
        f"https://jobs.lever.co/{'a' * (MAX_COMPANY_CHARS + 1)}",
        f"https://jobs.ashbyhq.com/{'a' * (MAX_COMPANY_CHARS + 1)}",
        "https://jobs.ashbyhq.com/%E2%80%AEacme",
    ],
)
def test_known_host_without_a_usable_company(url: str) -> None:
    """The system is named, but no board address is made up."""

    detection = detect(url)

    assert detection.boards == ()
    assert detection.system is not None


@pytest.mark.parametrize(
    "url",
    [
        "",
        "   ",
        "acme",
        "javascript:alert(1)",
        "file:///etc/passwd",
        "ftp://jobs.lever.co/acme",
        "//jobs.lever.co/acme",
        "https:///acme",
        "https://user:s3cret@jobs.lever.co/acme",
        "https://@jobs.lever.co/acme",
        "https://jobs.lever.co@evil.com/acme",
        "https://jobs.lever.co:8443/acme",
        "https://jobs.lever.co:80/acme",
        "https://jobs.lever.co:99999/acme",
        "https://jobs.lever.co:s3cret/acme",
        "https://[jobs.lever.co/acme",
        "https://jobs.lever.co\\@evil.com/acme",
        "https://jobs.lever.co/acme https://jobs.lever.co/other",
        "https://jobs.lever.co/ac\nme",
        "https://jobs.lever.co/\x00acme",
        "https://jobs.lever.co/\ud800",
        "https://jobs.lever.co/../acme",
        "https://jobs.lever.co/acme/../newco",
        "https://jobs.lever.co/acme/%2e%2E/newco",
        "https://jobs.lever.co/acme/.%2e/newco",
        "https://jobs.lever.co/./acme",
        "https://jobs.lever.co/acme/x%2F..%2F..%2Fnewco",
        "https://acme.wd5.myworkdayjobs.com/External/../Interns",
        "https://jobs.lever.co/acme?" + "s3cret" * MAX_URL_CHARS,
    ],
)
def test_refused_links_are_not_repeated(url: str) -> None:
    """Text that is not a plain public web link is refused without quoting it."""

    with pytest.raises(InvalidLinkError) as error:
        detect(url)

    assert "s3cret" not in str(error.value)
    assert "acme" not in str(error.value)
    assert error.value.__cause__ is None
    assert stored_key(url) is None


@pytest.mark.parametrize(
    ("url", "base_url"),
    [
        ("EN-US/External", "en-US/External"),
        ("en-us/External/job/Berlin/Engineer_R-12", "en-US/External"),
        ("De/External/details/Engineer_R-12", "de/External"),
        ("US/job/Berlin/Engineer_R-12", "US"),  # a site with a two-letter name
        ("US/details/Engineer_R-12", "US"),
        ("US", "US"),
    ],
)
def test_workday_language_in_any_case(url: str, base_url: str) -> None:
    """The adapter knows a language only as ``en`` or ``en-US`` and takes the rest as the site."""

    host = "https://acme.wd5.myworkdayjobs.com"
    board = _only(f"{host}/{url}")

    assert board.base_url == f"{host}/{base_url}"
    parsed = WorkdayAdapter._parse_board(board.base_url)
    assert parsed["site"] == base_url.rsplit("/", 1)[-1] == board.decided_by[2].value


def test_rippling_company_that_looks_like_a_language() -> None:
    """``we-do`` is a company; ``en-GB`` in front of a company is a language."""

    board = _only(f"https://ats.rippling.com/we-do/jobs/{UUID}")

    assert board.base_url == "https://ats.rippling.com/we-do/jobs"
    assert _only(board.base_url).key == board.key
    assert _only("https://ats.rippling.com/en-GB/we-do/jobs").key == board.key
    assert detect("https://ats.rippling.com/en-GB/jobs").boards == ()


@pytest.mark.parametrize(
    "link", ["jobs/ABCD99", "job/ABC-42", "careers/ZR-5555", "jobs/Careers?jobId=ZR-1", ""]
)
def test_zoho_job_links_the_adapter_documents(link: str) -> None:
    """The job links of the Zoho Recruit adapter name the default portal."""

    board = _only(f"https://acme.zohorecruit.com/{link}")

    assert board.base_url == "https://acme.zohorecruit.com/jobs/Careers"


@pytest.mark.parametrize(
    "url",
    [
        f"https://jobs.lever.co/{UUID}/apply",
        f"https://jobs.lever.co/{UUID.upper()}",
        f"https://jobs.ashbyhq.com/{UUID}/application",
        "https://boards.greenhouse.io/jobs/4012345",
        "https://boards.greenhouse.io/4012345",
        "https://apply.workable.com/A1B2C3D4E5/",
        "https://jobs.smartrecruiters.com/744000123456789-engineer",
        "https://jobs.gem.com/am9icG9zdDpFgfzkVhSJrW-sCsfQosvr",
        "https://careers.jobscore.com/careers/jobs/engineer-dpi9LtxFTluy3Z",
        "https://www.comeet.com/jobs/30.005/engineer/B1.23A",
    ],
)
def test_a_job_id_is_not_a_company(url: str) -> None:
    """A link that lost its company part is not turned into a board named after the job."""

    detection = detect(url)

    assert detection.boards == ()
    assert detection.system is not None


@pytest.mark.parametrize(
    "url",
    [
        "https://marketplace.bamboohr.com/careers",
        "https://documentation.bamboohr.com/careers",
        "https://documentation.bamboohr.com/docs/getting-started",
        "https://acme.bamboohr.com/",
        "https://acme.bamboohr.com/login.php",
        "https://acme.freshteam.com/login",
        "https://acme.eightfold.ai/careerhub",
        "https://assets-cdn.breezy.hr/",
        "https://acme.breezy.hr/dashboard",
        "https://docs.recruitee.com/reference",
        "https://acme.recruitee.com/admin",
        "https://support.teamtailor.com/en/articles/1",
        "https://jobs-support.icims.com/jobs/search",
        "https://careers-acme.icims.com/login",
    ],
)
def test_vendor_sites_and_other_pages_are_not_boards(url: str) -> None:
    """The vendor's own services, and pages of a customer that are no careers pages."""

    detection = detect(url)

    assert detection.boards == ()
    assert detection.system is not None


def test_a_stored_source_is_the_board_its_adapter_opens() -> None:
    """The page at a stored address is one board, also when the link names others."""

    gitlab = _only("https://job-boards.greenhouse.io/gitlab").key
    discord = _only("https://job-boards.greenhouse.io/discord").key
    embed = "https://boards.greenhouse.io/embed/job_board"
    workday = "https://acme.wd5.myworkdayjobs.com"

    assert stored_key("https://job-boards.greenhouse.io/gitlab?for=discord") == gitlab
    assert stored_key(f"{embed}?for=discord") == discord
    assert stored_key(f"{embed}?for=gitlab&for=discord") is None
    assert stored_key(f"{workday}/External") == _only(f"{workday}/EN-US/External").key
    assert stored_key(f"{workday}/en-us/External") == _only(f"{workday}/External").key
    for language in ("EN-US", "en-%55S", "en%2DUS", "%65n"):
        stored = f"{workday}/{language}/External"
        assert WorkdayAdapter._parse_board(stored)["site"] == language
        assert stored_key(stored) is None, stored


def test_a_link_naming_two_companies_gives_both_in_a_fixed_order() -> None:
    """The board in the path is first, then the ``for`` values as they appear."""

    detection = detect("https://boards.greenhouse.io/acme/jobs/1?for=zeta&for=beta&for=ACME")

    assert [board.base_url.rsplit("/", 1)[1] for board in detection.boards] == [
        "acme",
        "zeta",
        "beta",
    ]
    assert [board.decided_by[1].part for board in detection.boards] == ["path", "query", "query"]


def test_boards_that_differ_do_not_share_a_key() -> None:
    """The EU hosts, another Workday site and another portal are other boards."""

    links = [
        "https://boards.greenhouse.io/acme",
        "https://boards.eu.greenhouse.io/acme",
        "https://jobs.lever.co/acme",
        "https://jobs.eu.lever.co/acme",
        "https://acme.wd5.myworkdayjobs.com/External",
        "https://acme.wd5.myworkdayjobs.com/Interns",
        "https://careers-acme.icims.com/jobs/search",
        "https://uscareers-acme.icims.com/jobs/search",
    ]

    assert len({_only(link).key for link in links}) == len(links)
    assert (
        _only("https://acme.wd5.myworkdayjobs.com/de-DE/External").key
        == _only("https://acme.wd5.myworkdayjobs.com/external").key
    )


def test_only_boards_read_live_come_without_a_warning() -> None:
    """The caller is told when a run is likely to find nothing, or was never confirmed."""

    warnings = {system.live: _only(_board_link(system)).warning for system in SYSTEMS}

    assert warnings["yes"] is None
    assert "a run can find nothing" in str(warnings["rarely"])
    assert "could be read to confirm it" in str(warnings["unconfirmed"])


def test_suggested_name_is_free_and_long_enough() -> None:
    """Names are unique in the database and have at least two characters."""

    board = _only("https://jobs.lever.co/acme")

    assert suggest_name(board, frozenset()) == "acme"
    assert suggest_name(board, {"acme"}) == "acme-lever"
    assert suggest_name(board, {"acme", "acme-lever", "acme-lever-2"}) == "acme-lever-3"
    assert suggest_name(_only("https://jobs.lever.co/x"), frozenset()) == "x-lever"


def test_guide_lists_every_source_type_once() -> None:
    """The guide's table equals the code, and every other type is listed as not detected."""

    guide = GUIDE.read_text(encoding="utf-8")
    recognised, _, rest = guide.partition("## Not recognised")
    rows = re.findall(
        r"^\| ([^|]+) \| `(\w+)` \| `([^`]+)` \| (yes|rarely|unconfirmed) \|$", recognised, re.M
    )

    assert rows == [
        (system.label, system.source_type.value, system.form, system.live) for system in SYSTEMS
    ]
    listed = re.findall(r"`(\w+)`", rest.partition("\n## ")[0])
    assert sorted(listed) == sorted(
        {item.value for item in SourceType} - {system.source_type.value for system in SYSTEMS}
    )
