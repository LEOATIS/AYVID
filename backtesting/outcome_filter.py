"""Which trade-outcome rows may feed the calibration priors.

Standard library only, so ``scripts/rebuild_calibration.py`` can clean
``calibration/trade_outcomes.jsonl`` without numpy / pandas.

Five backtest tracks never priced a trade: each booked a fixed
percentage move in the predicted direction (FX, rates, commodity, ETF
and crypto tracks in ``backtesting/engine.py``). Their rows look like
evidence but are not, and they made up about two thirds of the log.
They must never reach ``priors.json``, which is read into the
supervisor LLM prompt.
"""

from __future__ import annotations

from typing import Any

# Strategy names written by the fixed-move tracks.
FABRICATED_STRATEGIES: frozenset[str] = frozenset(
    {
        "fx_macro_trend",
        "rates_macro",
        "commodity_supply_shock",
        "etf_supply_chain_expression",
        "crypto_momentum",
    }
)

# Instrument labels only those tracks emit.
FABRICATED_INSTRUMENTS: frozenset[str] = frozenset(
    {"FX", "RATE_FUTURE", "COMMODITY_FUTURE", "ETF", "CRYPTO"}
)

# Explicit markers a row may carry for where its prices came from.
_NO_PRICE_MARKERS: frozenset[str] = frozenset(
    {"", "none", "placeholder", "fixed_move", "synthetic", "fabricated"}
)


def drop_reason(row: dict[str, Any], *, strict: bool = False) -> str | None:
    """Why ``row`` must not feed the priors, or None if it may.

    ``strict=False`` (used by the priors rebuilder) only removes the
    fixed-move tracks. ``strict=True`` (used to clean the committed log)
    also removes any row that shows no real price source: no underlying
    symbol, or no entry or exit date to price it on. Any row may also
    carry an explicit ``price_source`` marker saying it was not priced.
    (An empty ``exit_reason`` alone is not disqualifying: real equity
    trades closed at the end of a scenario window carry none.)
    """
    if str(row.get("strategy") or "") in FABRICATED_STRATEGIES:
        return "fabricated_track"
    if str(row.get("instrument") or "").upper() in FABRICATED_INSTRUMENTS:
        return "fabricated_track"
    if "price_source" in row and str(row.get("price_source") or "").strip().lower() in _NO_PRICE_MARKERS:
        return "no_price_source"
    if strict:
        for key in ("underlying", "entry_date", "exit_date"):
            if not str(row.get(key) or "").strip():
                return "no_price_source"
    return None


# Fields that change between reruns of the same backtest but say nothing about
# the trade itself.
_RUN_ONLY_FIELDS = frozenset({"timestamp", "logged_at", "recorded_at", "run_id"})


def outcome_identity(row: dict[str, Any]) -> str:
    """A key that is equal for the same closed trade logged by two reruns.

    The log is append-only, so every rerun of the Shock Lab appended its
    trades again: the committed log held 6,969 rows for 1,783 distinct
    trades. Counting each copy inflated ``n`` and the t-stat the priors
    block on.
    """
    import json

    return json.dumps(
        {k: v for k, v in row.items() if k not in _RUN_ONLY_FIELDS},
        sort_keys=True,
        default=str,
    )


def dedupe_outcomes(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep the first copy of each trade, in log order."""
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for r in rows:
        key = outcome_identity(r)
        if key in seen:
            continue
        seen.add(key)
        out.append(r)
    return out


def is_real_outcome(row: dict[str, Any], *, strict: bool = False) -> bool:
    return drop_reason(row, strict=strict) is None


__all__ = [
    "dedupe_outcomes",
    "outcome_identity",
    "FABRICATED_INSTRUMENTS",
    "FABRICATED_STRATEGIES",
    "drop_reason",
    "is_real_outcome",
]
