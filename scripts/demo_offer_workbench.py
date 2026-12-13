"""Run a live Offer Comparison Workbench demo and render ``assets/demo/offer-workbench.gif``."""

from __future__ import annotations

import sys
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from generate_demo_gif import TranscriptDeck, _render_transcript_gif  # noqa: E402

from autoapply_agent.main import create_app  # noqa: E402


def run_demo() -> list[str]:
    """Execute POST /offers/compare against the real FastAPI app and return transcript lines."""
    client = TestClient(create_app())
    payload = {
        "baseline_offer_id": "meridian-hybrid",
        "use_col_adjustment": True,
        "offers": [
            {
                "offer_id": "northstar-remote",
                "company": "Northstar AI",
                "role": "Staff ML Platform Engineer",
                "base_salary": 220000,
                "annual_bonus_percent": 15,
                "signing_bonus": 25000,
                "equity_total_grant": 320000,
                "vesting_schedule": [25, 25, 25, 25],
                "benefits_annual": 18000,
                "pto_days": 25,
                "work_mode": "remote",
                "location": "Remote (US)",
                "cost_of_living_index": 100.0,
                "deadline_days": 10,
            },
            {
                "offer_id": "hyperscale-onsite",
                "company": "HyperScale Corp",
                "role": "Principal Infra Engineer",
                "base_salary": 210000,
                "annual_bonus_percent": 10,
                "signing_bonus": 40000,
                "equity_total_grant": 500000,
                "vesting_schedule": [5, 15, 40, 40],
                "benefits_annual": 15000,
                "pto_days": 15,
                "work_mode": "onsite",
                "location": "San Francisco, CA",
                "cost_of_living_index": 160.0,
                "deadline_days": 3,
            },
            {
                "offer_id": "meridian-hybrid",
                "company": "Meridian Cloud",
                "role": "Senior Staff Engineer",
                "base_salary": 205000,
                "annual_bonus_amount": 25000,
                "signing_bonus": 0,
                "equity_total_grant": 240000,
                "vesting_schedule": [25, 25, 25, 25],
                "benefits_annual": 15000,
                "pto_days": 20,
                "work_mode": "hybrid",
                "location": "Austin, TX",
                "cost_of_living_index": 108.0,
            },
        ],
    }

    resp = client.post("/offers/compare", json=payload)
    assert resp.status_code == 200
    data = resp.json()
    md = client.post("/offers/compare?format=markdown", json=payload).text

    lines = [
        "$ curl -s -X POST localhost:8000/offers/compare -d @offers.json | jq",
        (
            f"HTTP 200 | leader={data['leader_offer_id']} "
            f"| currency={data['currency']} | col_adjusted={data['use_col_adjustment']}"
        ),
        "$ # Ranked 4-year total comp (vesting-weighted, COL-adjusted, risk flags):",
    ]
    for item in data["ranked_offers"]:
        flags = ", ".join(item["risk_flags"]) or "none"
        lines.append(
            f"  #{item['rank']} {item['company']:16s} | Y1=${item['year1_tc']:,.0f} "
            f"| 4yr=${item['annualized_4yr_tc']:,.0f} | COL=${item['col_adjusted_4yr_tc']:,.0f} "
            f"| score={item['composite_score']:.1f}"
        )
        lines.append(f"     mode={item['work_mode']} pto={item['pto_days']}d | flags={flags}")
    lines.append(
        "$ curl -s -X POST 'localhost:8000/offers/compare?format=markdown' -d @offers.json"
    )
    lines.extend(md.splitlines()[:9])
    return lines


def main() -> int:
    transcript = run_demo()
    for line in transcript:
        print(line)
    txt_path = ROOT / "assets" / "demo" / "offer-workbench.txt"
    gif_path = ROOT / "assets" / "demo" / "offer-workbench.gif"
    txt_path.parent.mkdir(parents=True, exist_ok=True)
    txt_path.write_text("\n".join(transcript) + "\n", encoding="utf-8")
    deck = TranscriptDeck(
        output_filename="offer-workbench.gif",
        transcript=Path("assets/demo/offer-workbench.txt"),
        title="agentic-career-search: POST /offers/compare (4-Year Vesting & COL Offer Workbench)",
        columns=112,
        rows=24,
    )
    _render_transcript_gif(deck, gif_path)
    print(f"Saved {gif_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
