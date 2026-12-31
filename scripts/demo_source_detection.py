"""Paste careers links into the real API and add the first one as a source, without a network."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from typing import Any

from generate_demo_gif import TranscriptDeck, _render_transcript_gif
from httpx import ASGITransport, AsyncClient

from autoapply_agent.core.config import Settings
from autoapply_agent.main import create_app

ROOT = Path(__file__).resolve().parents[1]
OTHER_LINKS = (
    (
        "One job on Workday: the adapter needs the board, not the job",
        "https://acme.wd5.myworkdayjobs.com/en-US/External/job/Berlin/Engineer_R-12",
    ),
    (
        "SmartRecruiters is recognised, with a warning about the adapter",
        "https://jobs.smartrecruiters.com/Acme/744000012345678-engineer",
    ),
    ("The company's own domain says nothing about the system", "https://careers.acme.com/jobs/42"),
    ("A lookalike host is not Greenhouse", "https://boards.greenhouse.io.evil.com/acme"),
)


async def run_demo() -> list[str]:
    """Record the real HTTP exchanges with an API on an empty in-memory database."""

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

        async def post(path: str, body: dict[str, Any]) -> Any:
            response = (await client.post(path, json=body)).raise_for_status()
            lines.append(f"POST {path}  {json.dumps(body)}")
            return response.json()

        async def detect(link: str) -> list[dict[str, Any]]:
            answer = await post("/source-configs/detect", {"url": link})
            lines.append(f"  {answer['status']}: {answer['message']}")
            for board in answer["candidates"]:
                lines.append(f"  source_type {board['source_type']}  base_url {board['base_url']}")
                if board["warning"]:
                    lines.append(f"  warning: {board['warning']}")
            boards: list[dict[str, Any]] = answer["candidates"]
            return boards

        lines.append("# Paste the link of one job, tracking parameters included")
        link = "https://boards.greenhouse.io/acme/jobs/123?gh_src=newsletter"
        board = (await detect(link))[0]
        for item in board["decided_by"]:
            lines.append(f"  decided by {item['part']}: {item['value']} ({item['meaning']})")
        lines.append("# Send the returned create_body as it is")
        source = await post("/source-configs", board["create_body"])
        lines.append(f"  created source {source['id']}: {source['name']}")
        lines.append("# The same board again, by its newer address")
        await detect("job-boards.greenhouse.io/acme")
        for title, other in OTHER_LINKS:
            lines.append(f"# {title}")
            await detect(other)
    return lines


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--render", action="store_true", help="Refresh the transcript and GIF")
    args = parser.parse_args()
    lines = asyncio.run(run_demo())
    print("\n".join(lines))
    if args.render:
        deck = TranscriptDeck(
            output_filename="source-detection.gif",
            transcript=Path("docs/guides/SOURCE_DETECTION_DEMO_TRANSCRIPT.txt"),
            title="Source detection | Paste a careers link, get a source",
            highlights=(
                ("# ", (139, 148, 158)),
                ("POST ", (121, 192, 255)),
                ("  detected", (126, 231, 135)),
                ("  created", (126, 231, 135)),
                ("  not_detected", (255, 189, 46)),
                ("  warning", (255, 189, 46)),
            ),
            pause_before=("# ",),
            rows=24,
        )
        command = "$ uv run --offline --frozen python scripts/demo_source_detection.py"
        (ROOT / deck.transcript).write_text("\n".join([command, *lines]) + "\n", encoding="utf-8")
        _render_transcript_gif(deck, ROOT / "assets/demo" / deck.output_filename)


if __name__ == "__main__":
    main()
