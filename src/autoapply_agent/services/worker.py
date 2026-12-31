"""In-process async worker for queued run processing."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping

from sqlalchemy import Select, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from autoapply_agent.adapters.base import CANCEL_CHECK, CareerSourceAdapter, SourceAdapterError
from autoapply_agent.adapters.board_api import ListedJobs
from autoapply_agent.core.time import utc_now
from autoapply_agent.db.models import Job, Run, RunStatus, SourceConfig, SourceType
from autoapply_agent.services.agent_decision import AgentDecision, AgentDecisionEngine
from autoapply_agent.services.compensation import compensation_columns
from autoapply_agent.services.events import append_run_event
from autoapply_agent.services.llm_enrichment import LLMEnrichmentResult, LLMEnrichmentService
from autoapply_agent.services.planning import DeterministicPlanningService
from autoapply_agent.services.posting_lifecycle import record_board_list
from autoapply_agent.services.runs import (
    HEARTBEAT_SECONDS,
    PROCESSING_STATUSES,
    end_interrupted_runs,
    finish_run,
    refresh_run,
)
from autoapply_agent.services.scoring import DeterministicScoringService

logger = logging.getLogger(__name__)


class _RunEndedElsewhereError(Exception):
    """Another worker ended the run as interrupted; this one must write nothing more."""


class InProcessWorker:
    """Poll queued runs and process them asynchronously."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        adapters: Mapping[SourceType, CareerSourceAdapter],
        scoring_service: DeterministicScoringService,
        planning_service: DeterministicPlanningService,
        llm_enrichment_service: LLMEnrichmentService | None,
        poll_interval_seconds: float,
        default_timeout_seconds: float,
        max_jobs_per_source: int,
    ) -> None:
        """Initialize worker dependencies.

        Args:
            session_factory: Async DB session factory.
            adapters: Source adapters by source type.
            scoring_service: Deterministic score service.
            planning_service: Deterministic planning service.
            llm_enrichment_service: Optional LLM rationale enricher.
            poll_interval_seconds: Queue polling interval.
            default_timeout_seconds: Default adapter timeout.
            max_jobs_per_source: Per source job cap.
        """

        self._session_factory = session_factory
        self._adapters = adapters
        self._decision_engine = AgentDecisionEngine(
            scoring_service=scoring_service,
            planning_service=planning_service,
        )
        self._llm_enrichment_service = llm_enrichment_service
        self._poll_interval_seconds = poll_interval_seconds
        self._default_timeout_seconds = default_timeout_seconds
        self._max_jobs_per_source = max_jobs_per_source
        self._stop_event = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._next_interrupted_check = 0.0

    async def start(self) -> None:
        """End interrupted runs, then start the polling task if it is not already running.

        The scheduler starts after this, so it never skips a missed fire for a dead run.
        A check that fails is raised: the app must not start its scheduler without it.
        """

        if self._task is not None and not self._task.done():
            return
        self._stop_event.clear()
        await self._end_interrupted_runs()
        self._task = asyncio.create_task(self._run_loop(), name="autoapply-worker")

    async def stop(self) -> None:
        """Stop worker polling task and await completion."""

        self._stop_event.set()
        if self._task is not None:
            await self._task
        self._task = None

    async def _run_loop(self) -> None:
        """Continuously poll and process queued runs."""

        while not self._stop_event.is_set():
            try:
                await self._end_interrupted_runs()
                processed = await self._process_one_queued_run()
                if not processed:
                    await asyncio.wait_for(
                        self._stop_event.wait(),
                        timeout=self._poll_interval_seconds,
                    )
            except TimeoutError:
                continue
            except Exception:
                logger.exception("worker loop iteration failed")
                await asyncio.sleep(self._poll_interval_seconds)

    async def _end_interrupted_runs(self) -> None:
        """End runs left active by a dead process: at start, then between runs."""

        clock = asyncio.get_running_loop().time
        if clock() < self._next_interrupted_check:
            return
        self._next_interrupted_check = clock() + HEARTBEAT_SECONDS
        async with self._session_factory() as session:
            ended = await end_interrupted_runs(session, now=utc_now())
            await session.commit()
        for run_id in ended:
            logger.warning("run_interrupted run_id=%s", run_id)

    async def _keep_refreshed(self, run_id: str, finished: asyncio.Event) -> None:
        """Refresh ``run_id`` until ``finished``, so no other worker takes it for dead."""

        while True:
            try:
                await asyncio.wait_for(finished.wait(), timeout=HEARTBEAT_SECONDS)
                return
            except TimeoutError:
                pass
            try:
                async with self._session_factory() as session:
                    await refresh_run(session, run_id, now=utc_now())
                    await session.commit()
            except Exception as exc:  # drivers raise their own errors while connecting
                logger.warning("run_refresh_failed run_id=%s error=%s", run_id, type(exc).__name__)

    async def _process_one_queued_run(self) -> bool:
        """Claim and process one queued run.

        Returns:
            True when a run was processed, else False.
        """

        async with self._session_factory() as session:
            claimed_run_id = await self._claim_next_queued_run(session)
            if claimed_run_id is None:
                return False

            await append_run_event(
                session,
                claimed_run_id,
                "run.started",
                "Run moved to running state",
            )
            await session.commit()

        finished = asyncio.Event()
        heartbeat = asyncio.create_task(self._keep_refreshed(claimed_run_id, finished))
        try:
            await self._execute_run(claimed_run_id)
        finally:
            finished.set()
            await heartbeat
        return True

    async def _execute_run(self, run_id: str) -> None:
        """Execute run across configured sources.

        Args:
            run_id: Run identifier.
        """

        try:
            async with self._session_factory() as session:
                run = await self._load_run_or_raise(session, run_id)
                sources = await self._resolve_sources(session, run)
                # Checked after resolving, so a cancel committed meanwhile stops the run
                # before the first fetch and before an empty source list completes it.
                if await self._cancel_if_requested(session, run):
                    return

                if not sources:
                    await self._finish(
                        session,
                        run.id,
                        RunStatus.COMPLETED,
                        "run.no_sources",
                        "No matching enabled source configuration found",
                    )
                    return

                seen_urls: set[str] = set()
                for source_config in sources:
                    await self._process_source(session, run, source_config, seen_urls)
                    # Empty fetches and source errors never reach the per-job check, so
                    # re-read the flag after every source: before the next source starts
                    # and before the run is completed.
                    if await self._cancel_if_requested(session, run):
                        return

                await self._finish(
                    session,
                    run.id,
                    RunStatus.COMPLETED,
                    "run.completed",
                    "Run completed successfully",
                )
        except _RunEndedElsewhereError:
            # Leaving the session above rolled back what this worker had not committed.
            logger.warning("run_ended_elsewhere run_id=%s", run_id)
        except Exception as exc:
            logger.exception("run execution failed", extra={"run_id": run_id})
            async with self._session_factory() as session:
                if await finish_run(
                    session, run_id, RunStatus.FAILED, now=utc_now(), error_message=str(exc)
                ):
                    await append_run_event(session, run_id, "run.failed", f"Run failed: {exc!s}")
                    await session.commit()

    @staticmethod
    async def _confirm_active(session: AsyncSession, run_id: str) -> None:
        """Refresh the run right before writing its jobs or events.

        Raises:
            _RunEndedElsewhereError: If the run has already ended.
        """

        if not await refresh_run(session, run_id, now=utc_now()):
            raise _RunEndedElsewhereError

    @staticmethod
    async def _finish(
        session: AsyncSession, run_id: str, status: RunStatus, event_type: str, message: str
    ) -> None:
        """End the run, record its final event and commit.

        Raises:
            _RunEndedElsewhereError: If the run has already ended.
        """

        if not await finish_run(session, run_id, status, now=utc_now()):
            raise _RunEndedElsewhereError
        await append_run_event(session, run_id, event_type, message)
        await session.commit()

    async def _process_source(
        self,
        session: AsyncSession,
        run: Run,
        source_config: SourceConfig,
        seen_urls: set[str],
    ) -> None:
        """Process one configured source for a run.

        Args:
            session: Active async DB session.
            run: Active run model.
            source_config: Source configuration model.
            seen_urls: URLs already persisted for this run (cross-source dedup).
        """

        await self._confirm_active(session, run.id)
        adapter = self._adapters.get(SourceType(source_config.source_type))
        if adapter is None:
            await append_run_event(
                session,
                run.id,
                "source.unsupported",
                f"No adapter found for source type {source_config.source_type}",
                payload={"source_config_id": source_config.id},
            )
            await session.commit()
            return

        await append_run_event(
            session,
            run.id,
            "source.started",
            f"Processing source config {source_config.name}",
            payload={
                "source_config_id": source_config.id,
                "source_type": source_config.source_type,
            },
        )
        await session.commit()

        async def cancel_requested() -> bool:
            requested = await self._is_cancel_requested(session, run.id)
            await session.commit()  # Hold no transaction while the adapter waits for a site.
            return requested

        timeout_seconds = source_config.timeout_seconds or self._default_timeout_seconds
        base_url = source_config.base_url
        cancel_check = CANCEL_CHECK.set(cancel_requested)
        try:
            jobs = await adapter.fetch_jobs(
                base_url=base_url,
                timeout_seconds=timeout_seconds,
                max_jobs=self._max_jobs_per_source,
            )
        except SourceAdapterError as exc:
            await self._confirm_active(session, run.id)
            await append_run_event(
                session,
                run.id,
                "source.failed",
                f"Source fetch failed: {exc!s}",
                payload={"source_config_id": source_config.id},
            )
            await session.commit()
            return
        finally:
            CANCEL_CHECK.reset(cancel_check)

        inserted_count = 0
        for job_candidate in jobs:
            if await self._cancel_if_requested(session, run):
                return

            if job_candidate.url in seen_urls:
                continue

            decision = self._decision_engine.evaluate(job_candidate, run.query)
            llm_enrichment = None
            if self._llm_enrichment_service is not None:
                # Never wait on the provider inside a write transaction: on SQLite it
                # would lock every API write, a cancel included, out of the database.
                await session.commit()
                llm_enrichment = await self._llm_enrichment_service.enrich_job_decision(
                    job_candidate=job_candidate,
                    query=run.query,
                    deterministic_rationale=decision.rationale,
                )
            raw = self._build_job_raw_payload(job_candidate.raw, decision, llm_enrichment)
            # Pay is informational: it is stored for filters and exports, never scored.
            if job_candidate.compensation is not None:
                raw["compensation"] = job_candidate.compensation.to_payload()
            # Refresh the run before the job and its events: on SQLite the UPDATE takes the
            # write lock first, so the event sequence read next counts events the API (a
            # cancel) committed while the provider call was in flight.
            await self._confirm_active(session, run.id)
            session.add(
                Job(
                    run_id=run.id,
                    source_config_id=source_config.id,
                    external_id=job_candidate.external_id,
                    title=job_candidate.title,
                    location=job_candidate.location,
                    company=job_candidate.company,
                    url=job_candidate.url,
                    score=decision.score,
                    plan_steps=self._build_plan_steps(decision, llm_enrichment),
                    raw=raw,
                    **compensation_columns(job_candidate.compensation),
                )
            )
            await session.flush()
            if llm_enrichment is not None:
                await append_run_event(
                    session,
                    run.id,
                    "agent.llm_enrichment",
                    f"LLM enrichment consumed from {llm_enrichment.provider}",
                    payload={
                        "source_config_id": source_config.id,
                        "url": job_candidate.url,
                        "provider": llm_enrichment.provider,
                        "model": llm_enrichment.model,
                    },
                )
            await append_run_event(
                session,
                run.id,
                "agent.decision",
                f"Decision created for {job_candidate.title}",
                payload={
                    "source_config_id": source_config.id,
                    "url": job_candidate.url,
                    "priority_tier": decision.priority_tier,
                    "score": decision.score,
                    "matched_terms": decision.matched_query_terms,
                },
            )
            seen_urls.add(job_candidate.url)
            inserted_count += 1

        await self._confirm_active(session, run.id)
        if isinstance(jobs, ListedJobs):
            try:
                async with session.begin_nested():
                    await record_board_list(
                        session,
                        jobs.board_list,
                        run_id=run.id,
                        source_config_id=source_config.id,
                        base_url=base_url,
                    )
            except Exception as exc:  # the jobs matter more than the closed-posting record
                logger.warning(
                    "board_list_not_recorded run_id=%s source_config_id=%s error=%s",
                    run.id,
                    source_config.id,
                    type(exc).__name__,
                )
        await append_run_event(
            session,
            run.id,
            "source.completed",
            f"Processed source {source_config.name}",
            payload={"source_config_id": source_config.id, "jobs_inserted": inserted_count},
        )
        await session.commit()

    async def _cancel_if_requested(self, session: AsyncSession, run: Run) -> bool:
        """Mark the run cancelled if cancellation was requested.

        Safe to call repeatedly: a run that has already ended, here or by another worker,
        is left as is, so no duplicate final event is written.

        Args:
            session: Active async DB session.
            run: Run model being processed.

        Returns:
            True when the run has ended and processing must stop.
        """

        cancel_requested = await self._is_cancel_requested(session, run.id)
        if run.status not in PROCESSING_STATUSES:
            return True
        if not cancel_requested:
            return False
        await self._mark_cancelled(session, run)
        return True

    async def _mark_cancelled(self, session: AsyncSession, run: Run) -> None:
        """Mark run as cancelled and persist event.

        Args:
            session: Active async DB session.
            run: Run model to update.
        """

        await self._finish(
            session, run.id, RunStatus.CANCELLED, "run.cancelled", "Run cancelled by request"
        )

    async def _resolve_sources(self, session: AsyncSession, run: Run) -> list[SourceConfig]:
        """Resolve enabled source configs for a run.

        Args:
            session: Active async DB session.
            run: Run model.

        Returns:
            List of source configs to process.
        """

        query = (
            select(SourceConfig)
            .where(SourceConfig.enabled.is_(True))
            .order_by(SourceConfig.id.asc())
        )
        if run.source_config_ids:
            query = query.where(SourceConfig.id.in_(run.source_config_ids))
        result = await session.scalars(query)
        return list(result)

    async def _is_cancel_requested(self, session: AsyncSession, run_id: str) -> bool:
        """Check if cancellation was requested for a run.

        The run row is re-read from the database: the worker keeps one session per
        run with ``expire_on_commit=False``, so an identity-map hit would return the
        stale flag and miss cancellations committed by the API in another session.

        Args:
            session: Active async DB session.
            run_id: Run identifier.

        Returns:
            True if cancellation flag is set.

        Raises:
            ValueError: If run does not exist.
        """

        run = await session.get(Run, run_id, populate_existing=True)
        if run is None:
            raise ValueError(f"run not found: {run_id}")
        return bool(run.cancel_requested)

    @staticmethod
    async def _load_run_or_raise(session: AsyncSession, run_id: str) -> Run:
        """Load run or raise ValueError if missing.

        Args:
            session: Active async DB session.
            run_id: Run identifier.

        Returns:
            Loaded run model.

        Raises:
            ValueError: If run does not exist.
        """

        run = await session.get(Run, run_id)
        if run is None:
            raise ValueError(f"run not found: {run_id}")
        return run

    @staticmethod
    async def _claim_next_queued_run(session: AsyncSession) -> str | None:
        """Atomically claim the next queued run for processing.

        Args:
            session: Active async DB session.

        Returns:
            Claimed run identifier, or None when no run was claimable.
        """

        next_run_query: Select[tuple[str]] = (
            select(Run.id)
            .where(Run.status == RunStatus.QUEUED.value)
            .order_by(Run.created_at.asc())
            .limit(1)
        )
        run_id = await session.scalar(next_run_query)
        if run_id is None:
            return None

        claim_statement = (
            update(Run)
            .where(
                Run.id == run_id,
                Run.status == RunStatus.QUEUED.value,
            )
            .values(
                status=RunStatus.RUNNING.value,
                started_at=utc_now(),
            )
            .returning(Run.id)
        )
        claimed_run_id = await session.scalar(claim_statement)
        if claimed_run_id is None:
            return None

        return claimed_run_id

    @staticmethod
    def _build_job_raw_payload(
        existing_raw: dict[str, object] | None,
        decision: AgentDecision,
        llm_enrichment: LLMEnrichmentResult | None,
    ) -> dict[str, object]:
        """Merge source payload with deterministic agent decision trace.

        Args:
            existing_raw: Adapter-provided raw payload.
            decision: Decision package from the agent engine.
            llm_enrichment: Optional provider enrichment result.

        Returns:
            Merged raw payload with `agent_decision` details.
        """

        merged_payload: dict[str, object] = dict(existing_raw or {})
        merged_payload["agent_decision"] = {
            "priority_tier": decision.priority_tier,
            "matched_query_terms": decision.matched_query_terms,
            "rationale": decision.rationale,
        }
        if llm_enrichment is not None:
            merged_payload["llm_enrichment"] = {
                "provider": llm_enrichment.provider,
                "model": llm_enrichment.model,
                "summary": llm_enrichment.summary,
            }
        return merged_payload

    @staticmethod
    def _build_plan_steps(
        decision: AgentDecision, llm_enrichment: LLMEnrichmentResult | None
    ) -> list[str]:
        """Build plan steps with optional LLM-informed recommendation line.

        Args:
            decision: Deterministic decision result.
            llm_enrichment: Optional provider enrichment result.

        Returns:
            Plan steps list for persistence.
        """

        plan_steps = list(decision.plan_steps)
        if llm_enrichment is None:
            return plan_steps

        if llm_enrichment.summary.strip():
            plan_steps.append(
                f"LLM insight ({llm_enrichment.provider}): {llm_enrichment.summary.strip()}"
            )
        return plan_steps
