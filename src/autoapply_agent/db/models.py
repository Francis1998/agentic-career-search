"""Database models: runs, sources, jobs, applications, interviews, schedules, saved searches."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from autoapply_agent.core.time import utc_now
from autoapply_agent.db.base import Base

SQLITE_MAX_INTEGER = 2**63 - 1
"""Largest SQLite INTEGER (and rowid): binding a bigger int raises ``OverflowError``."""


class SourceType(StrEnum):
    """Supported career page source adapter types."""

    GREENHOUSE = "greenhouse"
    LEVER = "lever"
    JSONLD = "jsonld"
    ASHBY = "ashby"
    WORKABLE = "workable"
    RECRUITEE = "recruitee"
    SMARTRECRUITERS = "smartrecruiters"
    TEAMTAILOR = "teamtailor"
    PERSONIO = "personio"
    BAMBOOHR = "bamboohr"
    JOBVITE = "jobvite"
    ICIMS = "icims"
    WORKDAY = "workday"
    ORACLE_TALEO = "oracle_taleo"
    SUCCESSFACTORS = "successfactors"
    ZOHO_RECRUIT = "zoho_recruit"
    JAZZHR = "jazzhr"
    BREEZYHR = "breezyhr"
    FRESHTEAM = "freshteam"
    PHENOM = "phenom"
    RIPPLING = "rippling"
    PINPOINT = "pinpoint"
    COMEET = "comeet"
    FOUNTAIN = "fountain"
    GEM = "gem"
    AVATURE = "avature"
    EIGHTFOLD = "eightfold"
    JOBSCORE = "jobscore"
    HIREOLOGY = "hireology"
    DAYFORCE = "dayforce"
    HOMERUN = "homerun"
    CLEARCOMPANY = "clearcompany"
    APPLIED = "applied"
    RECRUITERFLOW = "recruiterflow"
    MANATAL = "manatal"
    JOIN = "join"
    SOFTGARDEN = "softgarden"
    FACTORIAL = "factorial"
    UKG = "ukg"
    BULLHORN = "bullhorn"
    PAYLOCITY = "paylocity"
    HIBOB = "hibob"
    LOXO = "loxo"
    POLYMER = "polymer"
    DOVER = "dover"
    JOBADDER = "jobadder"
    JOBYLON = "jobylon"
    CEIPAL = "ceipal"
    PAGEUP = "pageup"
    TALENTLYFT = "talentlyft"
    APPLICANTSTACK = "applicantstack"
    TRACKERRMS = "trackerrms"
    CAREERPLUG = "careerplug"
    RECRUITCRM = "recruitcrm"
    VINCERE = "vincere"
    TRIBEPAD = "tribepad"
    CRELATE = "crelate"
    JOBDIVA = "jobdiva"
    PCRECRUITER = "pcrecruiter"
    CORNERSTONE = "cornerstone"
    BEAMERY = "beamery"
    EPLOY = "eploy"
    HIREEZ = "hireez"
    BRASSRING = "brassring"
    APPLICANTPRO = "applicantpro"
    CATSONE = "catsone"
    ADP = "adp"
    PARADOX = "paradox"
    JIBE = "jibe"
    RADANCY = "radancy"
    SILKROAD = "silkroad"
    HIREVUE = "hirevue"
    PAYCOM = "paycom"
    YELLO = "yello"
    WELLFOUND = "wellfound"
    OTTA = "otta"
    BUILTIN = "builtin"
    REMOTEOK = "remoteok"
    WEWORKREMOTELY = "weworkremotely"
    WELCOMETOTHEJUNGLE = "welcometothejungle"
    REMOTIVE = "remotive"
    HIMALAYAS = "himalayas"
    WORKINGNOMADS = "workingnomads"
    JUSTREMOTE = "justremote"
    NODESK = "nodesk"
    JOBSPRESSO = "jobspresso"
    DYNAMITEJOBS = "dynamitejobs"
    REMOTECO = "remoteco"
    ARCDEV = "arcdev"
    AUTHENTICJOBS = "authenticjobs"
    FLEXJOBS = "flexjobs"
    EUROTECHJOBS = "eurotechjobs"
    JOBGETHER = "jobgether"
    PANGIAN = "pangian"
    REMOTELEAF = "remoteleaf"
    FOURDAYWEEK = "fourdayweek"
    AIJOBS = "aijobs"
    POWERTOFLY = "powertofly"
    NOFLUFFJOBS = "nofluffjobs"
    CRYPTOJOBS = "cryptojobs"
    WORKATASTARTUP = "workatastartup"
    LEVELSFYI = "levelsfyi"
    WORKINTHEOPEN = "workintheopen"
    DICE = "dice"
    PYTHONJOBS = "pythonjobs"
    SIMPLYHIRED = "simplyhired"
    JOOBLE = "jooble"
    ZIPRECRUITER = "ziprecruiter"
    REED = "reed"
    THEMUSE = "themuse"
    GLASSDOOR = "glassdoor"
    ANGELLIST = "angellist"
    INDEED = "indeed"
    MONSTER = "monster"
    CAREERBUILDER = "careerbuilder"
    HANDSHAKE = "handshake"
    SEEK = "seek"
    NAUKRI = "naukri"
    TOTALJOBS = "totaljobs"


class RunStatus(StrEnum):
    """Run lifecycle states."""

    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCEL_REQUESTED = "cancel_requested"
    CANCELLED = "cancelled"


class SourceConfig(Base):
    """Configured source endpoints for job scraping."""

    __tablename__ = "source_configs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False, unique=True)
    source_type: Mapped[str] = mapped_column(String(24), nullable=False)
    base_url: Mapped[str] = mapped_column(String(512), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    timeout_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        onupdate=utc_now,
    )


class Run(Base):
    """Queued or executing run request."""

    __tablename__ = "runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default=RunStatus.QUEUED.value)
    query: Mapped[str | None] = mapped_column(String(256), nullable=True)
    source_config_ids: Mapped[list[int] | None] = mapped_column(JSON, nullable=True)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        onupdate=utc_now,
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SourceRead(Base):
    """One complete list of a board, as the vendor stated it to a run.

    Written with the ``source.completed`` event, and only for a complete list. Anything else,
    every run from before this table included, says nothing about closed postings.
    """

    __tablename__ = "source_reads"
    __table_args__ = (
        UniqueConstraint("run_id", "source_config_id", name="uq_source_reads_run_source"),
        Index("ix_source_reads_board_id", "board", "id"),
        Index("ix_source_reads_source_config_id_board", "source_config_id", "board"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(36), ForeignKey("runs.id"), nullable=False)
    source_config_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("source_configs.id"), nullable=False
    )
    # The address of the source at that moment: once it changes, the board is not read any more.
    base_url: Mapped[str] = mapped_column(String(512), nullable=False)
    board: Mapped[str] = mapped_column(String(512), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ListedPosting(Base):
    """A posting that was on a board's list, under the vendor's id, as last described there."""

    __tablename__ = "listed_postings"
    __table_args__ = (
        UniqueConstraint("board", "external_id", name="uq_listed_postings_board_external_id"),
        Index("ix_listed_postings_board_title", "board", "title"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    board: Mapped[str] = mapped_column(String(512), nullable=False)
    external_id: Mapped[str] = mapped_column(String(128), nullable=False)
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    company: Mapped[str | None] = mapped_column(String(256), nullable=True)
    location: Mapped[str | None] = mapped_column(String(256), nullable=True)
    url: Mapped[str] = mapped_column(String(1024), nullable=False)


class PostingSighting(Base):
    """A board's list contained a posting."""

    __tablename__ = "posting_sightings"
    __table_args__ = ({"sqlite_with_rowid": False},)

    posting_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("listed_postings.id"), primary_key=True, autoincrement=False
    )
    source_read_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("source_reads.id"), primary_key=True, autoincrement=False
    )


class RunEvent(Base):
    """Persisted ordered event stream for run observability."""

    __tablename__ = "run_events"
    __table_args__ = (UniqueConstraint("run_id", "sequence", name="uq_run_events_run_sequence"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("runs.id"), nullable=False, index=True
    )
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    message: Mapped[str] = mapped_column(String(512), nullable=False)
    payload: Mapped[dict[str, object] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class Job(Base):
    """Normalized job listing captured for a run."""

    __tablename__ = "jobs"
    __table_args__ = (
        UniqueConstraint("run_id", "url", name="uq_jobs_run_url"),
        # Back the job search orderings (newest / score) and their keyset batches.
        Index("ix_jobs_created_at_id", "created_at", "id"),
        Index("ix_jobs_score_created_at_id", "score", "created_at", "id"),
        # Backs the salary filters (always per currency) and the salary sort.
        Index(
            "ix_jobs_salary_currency_max_annual_created_at_id",
            "salary_currency",
            "salary_max_annual",
            "created_at",
            "id",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("runs.id"), nullable=False, index=True
    )
    source_config_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("source_configs.id"),
        nullable=True,
    )
    external_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    location: Mapped[str | None] = mapped_column(String(256), nullable=True)
    company: Mapped[str | None] = mapped_column(String(256), nullable=True)
    url: Mapped[str] = mapped_column(String(1024), nullable=False)
    score: Mapped[float] = mapped_column(Float, nullable=False)
    plan_steps: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    raw: Mapped[dict[str, object] | None] = mapped_column(JSON, nullable=True)
    # Pay transparency: the annualized range of ``raw["compensation"]`` (see
    # :mod:`autoapply_agent.services.compensation`); all NULL when no pay was captured.
    salary_min_annual: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    salary_max_annual: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    salary_currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    salary_interval: Mapped[str | None] = mapped_column(String(8), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class Application(Base):
    """A captured job the user tracks through the application pipeline.

    ``stage`` holds an :class:`~autoapply_agent.services.application_stages.ApplicationStage`
    value; transitions are validated by that module's state machine and recorded in
    :class:`ApplicationEvent`. This is local bookkeeping only: nothing here submits an
    application or contacts an employer.
    """

    __tablename__ = "applications"
    __table_args__ = (
        UniqueConstraint("job_id", name="uq_applications_job_id"),
        # Backs the follow-up filters and the calendar feed.
        Index("ix_applications_next_action_at", "next_action_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[int] = mapped_column(Integer, ForeignKey("jobs.id"), nullable=False)
    stage: Mapped[str] = mapped_column(String(16), nullable=False, default="saved")
    archived: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    next_action_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    next_action: Mapped[str | None] = mapped_column(String(200), nullable=True)
    stage_changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        onupdate=utc_now,
    )


class ApplicationEvent(Base):
    """Append-only history of one application: stage changes, follow-ups, notes, archiving."""

    __tablename__ = "application_events"
    __table_args__ = (
        UniqueConstraint(
            "application_id", "sequence", name="uq_application_events_application_sequence"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    application_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("applications.id"), nullable=False
    )
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    from_stage: Mapped[str | None] = mapped_column(String(16), nullable=True)
    to_stage: Mapped[str | None] = mapped_column(String(16), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    changes: Mapped[dict[str, object] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class ScheduleKind(StrEnum):
    """How a run schedule computes its fire times."""

    INTERVAL = "interval"
    CRON = "cron"


class OverlapPolicy(StrEnum):
    """What a schedule does when it fires while its previous run is still active."""

    SKIP = "skip"
    BUFFER_ONE = "buffer_one"


class ScheduleEventKind(StrEnum):
    """Kinds of entries in a schedule's append-only history."""

    FIRED = "fired"
    COALESCED_MISFIRE = "coalesced_misfire"
    TRIGGERED = "triggered"
    BUFFERED = "buffered"
    SKIPPED_OVERLAP = "skipped_overlap"
    PAUSED = "paused"
    RESUMED = "resumed"


class RunSchedule(Base):
    """A recurring discovery run: the parameters of ``POST /runs`` plus when to queue them.

    ``next_run_at`` is the planned fire instant (jitter included; ``NULL`` while paused).
    The scheduler claims a due schedule with a conditional ``UPDATE`` on it, so a fire is
    never taken twice. ``last_run_id`` is the run the overlap policy checks, and
    ``buffered_at`` holds the one fire that ``buffer_one`` keeps waiting behind it.
    Schedules only queue discovery runs: nothing here applies to jobs.
    """

    __tablename__ = "run_schedules"
    __table_args__ = (
        UniqueConstraint("name", name="uq_run_schedules_name"),
        Index("ix_run_schedules_next_run_at", "next_run_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    query: Mapped[str | None] = mapped_column(String(256), nullable=True)
    source_config_ids: Mapped[list[int] | None] = mapped_column(JSON, nullable=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    interval_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cron: Mapped[str | None] = mapped_column(String(120), nullable=True)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, default="UTC")
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    overlap_policy: Mapped[str] = mapped_column(
        String(16), nullable=False, default=OverlapPolicy.SKIP.value
    )
    jitter_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    paused: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    pause_note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    buffered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_fired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_run_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("runs.id"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        onupdate=utc_now,
    )


class RunScheduleEvent(Base):
    """Append-only history of one schedule: fires, coalesced misfires, skips and pauses."""

    __tablename__ = "run_schedule_events"
    __table_args__ = (Index("ix_run_schedule_events_schedule_id_id", "schedule_id", "id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    schedule_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("run_schedules.id"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(24), nullable=False)
    run_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("runs.id"), nullable=True)
    scheduled_for: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reason: Mapped[str | None] = mapped_column(String(512), nullable=True)
    details: Mapped[dict[str, object] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class ContactRelationship(StrEnum):
    """How a contact relates to one tracked application."""

    RECRUITER = "recruiter"
    HIRING_MANAGER = "hiring_manager"
    INTERVIEWER = "interviewer"
    REFERRER = "referrer"
    OTHER = "other"


class InterviewKind(StrEnum):
    """What kind of interview round an interview is."""

    RECRUITER_SCREEN = "recruiter_screen"
    PHONE = "phone"
    TECHNICAL = "technical"
    TAKE_HOME = "take_home"
    ONSITE = "onsite"
    PANEL = "panel"
    FINAL = "final"
    OTHER = "other"


class InterviewStatus(StrEnum):
    """Where an interview stands; ``scheduled`` and ``rescheduled`` are still on the calendar."""

    SCHEDULED = "scheduled"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    NO_SHOW = "no_show"
    RESCHEDULED = "rescheduled"


class InterviewOutcome(StrEnum):
    """What an interview led to, as the user recorded it."""

    PENDING = "pending"
    ADVANCED = "advanced"
    REJECTED = "rejected"
    OFFER = "offer"


class Contact(Base):
    """A person in the user's contacts book (recruiter, hiring manager, interviewer ...).

    Contacts are linked to tracked applications through :class:`ApplicationContact` and
    to interviews through :class:`InterviewInterviewer`. Local bookkeeping only: nothing
    here sends a message to a contact.
    """

    __tablename__ = "contacts"
    # AUTOINCREMENT: SQLite would otherwise reuse a deleted contact's id, and timeline
    # events keep referring to contacts by id.
    __table_args__ = (Index("ix_contacts_name", "name"), {"sqlite_autoincrement": True})

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    title: Mapped[str | None] = mapped_column(String(200), nullable=True)
    company: Mapped[str | None] = mapped_column(String(256), nullable=True)
    email: Mapped[str | None] = mapped_column(String(254), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(40), nullable=True)
    profile_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    tags: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        onupdate=utc_now,
    )


class ApplicationContact(Base):
    """A contact linked to a tracked application, with their relationship to it."""

    __tablename__ = "application_contacts"
    __table_args__ = (
        UniqueConstraint(
            "application_id", "contact_id", name="uq_application_contacts_application_contact"
        ),
        Index("ix_application_contacts_contact_id", "contact_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    application_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("applications.id"), nullable=False
    )
    contact_id: Mapped[int] = mapped_column(Integer, ForeignKey("contacts.id"), nullable=False)
    relationship: Mapped[str] = mapped_column(String(24), nullable=False)
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        onupdate=utc_now,
    )


class Interview(Base):
    """One interview round of a tracked application.

    ``starts_at`` is the UTC instant; ``timezone`` is the IANA zone the user scheduled it
    in (its local wall-clock time is derived from both). ``sequence`` counts recorded
    revisions and becomes the iCalendar ``SEQUENCE``. Scheduling or updating an
    interview never moves the application's stage.
    """

    __tablename__ = "interviews"
    __table_args__ = (
        Index("ix_interviews_starts_at", "starts_at"),
        Index("ix_interviews_application_id_starts_at", "application_id", "starts_at"),
        # AUTOINCREMENT: a reused id would reuse a deleted interview's calendar UID.
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    application_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("applications.id"), nullable=False
    )
    round: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(24), nullable=False)
    title: Mapped[str | None] = mapped_column(String(200), nullable=True)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False)
    duration_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    location: Mapped[str | None] = mapped_column(String(300), nullable=True)
    meeting_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=InterviewStatus.SCHEDULED.value
    )
    outcome: Mapped[str] = mapped_column(
        String(16), nullable=False, default=InterviewOutcome.PENDING.value
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        onupdate=utc_now,
    )


class InterviewInterviewer(Base):
    """A contact who interviews on one interview (in the order the user listed them)."""

    __tablename__ = "interview_interviewers"
    __table_args__ = (
        UniqueConstraint(
            "interview_id", "contact_id", name="uq_interview_interviewers_interview_contact"
        ),
        Index("ix_interview_interviewers_contact_id", "contact_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    interview_id: Mapped[int] = mapped_column(Integer, ForeignKey("interviews.id"), nullable=False)
    contact_id: Mapped[int] = mapped_column(Integer, ForeignKey("contacts.id"), nullable=False)


class SavedSearch(Base):
    """A named set of ``GET /jobs`` filters the user comes back to.

    ``filters`` holds the request parameters as given (``hours_old`` stays relative, so it
    is applied again on every read), without the ones that were not set. What the user has
    already seen is recorded per job in :class:`SavedSearchSeen`.
    """

    __tablename__ = "saved_searches"
    __table_args__ = (
        UniqueConstraint("name", name="uq_saved_searches_name"),
        # AUTOINCREMENT: a reused id would hand a deleted search's feed URL to a new one.
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    filters: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    # Set by the service: acknowledging jobs must not look like an edit of the search.
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class SavedSearchSeen(Base):
    """One job the user acknowledged for one saved search, by what it said, not by its row.

    ``seen_key`` is a digest of the job's title, company and location (see
    :func:`~autoapply_agent.services.saved_searches.seen_key`). There is deliberately no
    ``job_id``: rows can be deleted, and SQLite can hand a deleted row's id to another job.
    """

    __tablename__ = "saved_search_seen"

    saved_search_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("saved_searches.id", ondelete="CASCADE"), primary_key=True
    )
    seen_key: Mapped[str] = mapped_column(String(32), primary_key=True)
    seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
