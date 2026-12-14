"""Read-only forecast bands and anomaly alerts for the research workspace.

Mounted at ``/api/v1`` next to the research routes and sharing their conventions:
API-key dependency, the same store, ``X-Workspace-ID`` / ``X-User-ID`` scoping via
``research_routes.get_actor``, and the same domain-error → HTTP mapping. Alerts are
written by ``python -m backend.services.forecast.run_daily``; nothing here writes.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from backend.api.v1.endpoints.research_routes import _errors, get_actor, get_store
from backend.api.v1.endpoints.research_schemas import ERROR_RESPONSES
from backend.core.security import verify_api_key
from backend.services.forecast.alerts import list_alerts
from backend.services.forecast.bands import MAX_HORIZON, expected_path
from backend.services.forecast.data import resolve_instrument
from backend.services.research_prices import refresh_prices
from backend.services.research_store import Actor, ResearchStore
from shared.config import settings

router = APIRouter(dependencies=[Depends(verify_api_key)], responses=ERROR_RESPONSES)

ALERT_DEFAULT_LOOKBACK_DAYS = 30


class BandPointOut(BaseModel):
    day: str
    step: int
    p05: float
    p25: float
    p50: float
    p75: float
    p95: float
    log_return: dict[str, float]


class ForecastModelOut(BaseModel):
    backend: str
    name: str
    version: str
    context_length: int


class ForecastOut(BaseModel):
    ticker: str
    instrument_id: str | None
    as_of: str
    last_close: float
    horizon_days: int
    basis: str
    quantiles: list[str]
    points: list[BandPointOut]
    model: ForecastModelOut
    generated_at: str
    notes: list[str]


class AlertOut(BaseModel):
    alert_id: str
    instrument_id: str
    ticker: str
    day: str
    kind: str
    direction: str | None
    severity: float
    realized: float | None
    band: dict[str, Any]
    detail: dict[str, Any]
    peers: list[dict[str, Any]]
    thesis_ids: list[str]
    touched_conditions: list[dict[str, Any]]
    model: dict[str, Any]
    created_at: str


@router.get("/research/forecast/{ticker}", response_model=ForecastOut)
@_errors
def forecast(
    ticker: str,
    horizon_days: int = Query(20, ge=1, le=MAX_HORIZON),
    as_of: date | None = Query(default=None, description="use only bars on or before this date"),
    store: ResearchStore = Depends(get_store),
) -> dict[str, Any]:
    if settings.RESEARCH_LIVE_PRICES and as_of is None:
        refresh_prices(store, [resolve_instrument(store, ticker)])
    return expected_path(ticker, horizon_days, as_of, store=store).to_dict()


@router.get("/research/alerts", response_model=list[AlertOut])
@_errors
def alerts(
    since: date | None = Query(default=None, description=f"first day to include (default: {ALERT_DEFAULT_LOOKBACK_DAYS} days ago)"),
    limit: int = Query(200, ge=1, le=1000),
    store: ResearchStore = Depends(get_store),
    actor: Actor = Depends(get_actor),
) -> list[dict[str, Any]]:
    start = since or (date.today() - timedelta(days=ALERT_DEFAULT_LOOKBACK_DAYS))
    return list_alerts(store, actor.workspace_id, start.isoformat(), limit)
