"""Skill demand over the captured jobs: which skills they ask for and what they pay.

Deterministic, read-only and offline (no LLM, no network, no table of its own):

* Jobs come from :func:`~autoapply_agent.services.job_search.iter_jobs` with the filters and
  the de-duplication of ``GET /jobs``. At most ``MAX_SCANNED_JOBS`` (5,000), newest first,
  are read in batches; the report says when that cap left jobs out.
* A job counts once for every lexicon skill its title or description mentions, with the
  text and the extractor of ``POST /jobs/match``.
* **Share** = jobs that mention the skill / analyzed jobs, with the Wilson 95 % interval of
  the application analytics.
* **Pay** is the median of the midpoints of the annualized ranges, over the jobs that state
  pay in one currency. Amounts are never converted, and a median over fewer than
  :data:`MIN_PAY_JOBS` jobs is not shown.

The gap compares the same demand with a
:class:`~autoapply_agent.services.resume_match.ResumeProfile`, which holds no resume text.
"""

from __future__ import annotations

import csv
import io
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from sqlalchemy.ext.asyncio import AsyncSession

from autoapply_agent.core.time import utc_now
from autoapply_agent.db.models import Job
from autoapply_agent.schemas.skill_demand import (
    DEFAULT_SKILL_LIMIT,
    MAX_SCANNED_JOBS,
    ResumeSkillDemandRead,
    SkillDemandRead,
    SkillDemandReport,
    SkillGapReport,
    SkillPayRead,
)
from autoapply_agent.services.application_analytics import (
    SMALL_SAMPLE_MIN_N,
    percentile,
    wilson_interval,
)
from autoapply_agent.services.application_analytics_render import markdown_escape, percent
from autoapply_agent.services.job_export import neutralize_csv_cell, rfc3339, rfc3339_exact
from autoapply_agent.services.job_search import JobSearchFilters, iter_jobs, search_jobs
from autoapply_agent.services.resume_match import ResumeProfile, has_description, job_match_text
from autoapply_agent.services.skill_extraction import extract_skills

MIN_PAY_JOBS = SMALL_SAMPLE_MIN_N
"""Fewest jobs a pay median is shown for."""
SKILL_CSV_COLUMNS: tuple[str, ...] = (
    "skill",
    "jobs",
    "jobs_analyzed",
    "share",
    "ci_low",
    "ci_high",
    "pay_currency",
    "pay_jobs",
    "pay_median_annual",
    "jobs_matching",
    "jobs_without_description",
    "scan_limit_reached",
)
"""CSV header; the last three columns repeat the report's coverage on every row."""


class SkillSort(StrEnum):
    """Orderings of the demand report."""

    DEMAND = "demand"
    PAY = "pay"
    NAME = "name"


@dataclass(frozen=True, slots=True)
class SkillOptions:
    """What to count and show, apart from the job filters.

    Attributes:
        min_jobs: Drop skills that fewer jobs mention.
        limit: Skills returned (per list for the gap).
        sort: Ordering of the demand report.
        pay_currency: ISO 4217 currency of the pay medians; None picks the most common one.
        described_only: Leave out jobs without a description.
    """

    min_jobs: int = 1
    limit: int = DEFAULT_SKILL_LIMIT
    sort: SkillSort = SkillSort.DEMAND
    pay_currency: str | None = None
    described_only: bool = False


@dataclass(slots=True)
class SkillScan:
    """Counts collected from the scanned jobs.

    Attributes:
        matching: Jobs that match the filters.
        scanned: Jobs read.
        without_description: Scanned jobs without a usable description.
        analyzed: Denominator of the shares.
        without_skills: Analyzed jobs that mention no lexicon skill.
        limit: Cap on ``scanned``.
        mentions: Analyzed jobs per skill.
        pay: ``(currency, annualized midpoint, skills)`` of each analyzed job stating pay.
    """

    limit: int
    matching: int = 0
    scanned: int = 0
    without_description: int = 0
    analyzed: int = 0
    without_skills: int = 0
    mentions: Counter[str] = field(default_factory=Counter)
    pay: list[tuple[str, float, tuple[str, ...]]] = field(default_factory=list)


def pay_currency_error(
    pay_currency: str | None, filters: JobSearchFilters
) -> tuple[str, str] | None:
    """Explain why the pay medians cannot use ``pay_currency`` with these filters.

    Args:
        pay_currency: Requested currency of the medians.
        filters: Job filters.

    Returns:
        ``(parameter, message)``, or None when the request is consistent.
    """

    if None in (pay_currency, filters.salary_currency) or pay_currency == filters.salary_currency:
        return None
    return (
        "pay_currency",
        f"salary_currency={filters.salary_currency} keeps only jobs paying in "
        f"{filters.salary_currency}; use the same pay_currency or drop one of them",
    )


def _midpoint(job: Job) -> float | None:
    """Middle of the annualized range a job states, or None without pay."""

    if job.salary_min_annual is None or job.salary_max_annual is None:
        return None
    return (job.salary_min_annual + job.salary_max_annual) / 2


async def scan_jobs(
    session: AsyncSession,
    filters: JobSearchFilters,
    *,
    described_only: bool = False,
    max_jobs: int = MAX_SCANNED_JOBS,
) -> SkillScan:
    """Count skill mentions and stated pay over the newest matching jobs.

    Args:
        session: Active async DB session (only read).
        filters: The ``GET /jobs`` filters and dedupe mode (newest first).
        described_only: Leave out jobs without a description.
        max_jobs: Cap on the jobs read.

    Returns:
        The counts.
    """

    scan = SkillScan(limit=max_jobs)
    async for job in iter_jobs(session, filters, limit=max_jobs + 1):
        if scan.scanned == max_jobs:
            # One more job than the cap: count what the numbers leave out.
            total = (await search_jobs(session, filters, limit=1)).total
            scan.matching = max(total, max_jobs + 1)
            return scan
        scan.scanned += 1
        if not has_description(job):
            scan.without_description += 1
            if described_only:
                continue
        scan.analyzed += 1
        skills = tuple(extract_skills(job_match_text(job)))
        scan.mentions.update(skills)
        if not skills:
            scan.without_skills += 1
        midpoint = _midpoint(job)
        if job.salary_currency is not None and midpoint is not None:
            scan.pay.append((job.salary_currency, midpoint, skills))
    scan.matching = scan.scanned
    return scan


def _median(amounts: Sequence[float]) -> int | None:
    """Median in whole currency units, or None below :data:`MIN_PAY_JOBS` amounts."""

    value = percentile(amounts, 0.5) if len(amounts) >= MIN_PAY_JOBS else None
    return None if value is None else round(value)


def _pay(scan: SkillScan, requested: str | None) -> tuple[SkillPayRead, dict[str, list[float]]]:
    """Choose the one pay currency; return its summary and its amounts per skill."""

    by_currency = Counter(currency for currency, _, _ in scan.pay)
    currency = requested
    basis: Literal["requested", "most_common"] | None = "requested" if requested else None
    if currency is None and by_currency:
        currency = min(by_currency, key=lambda code: (-by_currency[code], code))
        basis = "most_common"
    amounts: list[float] = []
    per_skill: dict[str, list[float]] = {}
    for code, midpoint, skills in scan.pay:
        if code == currency:
            amounts.append(midpoint)
            for skill in skills:
                per_skill.setdefault(skill, []).append(midpoint)
    summary = SkillPayRead(
        currency=currency,
        currency_basis=basis,
        min_jobs=MIN_PAY_JOBS,
        jobs_by_currency=dict(sorted(by_currency.items(), key=lambda item: (-item[1], item[0]))),
        pay_jobs=len(amounts),
        pay_median_annual=_median(amounts),
    )
    return summary, per_skill


def _demand(scan: SkillScan, per_skill: dict[str, list[float]]) -> list[SkillDemandRead]:
    """One row per mentioned skill, most demanded first (ties: alphabetical)."""

    rows = []
    for skill, jobs in sorted(scan.mentions.items(), key=lambda item: (-item[1], item[0])):
        low, high = wilson_interval(jobs, scan.analyzed) or (0.0, 1.0)
        amounts = per_skill.get(skill, [])
        rows.append(
            SkillDemandRead(
                skill=skill,
                jobs=jobs,
                share=round(jobs / scan.analyzed, 4),
                ci_low=round(low, 4),
                ci_high=round(high, 4),
                pay_jobs=len(amounts),
                pay_median_annual=_median(amounts),
            )
        )
    return rows


def _jobs(count: int) -> str:
    """``1 job`` or ``2 jobs``."""

    return f"{count} job" if count == 1 else f"{count} jobs"


def _notes(scan: SkillScan, pay: SkillPayRead, *, described_only: bool) -> list[str]:
    """Plain sentences on what the numbers mean and leave out."""

    notes = [
        "These are the jobs you collected, not the job market: your sources, searches and "
        "filters decide what is counted."
    ]
    if scan.matching > scan.scanned:
        notes.append(
            f"Partial: {scan.matching} jobs match, and only the newest {scan.scanned} were "
            "read. Narrow the filters to cover all of them."
        )
    if scan.without_description:
        missing = f"{scan.without_description} of {_jobs(scan.scanned)} had no stored description"
        notes.append(
            f"{missing} and were left out."
            if described_only
            else f"{missing}, so only the title was read and skills are undercounted. "
            "described_only=true leaves such jobs out."
        )
    if 0 < scan.analyzed < SMALL_SAMPLE_MIN_N:
        notes.append(f"Small sample: {_jobs(scan.analyzed)}. Do not read much into the shares.")
    if pay.currency is not None:
        notes.append(
            f"Pay is the median midpoint of the annualized ranges stated in {pay.currency}, "
            f"shown for {pay.min_jobs} or more jobs. It is an association: it says what jobs "
            "that mention a skill state, not what the skill is worth."
        )
        others = {c: n for c, n in pay.jobs_by_currency.items() if c != pay.currency}
        if others:
            listed = ", ".join(f"{code} {count}" for code, count in others.items())
            notes.append(f"Pay in other currencies is never converted and is left out ({listed}).")
    return notes


def _filters_read(
    filters: JobSearchFilters, options: SkillOptions
) -> dict[str, str | int | float | bool]:
    """The filters in effect, without unset ones and without the job ordering."""

    values: dict[str, Any] = {
        name: rfc3339_exact(value) if isinstance(value, datetime) else value
        for name, value in asdict(filters).items()
        if value is not None and name != "sort"
    }
    return {**values, "described_only": options.described_only, "min_jobs": options.min_jobs}


def _scan_fields(
    scan: SkillScan, filters: JobSearchFilters, options: SkillOptions, pay: SkillPayRead
) -> dict[str, Any]:
    """The fields both reports share (:class:`SkillScanRead`)."""

    return {
        "generated_at": utc_now(),
        "filters": _filters_read(filters, options),
        "jobs_matching": scan.matching,
        "jobs_scanned": scan.scanned,
        "jobs_without_description": scan.without_description,
        "jobs_analyzed": scan.analyzed,
        "jobs_without_skills": scan.without_skills,
        "scan_limit": scan.limit,
        "scan_limit_reached": scan.matching > scan.scanned,
        "pay": pay,
        "notes": _notes(scan, pay, described_only=options.described_only),
    }


def _sorted(rows: Iterable[SkillDemandRead], sort: SkillSort) -> list[SkillDemandRead]:
    """Reorder demand-ranked rows; the sorts are stable, so demand breaks ties."""

    if sort == SkillSort.NAME:
        return sorted(rows, key=lambda row: row.skill)
    if sort == SkillSort.PAY:
        return sorted(
            rows, key=lambda row: (row.pay_median_annual is None, -(row.pay_median_annual or 0))
        )
    return list(rows)


async def skill_demand(
    session: AsyncSession,
    filters: JobSearchFilters,
    options: SkillOptions,
    *,
    max_jobs: int = MAX_SCANNED_JOBS,
) -> SkillDemandReport:
    """Report the skills the matching jobs mention.

    Args:
        session: Active async DB session (only read).
        filters: Job filters and dedupe mode.
        options: Thresholds, ordering and pay currency.
        max_jobs: Cap on the jobs read.

    Returns:
        The demand report.
    """

    scan = await scan_jobs(
        session, filters, described_only=options.described_only, max_jobs=max_jobs
    )
    pay, per_skill = _pay(scan, options.pay_currency or filters.salary_currency)
    rows = [row for row in _demand(scan, per_skill) if row.jobs >= options.min_jobs]
    return SkillDemandReport(
        **_scan_fields(scan, filters, options, pay),
        sort=options.sort.value,
        total=len(rows),
        skills=_sorted(rows, options.sort)[: options.limit],
    )


async def skill_gap(
    session: AsyncSession,
    filters: JobSearchFilters,
    options: SkillOptions,
    profile: ResumeProfile,
    *,
    max_jobs: int = MAX_SCANNED_JOBS,
) -> SkillGapReport:
    """Split the demanded skills into those a resume has and those it lacks.

    Args:
        session: Active async DB session (only read).
        filters: Job filters and dedupe mode.
        options: Thresholds and pay currency (``sort`` is ignored: demand order).
        profile: Resume profile; a skill the resume implies counts as present.
        max_jobs: Cap on the jobs read.

    Returns:
        The gap report.
    """

    scan = await scan_jobs(
        session, filters, described_only=options.described_only, max_jobs=max_jobs
    )
    pay, per_skill = _pay(scan, options.pay_currency or filters.salary_currency)
    rows = [row for row in _demand(scan, per_skill) if row.jobs >= options.min_jobs]
    present = [
        ResumeSkillDemandRead(
            **row.model_dump(), implied_by=list(profile.implied.get(row.skill, ()))
        )
        for row in rows
        if row.skill in profile.known
    ]
    missing = [row for row in rows if row.skill not in profile.known]
    return SkillGapReport(
        **_scan_fields(scan, filters, options, pay),
        resume_sha256=profile.sha256,
        resume_skills=list(profile.skills),
        present_total=len(present),
        missing_total=len(missing),
        present=present[: options.limit],
        missing=missing[: options.limit],
    )


def render_skill_csv(report: SkillDemandReport) -> str:
    """Render one fully quoted CSV row per skill, safe to open in a spreadsheet.

    Args:
        report: Demand report.

    Returns:
        CSV document with ``\\r\\n`` line endings and the :data:`SKILL_CSV_COLUMNS` header.
    """

    buffer = io.StringIO()
    writer = csv.writer(buffer, quoting=csv.QUOTE_ALL, lineterminator="\r\n")
    writer.writerow(SKILL_CSV_COLUMNS)
    for row in report.skills:
        median = row.pay_median_annual
        writer.writerow(
            [
                neutralize_csv_cell(row.skill),
                row.jobs,
                report.jobs_analyzed,
                row.share,
                row.ci_low,
                row.ci_high,
                report.pay.currency or "",
                row.pay_jobs,
                "" if median is None else median,
                report.jobs_matching,
                report.jobs_without_description,
                str(report.scan_limit_reached).lower(),
            ]
        )
    return buffer.getvalue()


def _pay_cell(median: int | None, jobs: int) -> str:
    """``180,000 (n=6)``, or only the count when the median is not shown."""

    return f"{'-' if median is None else format(median, ',')} (n={jobs})"


def render_skill_markdown(report: SkillDemandReport) -> str:
    """Render the demand report as a Markdown table plus its notes.

    Args:
        report: Demand report.

    Returns:
        Markdown document.
    """

    pay = report.pay
    scope = ", ".join(f"{name}={value}" for name, value in report.filters.items())
    heading = f"Median pay ({pay.currency}/year)" if pay.currency else "Median pay"
    lines = [
        "# Skill demand",
        "",
        f"{rfc3339(report.generated_at)} · {_jobs(report.jobs_analyzed)} analyzed of "
        f"{report.jobs_matching} matching · {report.jobs_without_description} without a "
        f"description · {len(report.skills)} of {report.total} skills",
        "",
        f"Filters: {markdown_escape(scope)}",
        "",
        f"| Skill | Jobs | Share | 95% interval | {heading} |",
        "|---|---:|---:|---:|---:|",
    ]
    lines += [
        f"| {markdown_escape(row.skill)} | {row.jobs} | {percent(row.share)} | "
        f"{row.ci_low * 100:.1f}-{row.ci_high * 100:.1f}% | "
        f"{_pay_cell(row.pay_median_annual, row.pay_jobs)} |"
        for row in report.skills
    ]
    if pay.currency:
        lines.append(
            f"| *All analyzed jobs* | {report.jobs_analyzed} | | | "
            f"{_pay_cell(pay.pay_median_annual, pay.pay_jobs)} |"
        )
    lines += ["", *(f"- {note}" for note in report.notes)]
    return "\n".join(lines) + "\n"
