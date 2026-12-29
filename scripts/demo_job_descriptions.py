"""Capture a synthetic JSON-LD board and show what the kept descriptions add to matching."""

from __future__ import annotations

import argparse
import os
import time
from functools import partial
from http.server import HTTPServer, SimpleHTTPRequestHandler
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from fastapi.testclient import TestClient

from autoapply_agent.core.config import Settings
from autoapply_agent.main import create_app

ROOT = Path(__file__).resolve().parents[1]
BOARD = ROOT / "docs/guides/demo-board"
RESUME = "Python, FastAPI, PostgreSQL and React"


class QuietHandler(SimpleHTTPRequestHandler):
    """Serve the board without printing one line per request."""

    def log_message(self, format: str, *args: object) -> None:
        """Drop the access log."""


def capture(client: TestClient, base_url: str) -> list[str]:
    """Run one discovery over ``base_url`` and return the lines to print."""

    source = {"name": "demo-board", "source_type": "jsonld", "base_url": base_url}
    client.post("/source-configs", json=source).raise_for_status()
    run = client.post("/runs", json={}).raise_for_status().json()
    lines = ["POST /runs (JSON-LD board with 3 fictional postings)"]
    deadline = time.monotonic() + 30
    while run["status"] not in ("completed", "failed", "cancelled"):
        if time.monotonic() > deadline:
            raise SystemExit("the run did not finish in 30 seconds")
        time.sleep(0.05)
        run = client.get(f"/runs/{run['id']}").raise_for_status().json()
    lines.append(f"  run {run['status']}")

    lines.append("GET /jobs?sort=score")
    for job in client.get("/jobs", params={"sort": "score"}).raise_for_status().json():
        lines += [f"  {job['title']}", f"    {job['raw'].get('description', '(no description)')}"]

    report = client.get("/jobs/skills").raise_for_status().json()
    lines.append("GET /jobs/skills")
    lines.append(f"  jobs without a description: {report['jobs_without_description']}")
    lines += [
        f"  {row['jobs']} of {report['jobs_analyzed']}  {row['skill']}" for row in report["skills"]
    ]

    lines.append(f'POST /jobs/match  resume_text: "{RESUME}"')
    match = client.post("/jobs/match", json={"resume_text": RESUME}).raise_for_status().json()
    lines += [
        f"  {job['match_score']:.2f}  {job['title']} — {job['explanation']}"
        for job in match["jobs"]
    ]
    return lines


def run_demo() -> list[str]:
    """Serve the board on loopback, start the API and its worker, and capture the board."""

    os.environ["no_proxy"] = os.environ["NO_PROXY"] = "127.0.0.1"
    handler = partial(QuietHandler, directory=str(BOARD))
    with TemporaryDirectory() as folder, HTTPServer(("127.0.0.1", 0), handler) as board:
        settings = Settings(
            DATABASE_URL=f"sqlite+aiosqlite:///{Path(folder) / 'demo.db'}",
            ENABLE_WORKER=True,
            WORKER_POLL_INTERVAL_SECONDS=0.05,
            ENABLE_SCHEDULER=False,
            LLM_ENABLE_ENRICHMENT=False,
            PRIORITY_ALERT_WEBHOOK_ENABLED=False,
            HTTP_TIMEOUT_SECONDS=5,
        )
        thread = Thread(target=board.serve_forever, kwargs={"poll_interval": 0.05})
        thread.start()
        try:
            with TestClient(create_app(settings)) as client:
                return capture(client, f"http://127.0.0.1:{board.server_port}/")
        finally:
            board.shutdown()
            thread.join()


def main() -> None:
    """Print the demo; with ``--render``, refresh its transcript and GIF."""

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--render", action="store_true", help="Refresh the transcript and GIF")
    args = parser.parse_args()
    lines = run_demo()
    print("\n".join(lines))
    if args.render:
        # Pillow is a development dependency; the text demo must run without it.
        from generate_demo_gif import TranscriptDeck, _render_transcript_gif

        deck = TranscriptDeck(
            output_filename="job-descriptions.gif",
            transcript=Path("docs/guides/JOB_DESCRIPTIONS_DEMO_TRANSCRIPT.txt"),
            title="Kept descriptions | Skills that the job title does not name",
            highlights=(("GET ", (121, 192, 255)), ("POST ", (126, 231, 135))),
            pause_before=("GET ", "POST "),
            rows=30,
        )
        command = "$ uv run --offline --frozen python scripts/demo_job_descriptions.py"
        (ROOT / deck.transcript).write_text("\n".join([command, *lines]) + "\n", encoding="utf-8")
        _render_transcript_gif(deck, ROOT / "assets/demo" / deck.output_filename)


if __name__ == "__main__":
    main()
