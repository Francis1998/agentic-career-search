"""CSV, JSON and iCalendar renderers for interview rounds.

* CSV uses the OWASP CSV-injection hardening of the other exports: every cell is quoted
  and text cells starting with ``=``, ``+``, ``-``, ``@``, tab or carriage return are
  prefixed with ``'``; links are absolute ``http``/``https`` only.
* JSON is an array of ``InterviewRead`` API objects.
* The interview calendar follows the follow-up feed's conventions
  (:mod:`~autoapply_agent.services.application_export`): RFC 5545 TEXT escaping, CRLF
  lines folded at 75 octets, a UID derived from the interview's API URL so calendar apps
  update events in place, and ``SEQUENCE`` from the interview's recorded revisions.
  Times are UTC (``DTSTART``/``DTEND`` with ``Z``); the description states the local
  time in the interview's IANA zone. Cancelled interviews stay in the feed as
  ``STATUS:CANCELLED`` so subscribed calendars drop them. Notes, e-mail addresses and
  phone numbers are never included.
"""

from __future__ import annotations

import csv
import io
import uuid
from collections.abc import Callable, Sequence
from datetime import datetime

from autoapply_agent.db.models import InterviewStatus
from autoapply_agent.schemas.interviews import InterviewRead
from autoapply_agent.services.application_export import (
    ICS_PRODID,
    fold_line,
    ics_datetime,
    ics_escape,
    ics_uri,
)
from autoapply_agent.services.interviews import InterviewRecord, ends_at, local_iso, zone_of
from autoapply_agent.services.job_export import neutralize_csv_cell, rfc3339, safe_http_url
from autoapply_agent.services.job_search import as_utc

INTERVIEW_CSV_COLUMNS: tuple[str, ...] = (
    "interview_id",
    "application_id",
    "job_id",
    "job_title",
    "company",
    "stage",
    "round",
    "kind",
    "title",
    "status",
    "outcome",
    "starts_at",
    "ends_at",
    "timezone",
    "local_start",
    "duration_minutes",
    "location",
    "meeting_url",
    "interviewers",
    "interviewer_contact_ids",
    "sequence",
    "created_at",
    "updated_at",
    "notes",
)
KIND_LABELS: dict[str, str] = {
    "recruiter_screen": "Recruiter screen",
    "phone": "Phone interview",
    "technical": "Technical interview",
    "take_home": "Take-home",
    "onsite": "Onsite interview",
    "panel": "Panel interview",
    "final": "Final interview",
    "other": "Interview",
}


def _interviewer_names(record: InterviewRecord) -> list[str]:
    """``Name (Title)`` of each interviewer, in order."""

    return [
        f"{contact.name} ({contact.title})" if contact.title else contact.name
        for contact in record.interviewers
    ]


def interview_csv_row(record: InterviewRecord) -> list[str]:
    """Flatten one interview into a row matching :data:`INTERVIEW_CSV_COLUMNS`."""

    interview, application, job = record.interview, record.application, record.job
    return [
        str(interview.id),
        str(application.id),
        str(job.id),
        neutralize_csv_cell(job.title),
        neutralize_csv_cell(job.company or ""),
        application.stage,
        str(interview.round),
        interview.kind,
        neutralize_csv_cell(interview.title or ""),
        interview.status,
        interview.outcome,
        rfc3339(interview.starts_at),
        rfc3339(ends_at(interview)),
        interview.timezone,
        local_iso(interview.starts_at, zone_of(interview)),
        str(interview.duration_minutes),
        neutralize_csv_cell(interview.location or ""),
        safe_http_url(interview.meeting_url) or "",
        neutralize_csv_cell("; ".join(_interviewer_names(record))),
        ";".join(str(contact.id) for contact in record.interviewers),
        str(interview.sequence),
        rfc3339(interview.created_at),
        rfc3339(interview.updated_at),
        neutralize_csv_cell(interview.notes or ""),
    ]


def render_interviews_csv(records: Sequence[InterviewRecord]) -> str:
    """Render a header row plus one fully quoted CSV row per interview."""

    buffer = io.StringIO()
    writer = csv.writer(buffer, quoting=csv.QUOTE_ALL, lineterminator="\r\n")
    writer.writerow(INTERVIEW_CSV_COLUMNS)
    for record in records:
        writer.writerow(interview_csv_row(record))
    return buffer.getvalue()


def render_interviews_json(records: Sequence[InterviewRecord]) -> str:
    """Render a JSON array of ``InterviewRead`` objects."""

    return "[" + ",".join(InterviewRead.from_record(r).model_dump_json() for r in records) + "]"


def interview_summary(record: InterviewRecord) -> str:
    """Event title, e.g. ``Technical interview (round 2): System design - Engineer at Acme``."""

    interview, job = record.interview, record.job
    label = f"{KIND_LABELS.get(interview.kind, 'Interview')} (round {interview.round})"
    if interview.title:
        label = f"{label}: {interview.title}"
    role = f"{job.title} at {job.company}" if job.company else job.title
    return f"{label} - {role}"


def _description(record: InterviewRecord, application_link: str, interview_link: str) -> str:
    """Event description: local time, state, interviewers and links (never notes)."""

    interview, application = record.interview, record.application
    zone = zone_of(interview)
    lines = [
        f"Local time: {local_iso(interview.starts_at, zone)} to "
        f"{local_iso(ends_at(interview), zone)} ({interview.timezone})",
        f"Status: {interview.status}; outcome: {interview.outcome}",
        f"Application stage: {application.stage}",
    ]
    names = _interviewer_names(record)
    if names:
        lines.append(f"Interviewers: {', '.join(names)}")
    if interview.location:
        lines.append(f"Location: {interview.location}")
    meeting = ics_uri(interview.meeting_url)
    if meeting is not None:
        lines.append(f"Meeting: {meeting}")
    posting = ics_uri(record.job.url)
    if posting is not None:
        lines.append(f"Posting: {posting}")
    lines.append(f"Application: {application_link}")
    lines.append(f"Interview: {interview_link}")
    return "\n".join(lines)


def _last_modified(record: InterviewRecord) -> datetime:
    """When anything the event shows last changed: the interview, its application (the
    stage in the description) or an interviewer (name and title)."""

    moments = [record.interview.updated_at, record.application.updated_at]
    moments.extend(contact.updated_at for contact in record.interviewers)
    return max(as_utc(moment) for moment in moments if moment is not None)


def render_interview_calendar(
    records: Sequence[InterviewRecord],
    *,
    calendar_name: str,
    generated_at: datetime,
    interview_url: Callable[[int], str],
    application_url: Callable[[int], str],
) -> bytes:
    """Render interviews as an iCalendar (RFC 5545) document, one ``VEVENT`` each.

    Args:
        records: Interviews to publish.
        calendar_name: ``X-WR-CALNAME`` shown by calendar apps.
        generated_at: ``DTSTAMP`` of every event.
        interview_url: Absolute API URL of an interview (its UID derives from it).
        application_url: Absolute API URL of an application.

    Returns:
        UTF-8 encoded calendar with CRLF line endings.
    """

    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:{ICS_PRODID}",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{ics_escape(calendar_name)}",
        "REFRESH-INTERVAL;VALUE=DURATION:PT1H",
        "X-PUBLISHED-TTL:PT1H",
    ]
    stamp = ics_datetime(generated_at)
    for record in records:
        interview = record.interview
        link = interview_url(interview.id)
        cancelled = interview.status == InterviewStatus.CANCELLED.value
        meeting = ics_uri(interview.meeting_url)
        location = interview.location or meeting
        description = _description(record, application_url(record.application.id), link)
        lines.extend(
            [
                "BEGIN:VEVENT",
                f"UID:{uuid.uuid5(uuid.NAMESPACE_URL, link)}@agentic-career-search",
                f"DTSTAMP:{stamp}",
                f"DTSTART:{ics_datetime(interview.starts_at)}",
                f"DTEND:{ics_datetime(ends_at(interview))}",
                f"SUMMARY:{ics_escape(interview_summary(record))}",
                f"DESCRIPTION:{ics_escape(description)}",
            ]
        )
        if location:
            lines.append(f"LOCATION:{ics_escape(location)}")
        lines.extend(
            [
                f"STATUS:{'CANCELLED' if cancelled else 'CONFIRMED'}",
                f"SEQUENCE:{interview.sequence}",
                f"CATEGORIES:Interview,{ics_escape(interview.kind)}",
                f"CREATED:{ics_datetime(interview.created_at)}",
                f"LAST-MODIFIED:{ics_datetime(_last_modified(record))}",
                f"TRANSP:{'TRANSPARENT' if cancelled else 'OPAQUE'}",
            ]
        )
        if meeting is not None:
            lines.append(f"URL:{meeting}")
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "".join(fold_line(line) + "\r\n" for line in lines).encode("utf-8")
