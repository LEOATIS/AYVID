"""Read-side glue: the research store, instruments, daily bars and exposed companies.

Every heavy import (settings, seeding, the price module, the live-case exposure map)
is lazy so the forecast maths and the alert engine import with the standard library
alone, and tests inject their own ``bars_fn`` / ``exposure_fn``.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from backend.services.research_store import NotFoundError, ResearchStore

# (store, instrument row) -> [{"timestamp": "YYYY-MM-DD", "close": float, "volume": float | None}]
BarsFn = Callable[[ResearchStore, dict[str, Any]], list[dict[str, Any]]]
# (store, instrument row) -> [{"ticker", "role", "instrument_id" | None}]
ExposureFn = Callable[[ResearchStore, dict[str, Any]], list[dict[str, Any]]]


def open_store(seed: bool = True) -> ResearchStore:
    """The research database the API uses (same path rules as ``research_routes.get_store``)."""
    from backend.services.research_seed import REPO_ROOT, seed_research_db
    from shared.config import settings

    path = Path(settings.RESEARCH_DB_PATH)
    store = ResearchStore(path if path.is_absolute() else REPO_ROOT / path)
    if seed:
        seed_research_db(store)
    return store


def resolve_instrument(store: ResearchStore, ticker: str) -> dict[str, Any]:
    """Instrument id (``US:NASDAQ:NVDA``) or a symbol (``NVDA``, ``INFY.NS``) → one listing.

    A bare symbol listed on several venues with prices (``INFY``) is ambiguous: raise
    ``ValueError`` naming the ids rather than guess which listing the user meant.
    """
    ticker = (ticker or "").strip()
    if not ticker:
        raise ValueError("ticker is required")
    try:
        return store.get_instrument(ticker)
    except NotFoundError:
        pass
    rows = [r for r in store.instruments_by_symbol(ticker) if r.get("local_symbol")]
    exact = [r for r in rows if r["local_symbol"] == ticker]
    if len(exact) == 1:
        return exact[0]
    if len(rows) == 1:
        return rows[0]
    if not rows:
        raise NotFoundError(f"no priced listing for {ticker}")
    ids = ", ".join(r["instrument_id"] for r in rows)
    raise ValueError(f"{ticker} is listed on several venues ({ids}); pass the instrument_id")


def default_bars(store: ResearchStore, inst: dict[str, Any]) -> list[dict[str, Any]]:
    """Daily bars through the research price module's public reader (snapshot + live)."""
    if not inst.get("local_symbol"):
        return []
    from backend.services.research_prices import merged_bars

    return merged_bars(store, inst)


def default_exposures(store: ResearchStore, inst: dict[str, Any]) -> list[dict[str, Any]]:
    """Exposed companies of ``inst``: research-graph edges first, then the curated map.

    Uses ``live_case.exposure_for`` — the same "who does this shock reach first" rule
    the home page's live case uses — and maps each ticker back to a priced listing.
    """
    from backend.services.live_case import exposure_for, load_config

    sym = inst.get("local_symbol") or inst["symbol"]
    try:
        config = load_config()
    except (OSError, ValueError):
        config = {}
    out: list[dict[str, Any]] = []
    for peer in exposure_for(sym, config, store.edges_touching([sym])):
        try:
            iid = resolve_instrument(store, peer["ticker"])["instrument_id"]
        except (NotFoundError, ValueError):
            iid = None
        out.append({"ticker": peer["ticker"], "role": peer["role"], "instrument_id": iid})
    return out
