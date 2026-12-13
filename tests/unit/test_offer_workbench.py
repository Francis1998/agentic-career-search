"""Unit and HTTP API tests for the Multi-Year Offer Comparison Workbench."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from autoapply_agent.main import create_app
from autoapply_agent.schemas.offers import OfferCompareRequest
from autoapply_agent.services.offer_workbench import (
    evaluate_and_compare_offers,
    render_offers_csv,
    render_offers_markdown,
)


def _sample_payload() -> dict[str, object]:
    return {
        "baseline_offer_id": "current-hybrid",
        "use_col_adjustment": True,
        "offers": [
            {
                "offer_id": "remote-ai",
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
                "offer_id": "bigtech-backloaded",
                "company": "=HyperScale Corp",
                "role": "Principal Infrastructure Engineer",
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
                "offer_id": "current-hybrid",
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


def test_offer_comparison_computes_4yr_vesting_col_deltas_and_risk_flags() -> None:
    req = OfferCompareRequest.model_validate(_sample_payload())
    res = evaluate_and_compare_offers(req)

    assert res.currency == "USD"
    assert res.leader_offer_id == "remote-ai"
    by_id = {item.offer_id: item for item in res.ranked_offers}

    remote = by_id["remote-ai"]
    # Y1: 220k base + 33k bonus + 25k signing + 80k equity + 18k benefits = 376,000
    assert remote.year1_tc == pytest.approx(376000.0)
    # 4yr avg: (376k + 351k*3)/4 = 357,250
    assert remote.annualized_4yr_tc == pytest.approx(357250.0)
    assert remote.col_adjusted_4yr_tc == pytest.approx(357250.0)
    assert remote.delta_vs_baseline_4yr is not None and remote.delta_vs_baseline_4yr > 0

    backloaded = by_id["bigtech-backloaded"]
    # Y1 equity = 5% of 500k = 25k; Y3/Y4 equity = 40% = 200k
    assert backloaded.yearly[0].equity == pytest.approx(25000.0)
    assert backloaded.yearly[2].equity == pytest.approx(200000.0)
    assert any(flag.startswith("back_loaded_vesting") for flag in backloaded.risk_flags)
    assert any(flag.startswith("urgent_deadline") for flag in backloaded.risk_flags)
    assert any(flag.startswith("high_signing_bonus") for flag in backloaded.risk_flags)


def test_offer_validation_rejects_bad_vesting_and_mixed_currencies() -> None:
    bad = _sample_payload()
    offers = list(bad["offers"])  # type: ignore[arg-type]
    offers[0] = {**offers[0], "vesting_schedule": [25, 25, 25, 10]}
    with pytest.raises(ValueError, match="sum to 100%"):
        OfferCompareRequest.model_validate({**bad, "offers": offers})

    mixed = _sample_payload()
    offers_m = list(mixed["offers"])  # type: ignore[arg-type]
    offers_m[1] = {**offers_m[1], "currency": "EUR"}
    with pytest.raises(ValueError, match="share one currency"):
        OfferCompareRequest.model_validate({**mixed, "offers": offers_m})


def test_offers_compare_http_endpoint_json_markdown_and_safe_csv() -> None:
    app = create_app()
    client = TestClient(app)
    payload = _sample_payload()

    json_resp = client.post("/offers/compare", json=payload)
    assert json_resp.status_code == 200, json_resp.text
    assert json_resp.json()["leader_offer_id"] == "remote-ai"

    md_resp = client.post("/offers/compare?format=markdown", json=payload)
    assert md_resp.status_code == 200
    assert "# Side-by-Side Offer Comparison" in md_resp.text
    assert "Northstar AI" in md_resp.text

    csv_resp = client.post("/offers/compare?format=csv", json=payload)
    assert csv_resp.status_code == 200
    # OWASP CSV formula injection neutralized for "=HyperScale Corp"
    assert '"\'=HyperScale Corp"' in csv_resp.text

    # Direct renderer checks
    parsed = evaluate_and_compare_offers(OfferCompareRequest.model_validate(payload))
    assert "Advisory comparison only" in render_offers_markdown(parsed)
    assert "col_adjusted_4yr_tc" in render_offers_csv(parsed)
