"""Discover a synthetic JSON-LD board through the public API and keep the evidence."""

from __future__ import annotations

import argparse
import json
import os
import time
from functools import partial
from http.server import HTTPServer, SimpleHTTPRequestHandler
from pathlib import Path
from threading import Thread
from typing import Any
from uuid import uuid4

from fastapi.testclient import TestClient

from autoapply_agent.core.config import Settings
from autoapply_agent.main import create_app

BOARD = Path(__file__).resolve().parents[1] / "examples" / "discovery" / "board.html"
QUERY = "remote python backend engineer"
PROFILE = "Python, Kubernetes and platform engineering."


def discover(client: TestClient, board_url: str) -> dict[str, Any]:
    """Run discovery and read both rankings via the same routes as an HTTP client."""
    source = (
        client.post(
            "/source-configs",
            json={"name": "sample-works", "source_type": "jsonld", "base_url": board_url},
        )
        .raise_for_status()
        .json()
    )
    queued = (
        client.post("/runs", json={"query": QUERY, "source_config_ids": [source["id"]]})
        .raise_for_status()
        .json()
    )
    run_id = queued["id"]
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        run = client.get(f"/runs/{run_id}").raise_for_status().json()
        if run["status"] in {"completed", "failed", "cancelled"}:
            break
        time.sleep(0.05)
    else:
        raise TimeoutError(f"run {run_id} did not finish in 30 seconds")

    return {
        "source": source,
        "queued": queued,
        "run": run,
        "events": client.get(f"/runs/{run_id}/events").raise_for_status().json(),
        "jobs": client.get("/jobs", params={"run_id": run_id, "sort": "score"})
        .raise_for_status()
        .json(),
        "match": client.post("/jobs/match", json={"run_id": run_id, "resume_text": PROFILE})
        .raise_for_status()
        .json(),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="new directory for discovery.db and trace.json")
    args = parser.parse_args()
    output = args.output or Path(".automation/discovery-demo") / uuid4().hex
    try:
        output.mkdir(parents=True, exist_ok=False)
    except FileExistsError:
        parser.error(f"{output} already exists; choose a new directory")

    database = output / "discovery.db"
    settings = Settings(
        DATABASE_URL=f"sqlite+aiosqlite:///{database.resolve()}",
        ENABLE_WORKER=True,
        WORKER_POLL_INTERVAL_SECONDS=0.05,
        ENABLE_SCHEDULER=False,
        LLM_ENABLE_ENRICHMENT=False,
        PRIORITY_ALERT_WEBHOOK_ENABLED=False,
        MAX_JOBS_PER_SOURCE=3,
        HTTP_TIMEOUT_SECONDS=5,
    )
    # The adapter must go straight to loopback even on machines with an HTTP proxy.
    os.environ["no_proxy"] = os.environ["NO_PROXY"] = "127.0.0.1"
    handler = partial(SimpleHTTPRequestHandler, directory=str(BOARD.parent))
    with HTTPServer(("127.0.0.1", 0), handler) as board:
        thread = Thread(target=board.serve_forever, kwargs={"poll_interval": 0.05})
        thread.start()
        try:
            with TestClient(create_app(settings)) as client:
                trace = discover(client, f"http://127.0.0.1:{board.server_port}/{BOARD.name}")
        finally:
            board.shutdown()
            thread.join()

    trace_path = output / "trace.json"
    trace_path.write_text(json.dumps(trace, indent=2) + "\n", encoding="utf-8")
    print(f"Trace: {trace_path}\nDatabase: {database}")
    print("Events:", " → ".join(event["event_type"] for event in trace["events"]))
    if trace["run"]["status"] != "completed" or not trace["jobs"]:
        raise SystemExit(f"No completed shortlist; see {trace_path} for source/run errors")
    print(f"\nDiscovery: {QUERY}")
    for job in trace["jobs"]:
        decision = job["raw"]["agent_decision"]
        terms = ", ".join(decision["matched_query_terms"]) or "(none)"
        print(f"{job['score']:.4f}  {decision['priority_tier']:6}  {job['title']}  [{terms}]")
    print(f"\nSkill coverage: {PROFILE}")
    for job in trace["match"]["jobs"]:
        print(f"{job['match_score']:.4f}  {job['title']} — {job['explanation']}")


if __name__ == "__main__":
    main()
