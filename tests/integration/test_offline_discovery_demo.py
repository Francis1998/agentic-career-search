"""The portfolio demo must discover the fixture, not manufacture a scored shortlist."""

import json
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "demo_discovery.py"


def test_demo_discovers_distinct_jobs_and_explains_both_rankings(tmp_path: Path) -> None:
    output = tmp_path / "review"
    subprocess.run(
        [sys.executable, str(SCRIPT), "--output", str(output)],
        cwd=tmp_path,
        check=True,
        timeout=45,
    )
    trace = json.loads((output / "trace.json").read_text(encoding="utf-8"))
    assert (trace["queued"]["status"], trace["run"]["status"]) == ("queued", "completed")
    jobs = trace["jobs"]
    assert [job["title"] for job in jobs] == [
        "Python Backend Engineer",
        "Platform Engineer (Kubernetes)",
        "Payroll Analyst (Excel)",
    ]
    events = trace["events"]
    assert [event["event_type"] for event in events] == [
        "run.created",
        "run.started",
        "source.started",
        "agent.decision",
        "agent.decision",
        "agent.decision",
        "source.completed",
        "run.completed",
    ]
    assert [event["sequence"] for event in events] == list(range(1, len(events) + 1))
    decisions = {event["payload"]["url"]: event["payload"] for event in events[3:6]}
    winner = jobs[0]
    assert decisions[winner["url"]]["score"] == winner["score"]
    assert winner["raw"]["agent_decision"]["matched_query_terms"] == [
        "backend",
        "engineer",
        "python",
        "remote",
    ]
    first_match = trace["match"]["jobs"][0]
    assert first_match["title"] == "Platform Engineer (Kubernetes)"
    assert first_match["match_score"] == 1
    assert "kubernetes" in first_match["matched_skills"]
