"""Replay a saved search over the demo jobs: look, acknowledge, look again after new runs."""

from __future__ import annotations

import argparse
import asyncio
import json
from datetime import timedelta
from pathlib import Path
from typing import Any

from generate_demo_gif import TranscriptDeck, _render_transcript_gif
from httpx import ASGITransport, AsyncClient
from seed_demo_jobs import DEMO_JOBS, add_demo_run

from autoapply_agent.core.config import Settings
from autoapply_agent.core.time import utc_now
from autoapply_agent.db.models import Job
from autoapply_agent.main import create_app

ROOT = Path(__file__).resolve().parents[1]


async def run_demo() -> list[str]:
    """Seed the demo jobs in memory and record the real HTTP exchanges, without a network."""

    settings = Settings(
        DATABASE_URL="sqlite+aiosqlite:///:memory:",
        ENABLE_WORKER=False,
        ENABLE_SCHEDULER=False,
        LLM_ENABLE_ENRICHMENT=False,
        PRIORITY_ALERT_WEBHOOK_ENABLED=False,
    )
    app = create_app(settings)
    lines: list[str] = []
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://demo.local") as client,
    ):

        async def call(method: str, path: str, body: dict[str, Any] | None = None) -> Any:
            response = (await client.request(method, path, json=body)).raise_for_status()
            lines.append(f"{method} {path}" + (f"  {json.dumps(body)}" if body else ""))
            return response.json()

        async def show_new(search_id: int) -> list[str]:
            page = await call("GET", f"/saved-searches/{search_id}/new")
            lines.append(f"  {page['new_count']} new of {page['match_count']} matching")
            lines.extend(
                f"  #{job['id']} {job['title']} | {job['company']} | {job['location']}"
                for job in page["jobs"]
            )
            keys: list[str] = page["seen_keys"]
            return keys

        async def capture(*extra: Job) -> None:
            async with app.state.session_factory() as session:
                run_id = await add_demo_run(session)
                for job in extra:
                    job.run_id = run_id
                    session.add(job)
                await session.commit()

        await capture()
        lines.append(f"# Morning run captured {len(DEMO_JOBS)} jobs (demo data, in memory)")
        search = await call(
            "POST",
            "/saved-searches",
            {"name": "Remote Python", "filters": {"q": "python", "remote": True}},
        )
        lines.append(f"  same filters as GET {search['jobs_url']}")
        await show_new(search["id"])
        lines.append("# Reading marks nothing: ask again, get the same answer")
        shown = await show_new(search["id"])
        seen_path = f"/saved-searches/{search['id']}/seen"
        result = await call("POST", seen_path, {"seen_keys": shown[:1]})
        lines.append(f"  acknowledged {result['acknowledged']}; the others stay new")
        await call("POST", seen_path, {"seen_keys": await show_new(search["id"])})

        await capture()
        lines.append(f"# Noon run captured the same {len(DEMO_JOBS)} jobs again")
        await show_new(search["id"])

        await capture(
            Job(
                title="Python Data Engineer",
                company="Soylent",
                location="Remote - US",
                url="https://boards.greenhouse.io/soylent/jobs/8505",
                score=0.8,
                plan_steps=[],
                created_at=utc_now() - timedelta(days=2),
            )
        )
        lines.append("# Evening run adds one job, time-stamped two days before the last look")
        await show_new(search["id"])
        overview = await call("GET", "/saved-searches")
        lines.extend(
            f"  {item['name']}: {item['new_count']} new of {item['match_count']}"
            for item in overview
        )
    return lines


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--render", action="store_true", help="Refresh the transcript and GIF")
    args = parser.parse_args()
    lines = asyncio.run(run_demo())
    print("\n".join(lines))
    if args.render:
        deck = TranscriptDeck(
            output_filename="saved-searches.gif",
            transcript=Path("docs/guides/SAVED_SEARCHES_DEMO_TRANSCRIPT.txt"),
            title="Saved searches | What is new since I last looked?",
            highlights=(
                ("# ", (139, 148, 158)),
                ("GET ", (121, 192, 255)),
                ("POST ", (121, 192, 255)),
                ("  0 new", (126, 231, 135)),
                ("  1 new", (255, 189, 46)),
                ("  2 new", (255, 189, 46)),
                ("  3 new", (255, 189, 46)),
            ),
            pause_before=("# ", "GET ", "POST "),
            rows=20,
        )
        command = "$ uv run --offline --frozen python scripts/demo_saved_searches.py"
        (ROOT / deck.transcript).write_text("\n".join([command, *lines]) + "\n", encoding="utf-8")
        _render_transcript_gif(deck, ROOT / "assets/demo" / deck.output_filename)


if __name__ == "__main__":
    main()
