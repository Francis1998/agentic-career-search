"""Unit tests for the schema.org JobPosting JSON-LD adapter."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest

from autoapply_agent.adapters.jsonld import JsonLdAdapter
from autoapply_agent.db.models import Job
from autoapply_agent.schemas.jobs import JobRead
from autoapply_agent.services.job_search import is_remote_location
from autoapply_agent.services.resume_match import job_match_text
from autoapply_agent.services.skill_extraction import extract_skills

if TYPE_CHECKING:
    from _pytest.capture import CaptureFixture
    from _pytest.fixtures import FixtureRequest
    from _pytest.logging import LogCaptureFixture
    from _pytest.monkeypatch import MonkeyPatch
    from pytest_mock.plugin import MockerFixture


SINGLE_POSTING_HTML = """
<html><head>
<script type="application/ld+json">
{
  "@context": "https://schema.org",
  "@type": "JobPosting",
  "title": "Senior ML Engineer",
  "identifier": {"@type": "PropertyValue", "name": "Acme", "value": "R-4821"},
  "hiringOrganization": {"@type": "Organization", "name": "Acme Labs"},
  "jobLocation": {
    "@type": "Place",
    "address": {
      "@type": "PostalAddress",
      "addressLocality": "San Francisco",
      "addressRegion": "CA"
    }
  },
  "url": "/careers/R-4821"
}
</script>
</head><body></body></html>
"""


def test_jsonld_parses_single_posting() -> None:
    """A single JobPosting block should map cleanly onto a candidate."""

    adapter = JsonLdAdapter(user_agent="test-agent")
    jobs = adapter._parse_html("https://acme.example.com/careers", SINGLE_POSTING_HTML, max_jobs=10)

    assert len(jobs) == 1
    job = jobs[0]
    assert job.title == "Senior ML Engineer"
    assert job.external_id == "R-4821"
    assert job.company == "Acme Labs"
    assert job.location == "San Francisco, CA"
    assert job.url == "https://acme.example.com/careers/R-4821"


GRAPH_HTML = """
<script type="application/ld+json">
{
  "@context": "https://schema.org",
  "@graph": [
    {"@type": "Organization", "name": "Acme Labs"},
    {
      "@type": "JobPosting",
      "title": "Backend Engineer",
      "hiringOrganization": "Acme Labs",
      "url": "https://acme.example.com/jobs/1",
      "jobLocationType": "TELECOMMUTE"
    },
    {
      "@type": ["JobPosting", "WebPage"],
      "title": "Data Scientist",
      "url": "https://acme.example.com/jobs/2",
      "jobLocation": [
        {"@type": "Place", "address": {"addressLocality": "Berlin", "addressCountry": "DE"}}
      ]
    }
  ]
}
</script>
"""


def test_jsonld_parses_graph_and_remote_and_list_type() -> None:
    """@graph containers, TELECOMMUTE remote, and list @type are all handled."""

    adapter = JsonLdAdapter(user_agent="test-agent")
    jobs = adapter._parse_html("https://acme.example.com/careers", GRAPH_HTML, max_jobs=10)

    by_title = {job.title: job for job in jobs}
    assert set(by_title) == {"Backend Engineer", "Data Scientist"}
    assert by_title["Backend Engineer"].location == "Remote"
    assert by_title["Backend Engineer"].company == "Acme Labs"
    assert by_title["Data Scientist"].location == "Berlin, DE"


REMOTE_LIST_TYPE_HTML = """
<script type="application/ld+json">
{
  "@type": "JobPosting",
  "title": "Remote Platform Engineer",
  "url": "https://acme.example.com/jobs/remote-1",
  "jobLocationType": ["TELECOMMUTE"]
}
</script>
"""


def test_jsonld_marks_remote_when_location_type_is_a_list() -> None:
    """A list-valued ``jobLocationType`` of ``TELECOMMUTE`` must resolve to Remote.

    JSON-LD permits any property to be expressed as an array, so a remote-only
    posting may carry ``"jobLocationType": ["TELECOMMUTE"]`` instead of the
    scalar string. Such postings have no ``jobLocation`` block, so failing to
    recognise the list form leaves the location unset entirely.
    """

    adapter = JsonLdAdapter(user_agent="test-agent")
    jobs = adapter._parse_html(
        "https://acme.example.com/careers", REMOTE_LIST_TYPE_HTML, max_jobs=10
    )

    assert len(jobs) == 1
    assert jobs[0].location == "Remote"


MALFORMED_HTML = """
<script type="application/ld+json">{ this is not valid json </script>
<script type="application/ld+json">
{"@type": "JobPosting", "title": "Only Valid Role", "url": "https://acme.example.com/jobs/9"}
</script>
"""


def test_jsonld_skips_malformed_blocks() -> None:
    """A malformed JSON-LD block must not discard valid postings elsewhere."""

    adapter = JsonLdAdapter(user_agent="test-agent")
    jobs = adapter._parse_html("https://acme.example.com/careers", MALFORMED_HTML, max_jobs=10)

    assert len(jobs) == 1
    assert jobs[0].title == "Only Valid Role"
    assert jobs[0].company == "acme.example.com"


DUPLICATE_URL_HTML = """
<script type="application/ld+json">
[
  {"@type": "JobPosting", "title": "Role A", "url": "https://acme.example.com/jobs/1"},
  {"@type": "JobPosting", "title": "Role A Duplicate", "url": "https://acme.example.com/jobs/1"}
]
</script>
"""


def test_jsonld_deduplicates_by_url() -> None:
    """Postings sharing a URL should collapse to a single candidate."""

    adapter = JsonLdAdapter(user_agent="test-agent")
    jobs = adapter._parse_html("https://acme.example.com/careers", DUPLICATE_URL_HTML, max_jobs=10)

    assert len(jobs) == 1
    assert jobs[0].title == "Role A"


def test_wrapped_posting_urls_resolve_before_deduplication() -> None:
    html = """
    <script type="application/ld+json">
    [
      {"@type":"JobPosting", "title":"First", "url":[null, " ", {"@id":"_:b0"}, "/jobs/one"]},
      {"@type":"JobPosting", "title":"Mirror", "url":{"@id":"/jobs/one"}},
      {"@type":"JobPosting", "title":"Second", "url":[{"@id":"two"}]},
      {"@type":"JobPosting", "title":"No link", "url":[{"name":"no link"}, {"@id":"urn:demo:4"}]}
    ]
    </script>
    """
    board = "https://board.example/careers/list"
    jobs = JsonLdAdapter("test-agent")._parse_html(board, html, max_jobs=10)

    assert [(job.title, job.url) for job in jobs] == [
        ("First", "https://board.example/jobs/one"),
        ("Second", "https://board.example/careers/two"),
        ("No link", board),
    ]


def test_hostless_absolute_urls_do_not_hide_valid_posting_links() -> None:
    board = "https://board.example/careers/list"
    html = """
    <script type="application/ld+json">
    [
      {"@type":"JobPosting", "title":"First", "url":["https://", "/jobs/one"]},
      {"@type":"JobPosting", "title":"Second",
       "url":[{"@id":"https:/broken"}, "//jobs.example/two"]},
      {"@type":"JobPosting", "title":"No link", "url":"https:/broken"}
    ]
    </script>
    """
    jobs = JsonLdAdapter("test-agent")._parse_html(board, html, max_jobs=10)

    assert [job.url for job in jobs] == [
        "https://board.example/jobs/one",
        "https://jobs.example/two",
        board,
    ]


@pytest.mark.parametrize(
    ("unusable", "next_link", "expected"),
    [
        ("//", "/jobs/one", "https://board.example/jobs/one"),
        ("//?old", "two?remote=1#role", "https://board.example/careers/two?remote=1#role"),
        (
            "https://jobs.example:bad/jobs/one",
            "https://careers.example:8443/jobs/two",
            "https://careers.example:8443/jobs/two",
        ),
        (
            "https://jobs.example:70000/jobs/one",
            "//[2001:db8::1]:8443/jobs/three",
            "https://[2001:db8::1]:8443/jobs/three",
        ),
        ("//jobs.example:bad/old", "/jobs/four", "https://board.example/jobs/four"),
        (
            "https://bad host.example/old",
            "https://JOBS.example:443/jobs/five",
            "https://JOBS.example:443/jobs/five",
        ),
    ],
    ids=[
        "empty-authority",
        "empty-authority-with-query",
        "nonnumeric-port",
        "high-port",
        "network-path-port",
        "invalid-host",
    ],
)
def test_invalid_authorities_do_not_mask_the_next_posting_link(
    unusable: str, next_link: str, expected: str
) -> None:
    posting = {"@type": "JobPosting", "title": "Engineer", "url": [unusable, next_link]}
    html = f'<script type="application/ld+json">{json.dumps(posting)}</script>'
    jobs = JsonLdAdapter("test-agent")._parse_html("https://board.example/careers/list", html, 1)

    assert [job.url for job in jobs] == [expected]


URLLESS_POSTINGS_HTML = """
<script type="application/ld+json">
[
  {"@type": "JobPosting", "title": "Platform Engineer"},
  {"@type": "JobPosting", "title": "Site Reliability Engineer"}
]
</script>
"""


def test_jsonld_keeps_distinct_postings_without_explicit_url() -> None:
    """Distinct postings that omit their own URL must not collapse under dedup.

    A ``JobPosting`` block need not carry a ``url``; when absent the candidate
    falls back to ``base_url``. Deduplicating solely on that shared fallback URL
    silently discarded every url-less posting after the first. Distinct roles
    must each survive, keyed apart by title.
    """

    adapter = JsonLdAdapter(user_agent="test-agent")
    jobs = adapter._parse_html(
        "https://acme.example.com/careers", URLLESS_POSTINGS_HTML, max_jobs=10
    )

    assert {job.title for job in jobs} == {"Platform Engineer", "Site Reliability Engineer"}
    assert all(job.url == "https://acme.example.com/careers" for job in jobs)


IRI_AND_CURIE_TYPE_HTML = """
<script type="application/ld+json">
{"@type": "http://schema.org/JobPosting", "title": "Staff ML Engineer",
 "url": "https://acme.example.com/jobs/iri"}
</script>
<script type="application/ld+json">
{"@type": "schema:JobPosting", "title": "Applied Scientist",
 "url": "https://acme.example.com/jobs/curie"}
</script>
<script type="application/ld+json">
{"@type": ["https://schema.org/JobPosting", "WebPage"], "title": "MLOps Engineer",
 "url": "https://acme.example.com/jobs/iri-list"}
</script>
"""


def test_jsonld_recognizes_iri_and_curie_type_forms() -> None:
    """Fully-qualified IRI and prefixed CURIE ``@type`` forms must be parsed.

    schema.org lets a ``@type`` be written as the bare term, a fully-qualified
    IRI (``https://schema.org/JobPosting``), or a context-prefixed CURIE
    (``schema:JobPosting``). Matching only the bare term silently dropped every
    posting emitted with an IRI/CURIE type, which some real applicant tracking
    systems produce. All three forms must resolve to a candidate.
    """

    adapter = JsonLdAdapter(user_agent="test-agent")
    jobs = adapter._parse_html(
        "https://acme.example.com/careers", IRI_AND_CURIE_TYPE_HTML, max_jobs=10
    )

    assert {job.title for job in jobs} == {
        "Staff ML Engineer",
        "Applied Scientist",
        "MLOps Engineer",
    }


def test_jsonld_type_term_ignores_lookalike_types() -> None:
    """A type whose local term is not exactly ``JobPosting`` must be rejected.

    Reducing an IRI/CURIE to its local term must not over-match unrelated types
    such as ``SomeJobPosting`` or ``JobPostingList`` that merely embed the term.
    """

    lookalike_html = (
        '<script type="application/ld+json">'
        '{"@type": "SomeJobPosting", "title": "Not A Posting", "url": "https://x/1"}'
        "</script>"
        '<script type="application/ld+json">'
        '{"@type": "https://schema.org/JobPostingList", "title": "Also Not", "url": "https://x/2"}'
        "</script>"
    )
    adapter = JsonLdAdapter(user_agent="test-agent")
    jobs = adapter._parse_html("https://acme.example.com/careers", lookalike_html, max_jobs=10)

    assert jobs == []


LIST_HIRING_ORG_HTML = """
<script type="application/ld+json">
{
  "@type": "JobPosting",
  "title": "Principal Engineer",
  "url": "https://acme.example.com/jobs/list-org",
  "hiringOrganization": [{"@type": "Organization", "name": "Acme Labs"}]
}
</script>
"""


def test_jsonld_extracts_company_when_hiring_organization_is_a_list() -> None:
    """A list-wrapped ``hiringOrganization`` must still yield its company name.

    JSON-LD permits any property to be expressed as an array, so a posting may
    carry ``"hiringOrganization": [{"@type": "Organization", "name": ...}]``.
    ``jobLocation`` already handled that list form, but ``hiringOrganization``
    did not: the wrapped organization name was silently dropped and the company
    fell back to the host-derived token. The real organization name must win.
    """

    adapter = JsonLdAdapter(user_agent="test-agent")
    jobs = adapter._parse_html(
        "https://boards.example.com/careers", LIST_HIRING_ORG_HTML, max_jobs=10
    )

    assert len(jobs) == 1
    assert jobs[0].company == "Acme Labs"


LIST_ADDRESS_HTML = """
<script type="application/ld+json">
{
  "@type": "JobPosting",
  "title": "Platform Engineer",
  "url": "https://careers.example.com/jobs/1",
  "hiringOrganization": {"@type": "Organization", "name": "Acme"},
  "jobLocation": {
    "@type": "Place",
    "address": [{
      "@type": "PostalAddress",
      "addressLocality": "Austin",
      "addressRegion": "TX",
      "addressCountry": "US"
    }]
  }
}
</script>
"""


def test_jsonld_extracts_location_when_address_is_a_list() -> None:
    """A list-wrapped ``Place.address`` must still yield a location string.

    JSON-LD permits any property as an array, so a Place may carry
    ``"address": [{"@type": "PostalAddress", ...}]``. ``jobLocation`` already
    handled a list of Places, and ``hiringOrganization`` handled a list of orgs,
    but ``_place_to_string`` previously required ``address`` to be a string or
    dict and dropped the list form — leaving ``location=None`` for otherwise
    complete postings. The first resolvable PostalAddress must win.
    """

    adapter = JsonLdAdapter(user_agent="test-agent")
    jobs = adapter._parse_html(
        "https://careers.example.com/careers", LIST_ADDRESS_HTML, max_jobs=10
    )

    assert len(jobs) == 1
    assert jobs[0].location == "Austin, TX, US"


def test_jsonld_honors_zero_max_jobs() -> None:
    """A non-positive max_jobs must yield no candidates."""

    adapter = JsonLdAdapter(user_agent="test-agent")
    jobs = adapter._parse_html("https://acme.example.com/careers", SINGLE_POSTING_HTML, max_jobs=0)

    assert jobs == []


TELECOMMUTE_IRI_HTML = """
<script type="application/ld+json">
{
  "@type": "JobPosting",
  "title": "Distributed Systems Engineer",
  "url": "https://careers.example.com/jobs/remote-1",
  "hiringOrganization": {"@type": "Organization", "name": "Acme"},
  "jobLocationType": "https://schema.org/Telecommute"
}
</script>
"""


def test_jsonld_recognises_telecommute_iri_and_curie() -> None:
    """IRI/CURIE ``jobLocationType`` values must still map to Remote.

    ``@type`` already reduces IRIs/CURIEs via ``_type_term``, but
    ``_is_remote`` previously required the exact bare string ``TELECOMMUTE``.
    Emitters that publish ``https://schema.org/Telecommute`` or
    ``schema:Telecommute`` were left with ``location=None``.
    """

    adapter = JsonLdAdapter(user_agent="test-agent")
    iri_jobs = adapter._parse_html(
        "https://careers.example.com/careers", TELECOMMUTE_IRI_HTML, max_jobs=10
    )
    assert len(iri_jobs) == 1
    assert iri_jobs[0].location == "Remote"

    curie_html = TELECOMMUTE_IRI_HTML.replace(
        "https://schema.org/Telecommute", "schema:Telecommute"
    )
    curie_jobs = adapter._parse_html("https://careers.example.com/careers", curie_html, max_jobs=10)
    assert len(curie_jobs) == 1
    assert curie_jobs[0].location == "Remote"


DETROIT_OFFICE: dict[str, object] = {
    "@type": "Place",
    "address": {
        "@type": "PostalAddress",
        "addressLocality": "Detroit",
        "addressRegion": "MI",
        "addressCountry": "US",
    },
}
LEGACY_TELECOMMUTE = {"@type": "PropertyValue", "value": "TELECOMMUTE"}


def _location(posting: dict[str, object]) -> str | None:
    """Parse one embedded JobPosting with ``posting``'s properties; return its location."""

    document = {
        "@context": "https://schema.org/",
        "@type": "JobPosting",
        "title": "Platform Engineer",
        "url": "https://careers.example.com/jobs/1",
        "hiringOrganization": {"@type": "Organization", "name": "Acme"},
        **posting,
    }
    html = f'<script type="application/ld+json">{json.dumps(document)}</script>'
    adapter = JsonLdAdapter(user_agent="test-agent")
    jobs = adapter._parse_html("https://careers.example.com/careers", html, max_jobs=10)
    assert len(jobs) == 1
    return jobs[0].location


@pytest.mark.parametrize(
    "posting",
    [
        pytest.param(
            {"jobLocation": DETROIT_OFFICE, "jobLocationType": "TELECOMMUTE"},
            id="jobLocationType",
        ),
        pytest.param(
            {"jobLocation": [DETROIT_OFFICE], "jobLocationType": ["telecommute"]},
            id="list-values-lowercase",
        ),
        pytest.param(
            {"jobLocation": {**DETROIT_OFFICE, "additionalProperty": LEGACY_TELECOMMUTE}},
            id="legacy-additionalProperty",
        ),
        pytest.param(
            {
                "jobLocation": [
                    {
                        **DETROIT_OFFICE,
                        "additionalProperty": [{"@type": "PropertyValue", "value": "Telecommute"}],
                    }
                ]
            },
            id="legacy-additionalProperty-list",
        ),
    ],
)
def test_jsonld_telecommute_posting_with_an_office_is_remote(posting: dict[str, object]) -> None:
    """A TELECOMMUTE posting that also lists an office is remote, not on-site.

    Google's work-from-home markup uses ``jobLocation`` + ``jobLocationType: TELECOMMUTE``
    for a job done at the office *or* fully from home, and still accepts the older
    ``jobLocation.additionalProperty`` ``TELECOMMUTE`` form. Only remote postings
    without an office used to become ``Remote``; these kept the bare office location,
    so the remote filter, exports, the feed and MCP results called them on-site.
    """

    location = _location(posting)

    assert location == "Remote - Detroit, MI, US"
    assert is_remote_location(location)


@pytest.mark.parametrize(
    ("posting", "expected"),
    [
        pytest.param(
            {
                "applicantLocationRequirements": {"@type": "Country", "name": "USA"},
                "jobLocationType": "TELECOMMUTE",
            },
            "Remote - USA",
            id="regions-without-office",
        ),
        pytest.param(
            {
                "jobLocation": DETROIT_OFFICE,
                "applicantLocationRequirements": [
                    {"@type": "State", "name": "Michigan, USA"},
                    {"@type": "State", "name": "Texas, USA"},
                ],
                "jobLocationType": "TELECOMMUTE",
            },
            "Remote - Detroit, MI, US / Michigan, USA / Texas, USA",
            id="office-and-regions",
        ),
        pytest.param(
            {"applicantLocationRequirements": "Canada", "jobLocationType": "TELECOMMUTE"},
            "Remote - Canada",
            id="text-region",
        ),
        pytest.param(
            {
                "applicantLocationRequirements": {"@type": "Country", "name": ["USA"]},
                "jobLocationType": "TELECOMMUTE",
            },
            "Remote - USA",
            id="list-valued-region-name",
        ),
        pytest.param(
            {"applicantLocationRequirements": {"@type": "Country", "name": "USA"}},
            "Remote - USA",
            id="regions-without-jobLocationType",
        ),
        pytest.param(
            {
                "jobLocation": {
                    "@type": "Place",
                    "address": {"addressLocality": "Remote", "addressCountry": "US"},
                },
                "jobLocationType": "TELECOMMUTE",
            },
            "Remote, US",
            id="office-already-says-remote",
        ),
    ],
)
def test_jsonld_remote_postings_name_their_remote_eligible_regions(
    posting: dict[str, object], expected: str
) -> None:
    """``applicantLocationRequirements`` lists where remote employees may be located.

    The regions follow the office in the location, so location filters match them.
    schema.org's own example marks a telecommute job with the regions alone (no
    ``jobLocationType``, no office), which is remote as well.
    """

    location = _location(posting)

    assert location == expected
    assert is_remote_location(location)


@pytest.mark.parametrize(
    ("posting", "expected"),
    [
        pytest.param({"jobLocation": DETROIT_OFFICE}, "Detroit, MI, US", id="on-site"),
        pytest.param(
            {
                "jobLocation": DETROIT_OFFICE,
                "applicantLocationRequirements": {"@type": "State", "name": "Michigan, USA"},
            },
            "Detroit, MI, US",
            id="office-and-regions-without-telecommute",
        ),
        pytest.param(
            {
                "jobLocationType": "HYBRID",
                "applicantLocationRequirements": {"@type": "Country", "name": "USA"},
            },
            None,
            id="declared-non-telecommute-type",
        ),
        pytest.param(
            {
                "jobLocation": {"@type": "Place", "name": "Detroit headquarters"},
                "applicantLocationRequirements": {"@type": "Country", "name": "USA"},
            },
            None,
            id="office-without-address-and-regions",
        ),
        pytest.param(
            {
                "jobLocation": {
                    **DETROIT_OFFICE,
                    "additionalProperty": {"@type": "PropertyValue", "name": "team", "value": "IT"},
                }
            },
            "Detroit, MI, US",
            id="unrelated-additionalProperty",
        ),
    ],
)
def test_jsonld_on_site_and_hybrid_postings_stay_non_remote(
    posting: dict[str, object], expected: str | None
) -> None:
    """Only TELECOMMUTE (or regions with no office) marks a posting remote.

    ``TELECOMMUTE`` means 100% remote, so a posting without it keeps its office, even
    when it names applicant regions: hybrid roles must not leak into ``remote=true``.
    """

    location = _location(posting)

    assert location == expected
    assert not is_remote_location(location)


def _posting_html(**fields: object) -> str:
    """A page with one JobPosting carrying ``fields`` besides a title and URL."""

    posting = {"@type": "JobPosting", "title": "Engineer", "url": "/jobs/1", **fields}
    return f'<script type="application/ld+json">{json.dumps(posting)}</script>'


GOOGLE_BASE_SALARY = {
    "@type": "MonetaryAmount",
    "currency": "USD",
    "value": {
        "@type": "QuantitativeValue",
        "minValue": 120000,
        "maxValue": 150000,
        "unitText": "YEAR",
    },
}


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"baseSalary": GOOGLE_BASE_SALARY}, (120_000, 150_000, "USD", "year", "structured")),
        (
            {
                "salaryCurrency": "EUR",
                "baseSalary": {"value": {"value": 40.0, "unitText": "HOUR"}},
            },
            (40, 40, "EUR", "hour", "structured"),
        ),
        (
            {
                "description": "&lt;p&gt;The base pay range is $95,000&amp;ndash;$105,000."
                "&lt;/p&gt;&lt;p&gt;$1,000 learning budget&lt;/p&gt;"
            },
            (95_000, 105_000, "USD", "year", "description"),
        ),
        (
            # Unusable structured pay (no unitText) falls back to the description.
            {
                "baseSalary": {"currency": "USD", "value": {"value": 50}},
                "description": "<p>Pay: $50 per hour</p>",
            },
            (50, 50, "USD", "hour", "description"),
        ),
    ],
)
def test_jsonld_maps_base_salary_then_description_pay(
    fields: dict[str, object], expected: tuple[float, float, str, str, str]
) -> None:
    adapter = JsonLdAdapter(user_agent="test-agent")

    (job,) = adapter._parse_html("https://acme.example.com", _posting_html(**fields), 10)

    pay = job.compensation
    assert pay is not None
    assert (pay.min_amount, pay.max_amount, pay.currency, pay.interval, pay.source) == expected


@pytest.mark.parametrize(
    "fields",
    [
        {},
        {"description": "Competitive salary, $50 stipend and a $5M Series A."},
        {
            "estimatedSalary": {
                "@type": "MonetaryAmountDistribution",
                "currency": "USD",
                "median": 140000,
                "unitText": "YEAR",
            }
        },
    ],
)
def test_jsonld_without_stated_pay_has_no_compensation(fields: dict[str, object]) -> None:
    adapter = JsonLdAdapter(user_agent="test-agent")

    (job,) = adapter._parse_html("https://acme.example.com", _posting_html(**fields), 10)

    assert job.compensation is None


def test_jsonld_oversized_base_salary_leaves_pay_null_and_keeps_the_job() -> None:
    adapter = JsonLdAdapter(user_agent="test-agent")
    base_salary = '{"currency": "USD", "value": {"value": 1' + "0" * 400 + ', "unitText": "YEAR"}}'
    page = (
        '<script type="application/ld+json">{"@type": "JobPosting", "title": "Engineer", '
        f'"url": "/jobs/1", "baseSalary": {base_salary}}}</script>'
    )

    (job,) = adapter._parse_html("https://acme.example.com", page, 10)

    assert job.compensation is None


def _description_of(value: object) -> object:
    """Return the ``raw`` description of one posting whose ``description`` is ``value``."""

    posting = {"@type": "JobPosting", "title": "Platform Engineer", "description": value}
    html = f'<script type="application/ld+json">{json.dumps(posting)}</script>'
    [job] = JsonLdAdapter(user_agent="test-agent")._parse_html(
        "https://acme.example.com/careers", html, max_jobs=5
    )
    assert job.raw is not None and job.raw["source"] == "jsonld"
    return job.raw.get("description")


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (
            "<p>Run <b>Kubernetes</b> clusters.</p><ul><li>Python</li><li>Terraform</li></ul>",
            "Run Kubernetes clusters.\nPython\nTerraform",
        ),
        ("&lt;p&gt;R&amp;amp;D in Go&lt;/p&gt;", "R&D in Go"),
        (
            "&amp;lt;p&amp;gt;Go&amp;lt;/p&amp;gt;&amp;lt;p&amp;gt;Rust&amp;lt;/p&amp;gt;",
            "Go\nRust",
        ),
        (f'<img src="{"A" * 11_000}"><p>Kafka</p>', "Kafka"),
        ("<style>p{}</style><p>Latency < 5 ms, R&D</p>", "Latency < 5 ms, R&D"),
        ("&lt;script&gt;x()&lt;/script&gt;&lt;p&gt;Go&lt;/p&gt;", "Go"),
        ("Python<br>Go &lt; 1.30", "Python\nGo < 1.30"),
        ("<div>" * 3_000 + "Python", "Python"),
        (["Python", " ", "Kafka"], "Python\nKafka"),
        ("Python\tand\r\nKafka\u0000\ud83d", "Python and\nKafka"),
        ("x" * 20_000, "x" * 10_000),
        ("<p> </p>", None),
        ({"text": "Python"}, None),
        (None, None),
    ],
    ids=[
        *("html", "escaped", "twice-escaped", "long-attribute", "style"),
        *("escaped-script", "less-than", "nested"),
        *("list", "control", "long", "blank", "object", "absent"),
    ],
)
def test_jsonld_keeps_a_bounded_plain_text_description(value: object, expected: object) -> None:
    """The posting's own text is kept for matching; an unusable one adds no key."""

    assert _description_of(value) == expected


def test_captured_description_reaches_skill_matching_and_the_api() -> None:
    """Skills named only in the body are found, and the stored job can be served as JSON."""

    raw = {"description": _description_of("<li>Kubernetes and Terraform \ud83d</li>")}
    job = Job(
        id=1,
        run_id="r",
        title="Platform Engineer",
        url="https://acme.example.com/jobs/1",
        score=0.5,
        plan_steps=[],
        raw=raw,
        created_at=datetime(2026, 12, 29, tzinfo=UTC),
    )

    assert {"kubernetes", "terraform"} <= set(extract_skills(job_match_text(job)))
    assert "Kubernetes and Terraform" in JobRead.model_validate(job).model_dump_json()
