"""Read-only endpoints for the AYVID MCP connector (``integrations/mcp_server``).

Mounted at ``/api/v1/connector``. GET only: nothing here creates a session,
a thesis or an order, and nothing can reach the execution engine. Same
``X-API-Key`` check as the research routes.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from backend.api.v1.endpoints.research_routes import get_actor, get_store
from backend.core.security import verify_api_key
from backend.services import connector_service as svc
from backend.services.research_store import Actor, ResearchStore
from backend.services.research_xbrl import ensure_fundamentals
from shared.config import settings

router = APIRouter(dependencies=[Depends(verify_api_key)])

RATE_PER_MIN = max(1, settings.RESEARCH_QUERY_RATE_PER_MIN * 3)


def _limit(store: ResearchStore, actor: Actor) -> None:
    if not store.rate_limit_hit(f"connector:{actor.workspace_id}", RATE_PER_MIN):
        raise HTTPException(
            429, f"Rate limit: {RATE_PER_MIN} connector requests/minute per workspace",
            headers={"Retry-After": "60"},
        )


def _call(fn: Any, *args: Any, **kwargs: Any) -> dict[str, Any]:
    try:
        return fn(*args, **kwargs)
    except svc.ConnectorNotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except svc.ConnectorError as exc:
        raise HTTPException(422, str(exc)) from exc


@lru_cache(maxsize=1)
def _analog_candidates() -> list[dict[str, Any]]:
    return svc.analog_candidates(svc.load_catalog_scenarios(), svc.load_live_cases())


@router.get("/exposure")
def exposure(
    ticker: str = Query(min_length=1, max_length=15),
    shock: str | None = Query(default=None, max_length=500),
    max_hops: int = Query(2, ge=1, le=svc.MAX_HOPS),
    limit: int = Query(svc.MAX_COMPANIES, ge=1, le=svc.MAX_COMPANIES),
    store: ResearchStore = Depends(get_store),
    actor: Actor = Depends(get_actor),
) -> dict[str, Any]:
    """Companies a shock at ``ticker`` reaches through the supply-chain graph, each link cited."""
    _limit(store, actor)
    return _call(svc.trace_exposure, store, ticker, shock=shock, max_hops=max_hops, limit=limit)


@router.get("/metric")
def metric(
    ticker: str = Query(min_length=1, max_length=15),
    metric: str = Query(min_length=1, max_length=64),
    period: str | None = Query(default=None, max_length=32),
    store: ResearchStore = Depends(get_store),
    actor: Actor = Depends(get_actor),
) -> dict[str, Any]:
    """One figure with unit, period, formula and the XBRL facts (with accession) behind it.

    Like ``GET /companies/{id}``, this tops up the SEC XBRL cache when it is older than
    ``RESEARCH_XBRL_TTL_HOURS`` and live EDGAR is enabled; a failed fetch leaves the
    stored values in place and is reported under ``fundamentals``.
    """
    _limit(store, actor)
    fundamentals = None
    inst = svc.find_instrument(store, ticker.strip().upper())
    if inst is not None and settings.RESEARCH_LIVE_EDGAR:
        fundamentals = ensure_fundamentals(store, inst)
    out = _call(svc.get_metric, store, ticker, metric, period)
    return {**out, "fundamentals": fundamentals}


@router.get("/analogs")
def analogs(
    q: str = Query(min_length=3, max_length=2000),
    limit: int = Query(5, ge=1, le=20),
    store: ResearchStore = Depends(get_store),
    actor: Actor = Depends(get_actor),
) -> dict[str, Any]:
    """Past shocks similar to ``q``: date, center, type and source only (no outcomes)."""
    _limit(store, actor)
    return _call(svc.find_analogs, q, _analog_candidates(), limit=limit)
