"""Replay three months of runs against a board that takes a posting down and lists it again.

The worker, the Lever adapter and the API are the real ones. Only the board's answers and the
clock are simulated, so three months pass in a second and nothing is fetched.
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any
from unittest.mock import patch

from generate_demo_gif import TranscriptDeck, _render_transcript_gif
from httpx import ASGITransport, AsyncClient, MockTransport, Request, Response

from autoapply_agent.core.config import Settings
from autoapply_agent.main import create_app

ROOT = Path(__file__).resolve().parents[1]
BOARD = "https://jobs.lever.co/acme"
ENGINEER, SUPPORT = "Data Engineer", "Support Lead"
POSTINGS = {"a1": ENGINEER, "b2": SUPPORT, "c3": "Tech Writer", "d4": ENGINEER, "e5": ENGINEER}


class Board:
    """The simulated careers page and its list endpoint: the listed ids, or an outage."""

    listed: tuple[str, ...] = ()
    down = False

    def __call__(self, request: Request) -> Response:
        if self.down:
            return Response(503)
        if request.url.host == "api.lever.co":
            return Response(
                200,
                json=[
                    {
                        "id": posting,
                        "text": POSTINGS[posting],
                        "hostedUrl": f"{BOARD}/{posting}",
                        "categories": {"location": "Remote"},
                    }
                    for posting in self.listed
                ],
            )
        rows = (
            f'<div class="posting"><a class="posting-title" href="{BOARD}/{posting}">'
            f'<h5>{POSTINGS[posting]}</h5><span class="sort-by-location">Remote</span></a></div>'
            for posting in self.listed
        )
        return Response(200, text="".join(rows))


async def run_demo() -> list[str]:
    """Record the real HTTP exchanges."""

    settings = Settings(
        DATABASE_URL="sqlite+aiosqlite:///:memory:",
        ENABLE_WORKER=False,
        ENABLE_SCHEDULER=False,
        LLM_ENABLE_ENRICHMENT=False,
        PRIORITY_ALERT_WEBHOOK_ENABLED=False,
    )
    app = create_app(settings)
    board = Board()
    lines: list[str] = []
    fetching = partial(AsyncClient, transport=MockTransport(board))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://demo.local") as client,
    ):

        async def call(method: str, path: str, body: dict[str, Any] | None = None) -> Any:
            return (await client.request(method, path, json=body)).raise_for_status().json()

        async def run(month: int, day: int, *listed: str, note: str, down: bool = False) -> None:
            board.listed, board.down = listed, down
            now = datetime(2026, month, day, 9, tzinfo=UTC)
            await call("POST", "/runs", {})
            with (
                patch("autoapply_agent.services.worker.utc_now", lambda: now),
                patch("autoapply_agent.adapters.board_api.utc_now", lambda: now),
                patch("httpx.AsyncClient", fetching),
            ):
                await app.state.worker._process_one_queued_run()
            lines.append(f"# {now:%b %d} run: {note}")

        async def check_tracked() -> None:
            result = await call("GET", "/applications/postings")
            counts = " ".join(f"{name}={count}" for name, count in result["counts"].items())
            lines.append(f"GET /applications/postings   {counts}")
            for item in result["applications"]:
                lines.append(
                    f"  GONE since {item['posting']['gone_since'][:10]}: {item['title']} "
                    f"(application {item['application_id']}, {item['stage']})"
                )

        await call(
            "POST",
            "/source-configs",
            {"name": "Acme careers", "source_type": "lever", "base_url": BOARD},
        )
        await run(10, 1, "a1", "b2", "c3", note="3 postings on the board")
        for job in await call("GET", "/jobs"):
            if job["title"] in (ENGINEER, SUPPORT):
                stage = "applied" if job["title"] == ENGINEER else "saved"
                await call("POST", "/applications", {"job_id": job["id"], "stage": stage})
        lines.append(f"  tracking {ENGINEER} (applied) and {SUPPORT} (saved)")
        await check_tracked()
        await run(10, 8, "b2", "c3", note=f"{ENGINEER} is not listed; one look is not proof")
        await check_tracked()
        await run(10, 9, note="the board answers 503; that proves nothing", down=True)
        await check_tracked()
        await run(10, 10, "b2", "c3", note="second complete list without it")
        await check_tracked()

        await run(11, 2, "b2", "c3", "d4", note=f"{ENGINEER} is listed under a new id")
        await run(11, 20, "b2", "c3", note="taken down")
        await run(11, 21, "b2", "c3", note="still down")
        await run(12, 15, "b2", "c3", "e5", note="listed again under a third id")
        page = await call("GET", "/jobs/lifecycle?reposted=true")
        lines.append("GET /jobs/lifecycle?reposted=true")
        lines.extend(
            f"  {item['url'].removeprefix('https://')}  {item['status']:<5} "
            f"seen {item['first_seen_at'][5:10]} to {item['last_seen_at'][5:10]}, "
            f"listed {item['times_listed']} times since {item['first_listed_at'][:10]}"
            for item in page["postings"]
        )
        stages = [item["stage"] for item in await call("GET", "/applications")]
        lines.append(f"# Applications were not moved: {', '.join(sorted(stages))}")
    return lines


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--render", action="store_true", help="Refresh the transcript and GIF")
    args = parser.parse_args()
    lines = asyncio.run(run_demo())
    print("\n".join(lines))
    if args.render:
        deck = TranscriptDeck(
            output_filename="closed-postings.gif",
            transcript=Path("docs/guides/CLOSED_POSTINGS_DEMO_TRANSCRIPT.txt"),
            title="Closed postings | Is the job I am preparing for still listed?",
            highlights=(
                ("# ", (139, 148, 158)),
                ("GET ", (121, 192, 255)),
                ("  GONE ", (255, 123, 114)),
                ("  jobs.lever.co", (126, 231, 135)),
            ),
            pause_before=("# ", "GET "),
            rows=24,
        )
        command = "$ uv run --offline --frozen python scripts/demo_closed_postings.py"
        (ROOT / deck.transcript).write_text("\n".join([command, *lines]) + "\n", encoding="utf-8")
        _render_transcript_gif(deck, ROOT / "assets/demo" / deck.output_filename)


if __name__ == "__main__":
    main()
