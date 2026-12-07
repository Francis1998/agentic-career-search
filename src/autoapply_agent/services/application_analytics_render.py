"""CSV, Markdown and plain-text renderings of the job-search analytics report.

* CSV is "tidy" (one value per row: ``section, dimension, group, metric, value`` plus the
  ``numerator, denominator, ci_low, ci_high, small_sample`` of rates) so a spreadsheet
  pivot table can slice it. It reuses the OWASP CSV-injection hardening of
  :mod:`~autoapply_agent.services.job_export`: every cell is quoted and text cells that
  start with ``=``, ``+``, ``-``, ``@``, tab or carriage return are prefixed with ``'``.
* Markdown is a compact report; captured text (titles, companies) is escaped so it
  cannot add links, images or table cells.
* Plain text is the short summary the MCP tool returns next to ``structuredContent``.
"""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Iterator
from datetime import UTC, datetime

from autoapply_agent.schemas.application_analytics import (
    ApplicationAnalyticsRead,
    BreakdownGroupRead,
    RateRead,
)
from autoapply_agent.services.application_analytics import SMALL_SAMPLE_MIN_N
from autoapply_agent.services.job_export import neutralize_csv_cell, rfc3339

ANALYTICS_CSV_COLUMNS: tuple[str, ...] = (
    "section",
    "dimension",
    "group",
    "metric",
    "value",
    "numerator",
    "denominator",
    "ci_low",
    "ci_high",
    "small_sample",
)
_MARKDOWN_SPECIAL = re.compile(r"([\\`*_{}\[\]()<>#+!|~])")
_WHITESPACE = re.compile(r"\s+")

_Row = list[str]


def exact_instant(value: datetime) -> str:
    """RFC 3339 UTC text that keeps fractional seconds, so an echoed ``as_of`` replays."""

    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _number(value: str | float | None) -> str:
    """CSV text of an optional value (empty when missing)."""

    return "" if value is None else str(value)


def _row(section: str, dimension: str, group: str, metric: str, value: str | float | None) -> _Row:
    """A non-rate row; text cells are neutralized against spreadsheet formulas."""

    return [
        section,
        dimension,
        neutralize_csv_cell(group),
        metric,
        neutralize_csv_cell(_number(value)),
        "",
        "",
        "",
        "",
        "",
    ]


def _rate_row(section: str, dimension: str, group: str, metric: str, item: RateRead) -> _Row:
    """A rate row with its numerator, n, Wilson interval and small-sample flag."""

    return [
        section,
        dimension,
        neutralize_csv_cell(group),
        metric,
        _number(item.rate),
        str(item.numerator),
        str(item.denominator),
        _number(item.ci_low),
        _number(item.ci_high),
        "true" if item.small_sample else "false",
    ]


def _group_rows(dimension: str, group: BreakdownGroupRead) -> Iterator[_Row]:
    """Rows of one breakdown group."""

    for metric in ("applications", "applied", "accepted", "rejected"):
        yield _row("breakdown", dimension, group.label, metric, getattr(group, metric))
    yield _rate_row("breakdown", dimension, group.label, "response_rate", group.response_rate)
    yield _rate_row("breakdown", dimension, group.label, "interview_rate", group.interview_rate)
    yield _rate_row("breakdown", dimension, group.label, "offer_rate", group.offer_rate)


def analytics_csv_rows(report: ApplicationAnalyticsRead) -> Iterator[_Row]:
    """Flatten a report into rows matching :data:`ANALYTICS_CSV_COLUMNS`."""

    yield _row("report", "", "", "as_of", exact_instant(report.as_of))
    yield _row("report", "", "", "timezone", report.timezone)
    for name, value in report.filters.model_dump(mode="json").items():
        if isinstance(value, bool):
            yield _row("filter", "", "", name, "true" if value else "false")
        elif value is not None:
            yield _row("filter", "", "", name, value)
    summary = report.summary
    for metric in ("applications", "applied", "open"):
        yield _row("summary", "", "", metric, getattr(summary, metric))
    yield _rate_row("summary", "", "", "response_rate", summary.response_rate)
    yield _rate_row("summary", "", "", "interview_rate", summary.interview_rate)
    yield _rate_row("summary", "", "", "offer_rate", summary.offer_rate)
    for step in report.funnel:
        yield _row("funnel", "stage", step.stage.value, "reached", step.reached)
        yield _row("funnel", "stage", step.stage.value, "share_of_tracked", step.share_of_tracked)
    for conversion in report.conversions:
        pair = f"{conversion.from_stage.value}->{conversion.to_stage.value}"
        for metric in ("entered", "advanced", "still_open", "closed"):
            yield _row("conversion", "stage", pair, metric, getattr(conversion, metric))
        yield _rate_row("conversion", "stage", pair, "conversion_rate", conversion.conversion)
    response = report.response
    for metric in ("applied", "responded", "positive", "negative", "awaiting"):
        yield _row("response", "", "", metric, getattr(response, metric))
    timing = response.days_to_first_response
    yield _row("response", "", "", "first_response_n", timing.n)
    yield _row("response", "", "", "first_response_median_days", timing.median_days)
    yield _row("response", "", "", "first_response_p75_days", timing.p75_days)
    waiting = response.awaiting_days
    yield _row("response", "", "", "awaiting_median_days", waiting.median_days)
    yield _row("response", "", "", "awaiting_max_days", waiting.max_days)
    for stage_time in report.time_in_stage:
        stage = stage_time.stage.value
        yield _row("time_in_stage", "stage", stage, "closed_n", stage_time.closed.n)
        yield _row(
            "time_in_stage", "stage", stage, "closed_median_days", stage_time.closed.median_days
        )
        yield _row("time_in_stage", "stage", stage, "closed_p75_days", stage_time.closed.p75_days)
        yield _row("time_in_stage", "stage", stage, "open_n", stage_time.open.n)
        yield _row("time_in_stage", "stage", stage, "open_median_days", stage_time.open.median_days)
        yield _row("time_in_stage", "stage", stage, "open_max_days", stage_time.open.max_days)
    outcomes = report.outcomes
    for stage, count in outcomes.in_progress.items():
        yield _row("outcome", "stage", stage, "in_progress", count)
    yield _row("outcome", "stage", "offer", "offer_pending", outcomes.offer_pending)
    yield _row("outcome", "stage", "accepted", "accepted", outcomes.accepted)
    yield _row("outcome", "stage", "rejected", "rejected", outcomes.rejected)
    for stage, count in outcomes.rejected_at.items():
        yield _row("outcome", "rejected_at", stage, "rejected", count)
    for breakdown in report.breakdowns:
        dimension = breakdown.dimension.value
        for group in breakdown.groups:
            yield from _group_rows(dimension, group)
        if breakdown.omitted_groups:
            yield _row("breakdown", dimension, "(omitted)", "groups", breakdown.omitted_groups)
            yield _row(
                "breakdown", dimension, "(omitted)", "applications", breakdown.omitted_applications
            )
    for week in report.cohorts.weeks:
        yield _row("cohort", "week", week.week, "week_start", week.week_start.isoformat())
        for metric in ("tracked", "applied", "responded", "rejected"):
            yield _row("cohort", "week", week.week, metric, getattr(week, metric))
        for stage, count in week.furthest_stage.items():
            yield _row("cohort", "week", week.week, f"furthest_{stage}", count)
        yield _rate_row("cohort", "week", week.week, "response_rate", week.response_rate)
    yield _row("cohort", "", "", "applied_before_window", report.cohorts.applied_before_window)
    yield _row("stale", "", "", "after_days", report.stale.after_days)
    yield _row("stale", "", "", "count", report.stale.count)
    for item in report.stale.applications:
        role = f"#{item.id} {item.title}" + (f" at {item.company}" if item.company else "")
        yield _row("stale", item.stage.value, role, "days_in_stage", item.days_in_stage)
    for caveat in report.caveats:
        yield _row("caveat", "", "", "note", caveat)


def render_analytics_csv(report: ApplicationAnalyticsRead) -> str:
    """Render a header row plus one fully quoted CSV row per value."""

    buffer = io.StringIO()
    writer = csv.writer(buffer, quoting=csv.QUOTE_ALL, lineterminator="\r\n")
    writer.writerow(ANALYTICS_CSV_COLUMNS)
    writer.writerows(analytics_csv_rows(report))
    return buffer.getvalue()


# ---------------------------------------------------------------------------
# Markdown and plain text
# ---------------------------------------------------------------------------


def markdown_escape(value: str) -> str:
    """Escape captured text for a Markdown table cell (one line, no markup)."""

    return _MARKDOWN_SPECIAL.sub(r"\\\1", _WHITESPACE.sub(" ", value).strip())


def percent(value: float | None) -> str:
    """``42.9%`` (one decimal) or ``-`` when there is no value."""

    return "-" if value is None else f"{value * 100:.1f}%"


def rate_text(item: RateRead) -> str:
    """``42.9% (95% CI 15.8-75.0%, n=7)``, with ``small sample`` when n < 5."""

    if item.rate is None or item.ci_low is None or item.ci_high is None:
        return "- (n=0)"
    flag = ", small sample" if item.small_sample else ""
    return (
        f"{percent(item.rate)} (95% CI {item.ci_low * 100:.1f}-{item.ci_high * 100:.1f}%, "
        f"n={item.denominator}{flag})"
    )


def _days_text(value: float | None) -> str:
    """``6.5`` days or ``-``."""

    return "-" if value is None else f"{value:g}"


def _group_cell(item: RateRead) -> str:
    """A compact rate cell for the breakdown tables: ``50.0% (9.4-90.5%) of 2*``."""

    if item.rate is None or item.ci_low is None or item.ci_high is None:
        return "-"
    marker = "*" if item.small_sample else ""
    return (
        f"{percent(item.rate)} ({item.ci_low * 100:.1f}-{item.ci_high * 100:.1f}%) of "
        f"{item.denominator}{marker}"
    )


def render_analytics_markdown(report: ApplicationAnalyticsRead) -> str:
    """Render the report as a Markdown document (tables plus the caveats)."""

    summary = report.summary
    scope = "archived included" if report.filters.include_archived else "archived hidden"
    lines = [
        "# Job-search analytics",
        "",
        f"As of {rfc3339(report.as_of)} · {summary.applications} tracked applications "
        f"({scope}) · {summary.applied} applied · {summary.open} open · weeks in "
        f"{report.timezone}",
        "",
        "## Funnel",
        "",
        "| Stage | Reached | Share of tracked | Conversion from previous stage |",
        "|---|---:|---:|---|",
    ]
    conversions = {item.to_stage: item for item in report.conversions}
    for step in report.funnel:
        conversion = conversions.get(step.stage)
        cell = rate_text(conversion.conversion) if conversion else ""
        lines.append(
            f"| {step.stage.value} | {step.reached} | {percent(step.share_of_tracked)} | {cell} |"
        )
    response = report.response
    timing = response.days_to_first_response
    waiting = response.awaiting_days
    lines += [
        "",
        "## Rates over applied applications",
        "",
        f"- Response rate: {rate_text(summary.response_rate)}",
        f"- Interview rate: {rate_text(summary.interview_rate)}",
        f"- Offer rate: {rate_text(summary.offer_rate)}",
        f"- Days to first response: median {_days_text(timing.median_days)}, p75 "
        f"{_days_text(timing.p75_days)} (n={timing.n})",
        f"- Awaiting a response: {response.awaiting} (median {_days_text(waiting.median_days)} "
        f"days so far, longest {_days_text(waiting.max_days)})",
        "",
        "## Time in stage (days)",
        "",
        "| Stage | Left: n | Median | p75 | Still in it: n | Median so far | Longest |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for stage_time in report.time_in_stage:
        closed, still = stage_time.closed, stage_time.open
        lines.append(
            f"| {stage_time.stage.value} | {closed.n} | {_days_text(closed.median_days)} | "
            f"{_days_text(closed.p75_days)} | {still.n} | {_days_text(still.median_days)} | "
            f"{_days_text(still.max_days)} |"
        )
    outcomes = report.outcomes
    in_progress = ", ".join(f"{stage} {count}" for stage, count in outcomes.in_progress.items())
    rejected_at = ", ".join(
        f"{stage} {count}" for stage, count in outcomes.rejected_at.items() if count
    )
    lines += [
        "",
        "## Outcomes",
        "",
        f"In progress: {in_progress} · offers pending {outcomes.offer_pending} · accepted "
        f"{outcomes.accepted} · rejected {outcomes.rejected}"
        + (f" (left {rejected_at})" if rejected_at else ""),
    ]
    for breakdown in report.breakdowns:
        title = breakdown.dimension.value.replace("_", " ")
        lines += [
            "",
            f"## By {title}",
            "",
            "| Group | Tracked | Applied | Response | Interview | Offer |",
            "|---|---:|---:|---:|---:|---:|",
        ]
        for group in breakdown.groups:
            lines.append(
                f"| {markdown_escape(group.label)} | {group.applications} | {group.applied} | "
                f"{_group_cell(group.response_rate)} | {_group_cell(group.interview_rate)} | "
                f"{_group_cell(group.offer_rate)} |"
            )
        if breakdown.omitted_groups:
            lines.append(
                f"| {breakdown.omitted_groups} more groups | {breakdown.omitted_applications} "
                "| | | | |"
            )
    lines += [
        "",
        f"Rates are over the group's applied applications, with the Wilson 95% interval; "
        f"\\* marks fewer than {SMALL_SAMPLE_MIN_N}.",
        "",
        f"## Weekly cohorts (ISO weeks, {report.timezone})",
        "",
        "| Week | Tracked | Applied | Responded | Interview+ | Offer+ | Rejected |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for week in report.cohorts.weeks:
        furthest = week.furthest_stage
        interviews = furthest["interview"] + furthest["offer"] + furthest["accepted"]
        offers = furthest["offer"] + furthest["accepted"]
        lines.append(
            f"| {week.week} | {week.tracked} | {week.applied} | {week.responded} | "
            f"{interviews} | {offers} | {week.rejected} |"
        )
    stale = report.stale
    lines += [
        "",
        f"## Stale: no stage change for {stale.after_days}+ days ({stale.count})",
        "",
    ]
    if stale.applications:
        lines += ["| Application | Role | Stage | Days in stage |", "|---|---|---|---:|"]
        for item in stale.applications:
            role = item.title + (f" at {item.company}" if item.company else "")
            lines.append(
                f"| #{item.id} | {markdown_escape(role)} | {item.stage.value} | "
                f"{item.days_in_stage} |"
            )
        if stale.truncated:
            lines.append(f"| … | {stale.count - len(stale.applications)} more | | |")
    elif stale.count:
        lines.append(f"{stale.count} stale; listing omitted (stale_limit=0).")
    else:
        lines.append("None.")
    lines += ["", "## Reading these numbers", ""]
    lines += [f"- {caveat}" for caveat in report.caveats]
    return "\n".join(lines) + "\n"


def render_analytics_text(report: ApplicationAnalyticsRead) -> str:
    """A short plain-text summary (the MCP tool's text content)."""

    summary = report.summary
    funnel = " → ".join(f"{step.stage.value} {step.reached}" for step in report.funnel)
    timing = report.response.days_to_first_response
    lines = [
        f"As of {rfc3339(report.as_of)}: {summary.applications} tracked, {summary.applied} "
        f"applied, {summary.open} open.",
        f"Funnel: {funnel}",
        f"Response {rate_text(summary.response_rate)}; interview "
        f"{rate_text(summary.interview_rate)}; offer {rate_text(summary.offer_rate)}.",
        f"Days to first response: median {_days_text(timing.median_days)}, p75 "
        f"{_days_text(timing.p75_days)} (n={timing.n}); {report.response.awaiting} awaiting.",
    ]
    for breakdown in report.breakdowns:
        if breakdown.dimension.value not in ("source", "score_band"):
            continue
        groups = "; ".join(
            f"{group.label}: interview {rate_text(group.interview_rate)}"
            for group in breakdown.groups
            if group.applied
        )
        lines.append(f"By {breakdown.dimension.value.replace('_', ' ')}: {groups or 'none'}")
    stale = report.stale
    oldest = ", ".join(
        f"#{item.id} {item.stage.value} {item.days_in_stage}d" for item in stale.applications[:5]
    )
    lines.append(
        f"Stale (no stage change for {stale.after_days}+ days): {stale.count}"
        + (f" — {oldest}" if oldest else "")
    )
    lines += [f"Note: {caveat}" for caveat in report.caveats]
    return "\n".join(lines)
