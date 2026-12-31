"""Match one resume with a Greenhouse board before and after its descriptions are read.

Offline: a stand-in for the network answers the two Greenhouse addresses from
``docs/guides/demo-greenhouse``. The API, worker, adapter and matching are the real ones.
"""

from __future__ import annotations

import argparse
import logging
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from autoapply_agent.core.config import Settings
from autoapply_agent.main import create_app

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "docs/guides/demo-greenhouse"
BOARD_URL = "https://job-boards.greenhouse.io/tidewater-robotics"
API_URL = "https://boards-api.greenhouse.io/v1/boards/tidewater-robotics/jobs?content=true"
RESUME = "Python, FastAPI, PostgreSQL, Kafka, Kubernetes, React"


class Greenhouse:
    """Answer the board page and, once ``api_up`` is set, the Job Board API."""

    def __init__(self) -> None:
        """Start with the Job Board API unavailable."""

        self.api_up = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        """Serve one request from the fixtures; any other address is an error."""

        if str(request.url) == BOARD_URL:
            return httpx.Response(200, text=(FIXTURES / "board.html").read_text("utf-8"))
        if str(request.url) == API_URL:
            if not self.api_up:
                return httpx.Response(503)
            return httpx.Response(200, content=(FIXTURES / "jobs.json").read_bytes())
        raise AssertionError(f"unexpected request to {request.url}")


def capture(client: TestClient) -> list[str]:
    """Run one discovery and return the lines that describe what it stored."""

    run = client.post("/runs", json={}).raise_for_status().json()
    deadline = time.monotonic() + 30
    while run["status"] not in ("completed", "failed", "cancelled"):
        if time.monotonic() > deadline:
            raise SystemExit("the run did not finish in 30 seconds")
        time.sleep(0.05)
        run = client.get(f"/runs/{run['id']}").raise_for_status().json()

    scope: dict[str, Any] = {"run_id": run["id"]}
    report = client.get("/jobs/skills", params={**scope, "limit": 100}).raise_for_status().json()
    jobs = client.get("/jobs", params=scope).raise_for_status().json()
    with_pay = sum(job["salary_currency"] is not None for job in jobs)
    match = client.post("/jobs/match", json={"resume_text": RESUME, **scope})
    lines = [
        f"  jobs {len(jobs)} | without description {report['jobs_without_description']}"
        f" | different skills {len(report['skills'])} | with stated pay {with_pay}",
        "  POST /jobs/match",
    ]
    for job in match.raise_for_status().json()["jobs"]:
        matched = ", ".join(job["matched_skills"]) or "-"
        lines.append(f"    {job['match_score']:.2f}  {job['title']}")
        lines.append(f"          matched: {matched}")
        lines.append(f"          missing: {', '.join(job['missing_skills']) or '-'}")
    return lines


def run_demo() -> list[str]:
    """Capture the same board twice: titles only, then with descriptions."""

    greenhouse = Greenhouse()
    real_client = httpx.AsyncClient

    def client_factory(**options: Any) -> httpx.AsyncClient:
        return real_client(transport=httpx.MockTransport(greenhouse), **options)

    logging.getLogger("autoapply_agent").setLevel(logging.ERROR)
    with TemporaryDirectory() as folder:
        settings = Settings(
            DATABASE_URL=f"sqlite+aiosqlite:///{Path(folder) / 'demo.db'}",
            ENABLE_WORKER=True,
            WORKER_POLL_INTERVAL_SECONDS=0.05,
            ENABLE_SCHEDULER=False,
            LLM_ENABLE_ENRICHMENT=False,
            PRIORITY_ALERT_WEBHOOK_ENABLED=False,
        )
        with (
            patch("httpx.AsyncClient", client_factory),
            TestClient(create_app(settings)) as client,
        ):
            source = {"name": "demo", "source_type": "greenhouse", "base_url": BOARD_URL}
            client.post("/source-configs", json=source).raise_for_status()
            lines = [f"Resume: {RESUME}", "", "BEFORE: board page only (titles)"]
            lines += capture(client)
            greenhouse.api_up = True
            lines += ["", "AFTER: board page + one Job Board API request (descriptions)"]
            return lines + capture(client)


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
            output_filename="board-descriptions.gif",
            transcript=Path("docs/guides/BOARD_DESCRIPTIONS_DEMO_TRANSCRIPT.txt"),
            title="One resume, one Greenhouse board | titles only, then with descriptions",
            highlights=(("BEFORE", (255, 189, 46)), ("AFTER", (126, 231, 135))),
            pause_before=("BEFORE", "AFTER"),
            rows=34,
        )
        command = "$ uv run --offline --frozen python scripts/demo_board_descriptions.py"
        (ROOT / deck.transcript).write_text("\n".join([command, *lines]) + "\n", encoding="utf-8")
        _render_transcript_gif(deck, ROOT / "assets/demo" / deck.output_filename)


if __name__ == "__main__":
    main()
