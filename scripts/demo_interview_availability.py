"""Replay interview availability against an isolated, in-memory tracker."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from generate_demo_gif import TranscriptDeck, _render_transcript_gif
from httpx import ASGITransport, AsyncClient

from autoapply_agent.core.config import Settings
from autoapply_agent.db.models import Job, Run
from autoapply_agent.main import create_app

ROOT = Path(__file__).resolve().parents[1]


async def run_demo() -> list[str]:
    """Seed fictional rounds and capture the real HTTP responses without a network."""

    settings = Settings(
        DATABASE_URL="sqlite+aiosqlite:///:memory:",
        ENABLE_WORKER=False,
        ENABLE_SCHEDULER=False,
        LLM_ENABLE_ENRICHMENT=False,
        PRIORITY_ALERT_WEBHOOK_ENABLED=False,
    )
    app = create_app(settings)
    lines = ["Fictional interviews | 2026-12-10 | UTC | in-memory SQLite"]
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://demo.local") as client,
    ):
        async with app.state.session_factory() as session:
            session.add(Run(id="demo", status="completed"))
            await session.flush()
            job = Job(
                run_id="demo",
                title="Demo engineer",
                url="https://example.org/demo",
                score=1,
                plan_steps=[],
            )
            session.add(job)
            await session.commit()
        tracked = await client.post("/applications", json={"job_id": job.id})
        application_id = tracked.raise_for_status().json()["id"]
        for time, minutes, status in [
            ("08:30", 45, "scheduled"),
            ("10:00", 60, "rescheduled"),
            ("11:30", 30, "cancelled"),
        ]:
            response = await client.post(
                f"/applications/{application_id}/interviews",
                json={
                    "kind": "phone",
                    "starts_at": f"2026-12-10T{time}:00Z",
                    "duration_minutes": minutes,
                    "status": status,
                },
            )
            item = response.raise_for_status().json()
            lines.append(
                f"  {item['starts_at'][11:16]} - {item['ends_at'][11:16]}  {item['status']}"
            )

        for duration in (45, 60, 75):
            path = (
                "/interviews/availability?start=2026-12-10T09:00Z"
                f"&end=2026-12-10T12:00Z&duration_minutes={duration}"
            )
            result = (await client.get(path)).raise_for_status()
            windows = result.json()
            lines.extend([f"GET {path}", f"HTTP {result.status_code} | windows: {len(windows)}"])
            lines.extend(f"  {json.dumps(window)}" for window in windows)
        lines.append("Check your own calendar before proposing a time. Nothing was booked.")
    return lines


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--render", action="store_true", help="Refresh the transcript and GIF")
    args = parser.parse_args()
    lines = asyncio.run(run_demo())
    print("\n".join(lines))
    if args.render:
        deck = TranscriptDeck(
            output_filename="interview-availability.gif",
            transcript=Path("docs/guides/INTERVIEW_AVAILABILITY_DEMO_TRANSCRIPT.txt"),
            title="Interview availability | Which gaps fit a 45, 60 or 75 minute round?",
            highlights=(("GET ", (121, 192, 255)), ("HTTP ", (126, 231, 135))),
            pause_before=("GET ", "Check "),
            rows=16,
        )
        command = "$ uv run --offline --frozen python scripts/demo_interview_availability.py"
        (ROOT / deck.transcript).write_text("\n".join([command, *lines]) + "\n", encoding="utf-8")
        _render_transcript_gif(deck, ROOT / "assets/demo" / deck.output_filename)


if __name__ == "__main__":
    main()
