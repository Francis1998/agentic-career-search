"""HTTP API for the Multi-Year Offer Evaluation & Total Compensation Comparison Workbench."""

from __future__ import annotations

from fastapi import APIRouter, Response

from autoapply_agent.schemas.offers import (
    OfferCompareRequest,
    OfferCompareResponse,
    OfferExportFormat,
)
from autoapply_agent.services.offer_workbench import (
    evaluate_and_compare_offers,
    render_offers_csv,
    render_offers_markdown,
)

router = APIRouter(prefix="/offers", tags=["Offer Comparison Workbench"])


@router.post("/compare", response_model=OfferCompareResponse)
def compare_offers(
    payload: OfferCompareRequest,
    format: OfferExportFormat = "json",
) -> Response:
    """Compare 2-20 competing job offers across 4-year vesting, COL, cash, PTO, and work mode."""
    result = evaluate_and_compare_offers(payload)
    if format == "markdown":
        return Response(
            content=render_offers_markdown(result),
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="offer-comparison.md"'},
        )
    if format == "csv":
        return Response(
            content=render_offers_csv(result),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="offer-comparison.csv"'},
        )
    return Response(
        content=result.model_dump_json(),
        media_type="application/json",
    )
