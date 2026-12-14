"""Fill the realized-return columns of the draft ShockBench file.

Reads ``shockbench_v0_draft.jsonl`` (written by build_shockbench.py), fetches
split- and dividend-adjusted daily closes for every center and exposure ticker
plus SPY, and writes the same file back with ``ret_{k}d`` and ``abn_ret_{k}d``
filled, following the README:

- ``P0`` is the adjusted close of the last trading day strictly before
  ``event_date``;
- ``ret_{k}d = P_k / P0 - 1`` for the k-th trading day on or after the event;
- ``abn_ret_{k}d = ret_{k}d - SPY ret_{k}d`` over the same dates;
- missing history stays null, never 0.

Every ticker in the file is a US listing (ADRs included), so SPY is the
benchmark for all of them. Needs network access to Yahoo Finance; it runs in
the research-data-refresh workflow, not in the sandbox.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from collections.abc import Callable, Iterable
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = HERE.parent / "data"
DRAFT_PATH = DATA / "shockbench_v0_draft.jsonl"
MANIFEST_PATH = DATA / "manifest.json"
RETURN_WINDOWS = (1, 5, 20, 60)
BENCHMARK = "SPY"
PRICE_SOURCE = "yfinance auto_adjust=True (split- and dividend-adjusted closes)"

Closes = list[tuple[dt.date, float]]


def returns_from_closes(closes: Closes, event_date: dt.date,
                        windows: Iterable[int] = RETURN_WINDOWS) -> dict[int, tuple[dt.date, float] | None]:
    """Map each window k to (date of P_k, P_k / P0 - 1), or None if history is missing.

    ``closes`` must be sorted by date. P0 is the last close strictly before the
    event; P_k is the k-th close on or after the event date (P_1 is the event
    day's own close when the event falls on a trading day).
    """
    before = [c for c in closes if c[0] < event_date]
    after = [c for c in closes if c[0] >= event_date]
    out: dict[int, tuple[dt.date, float] | None] = {}
    if not before or before[-1][1] <= 0:
        return {k: None for k in windows}
    p0 = before[-1][1]
    for k in windows:
        if len(after) >= k:
            d, pk = after[k - 1]
            out[k] = (d, pk / p0 - 1.0)
        else:
            out[k] = None
    return out


def _bench_return(bench: Closes, event_date: dt.date, end_date: dt.date) -> float | None:
    """Benchmark return from its P0 to its close on ``end_date`` (same dates as the stock)."""
    before = [c for c in bench if c[0] < event_date]
    on_day = [c for c in bench if c[0] == end_date]
    if not before or not on_day or before[-1][1] <= 0:
        return None
    return on_day[0][1] / before[-1][1] - 1.0


def fill_row(cols: dict, closes: Closes | None, bench: Closes | None, event_date: dt.date) -> int:
    """Fill one row's return columns in place. Returns how many columns got a value."""
    filled = 0
    rets = returns_from_closes(closes or [], event_date)
    for k in RETURN_WINDOWS:
        got = rets.get(k)
        cols[f"ret_{k}d"] = None
        cols[f"abn_ret_{k}d"] = None
        if got is None:
            continue
        end_date, r = got
        cols[f"ret_{k}d"] = round(r, 6)
        filled += 1
        b = _bench_return(bench or [], event_date, end_date)
        if b is not None:
            cols[f"abn_ret_{k}d"] = round(r - b, 6)
            filled += 1
    return filled


def fetch_closes_yf(symbol: str, start: dt.date, end: dt.date) -> Closes | None:
    try:
        import yfinance as yf
    except ImportError as exc:  # pragma: no cover - only in the workflow
        raise SystemExit("yfinance is required: pip install yfinance") from exc
    try:
        df = yf.Ticker(symbol).history(start=start.isoformat(), end=end.isoformat(),
                                       interval="1d", auto_adjust=True)
    except Exception as exc:  # noqa: BLE001 - a missing ticker is data, not a crash
        print(f"no prices for {symbol}: {exc}", file=sys.stderr)
        return None
    if df is None or df.empty or "Close" not in df:
        return None
    out: Closes = []
    for idx, close in df["Close"].items():
        if close == close and close > 0:  # skip NaN
            out.append((idx.date(), float(close)))
    return out or None


def fill_events(events: list[dict], fetch: Callable[[str, dt.date, dt.date], Closes | None]) -> dict:
    stats = {"tickers_requested": 0, "tickers_without_prices": [], "cells_filled": 0}
    cache: dict[tuple[str, str], Closes | None] = {}

    def closes_for(sym: str, ev: dt.date) -> Closes | None:
        key = (sym, ev.isoformat())
        if key not in cache:
            stats["tickers_requested"] += 1
            cache[key] = fetch(sym, ev - dt.timedelta(days=14), ev + dt.timedelta(days=120))
            if cache[key] is None and sym != BENCHMARK:
                stats["tickers_without_prices"].append(f"{sym}@{ev.isoformat()}")
        return cache[key]

    for row in events:
        ev = dt.date.fromisoformat(row["event_date"])
        tickers = [c["ticker"] for c in row.get("center_returns", [])] + [x["ticker"] for x in row.get("exposures", [])]
        if not tickers:
            continue
        bench = closes_for(BENCHMARK, ev)
        for cols in list(row.get("center_returns", [])) + list(row.get("exposures", [])):
            stats["cells_filled"] += fill_row(cols, closes_for(cols["ticker"], ev), bench, ev)
    stats["tickers_without_prices"] = sorted(set(stats["tickers_without_prices"]))
    return stats


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Fill ShockBench return columns from adjusted closes.")
    ap.add_argument("--draft", type=Path, default=DRAFT_PATH)
    ap.add_argument("--manifest", type=Path, default=MANIFEST_PATH)
    args = ap.parse_args(argv)

    events = [json.loads(line) for line in args.draft.read_text(encoding="utf-8").splitlines() if line.strip()]
    stats = fill_events(events, fetch_closes_yf)
    with args.draft.open("w", encoding="utf-8") as fh:
        for row in events:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    manifest = json.loads(args.manifest.read_text(encoding="utf-8")) if args.manifest.exists() else {}
    manifest.update({
        "returns_filled": stats["cells_filled"] > 0,
        "price_source": PRICE_SOURCE,
        "benchmark": BENCHMARK,
        "tickers_without_prices": stats["tickers_without_prices"],
        "return_cells_filled": stats["cells_filled"],
    })
    args.manifest.write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(stats, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
