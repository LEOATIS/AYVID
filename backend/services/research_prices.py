"""Live daily prices for the research workspace.

The repo's ``data_store/ohlcv/*.jsonl`` files are a frozen snapshot (they also
feed the backtests, so we never rewrite them). This module tops each listing up
with recent daily bars from Yahoo Finance, stores them in ``price_bars``, and
recomputes the market metrics (close, 90-day return, volatility, drawdown,
Hurst) so every price the UI shows is current. Failures never raise: the
listing keeps its last good bars and is labelled stale by the normal freshness
rule.

Splits. The local JSONL closes are raw (unadjusted). Yahoo's ``Close`` is
split-adjusted as of the day it is fetched. Mixing the two around a split
(NVDA 10:1 in June 2024, AVGO 10:1 in July 2024) produces a fake 90% crash
that wrecks the return, volatility, drawdown and Hurst figures. So split
events from Yahoo's actions data are stored in ``price_splits`` and every bar
is back-adjusted on read by the product of the split ratios after its
``basis_day`` (``split_adjust``). Stored closes keep the basis they arrived in.
Dividends are not adjusted: the metrics are price returns.
"""

from __future__ import annotations

import math
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from backend.services.research_seed import OHLCV_DIR, _market_rows, read_bars
from backend.services.research_store import MARKET_PROVIDERS, ResearchStore, utcnow
from shared.logger import get_logger

log = get_logger("research.prices")

PROVIDER = MARKET_PROVIDERS[1]
REFRESH_TTL_SEC = 15 * 60  # one Yahoo hit per listing per 15 min, tops
BACKFILL_DAYS = 10  # overlap so revised recent closes replace stale ones
FIRST_FETCH_DAYS = 400  # no local file yet: enough history for 90-day stats
BATCH = 40  # symbols per yf.download call

# symbol → [(day, close, volume)]; injectable so tests never touch the network
Bars = list[tuple[str, float, float | None]]
Splits = list[tuple[str, float]]  # (day the split takes effect, ratio new/old shares)


@dataclass
class SymbolPrices:
    """One symbol's fetch result: closes split-adjusted through ``basis_day``,
    plus every split Yahoo reported inside the fetched window."""

    bars: Bars
    splits: Splits = field(default_factory=list)
    basis_day: str | None = None


# A fetch may return plain ``Bars`` (treated as raw closes with no split
# information) or ``SymbolPrices``.
Fetch = Callable[[list[str], date], dict[str, "Bars | SymbolPrices"]]

# Ratios this close to 1 are data noise, not splits.
_SPLIT_EPS = 1e-6

_lock = threading.Lock()


def _frame_rows(frame: Any) -> Bars:
    rows: Bars = []
    for ts, row in frame.iterrows():
        close = float(row["Close"])
        if math.isfinite(close) and close > 0:
            vol = float(row["Volume"]) if "Volume" in row else math.nan
            rows.append((ts.date().isoformat(), close, vol if math.isfinite(vol) else None))
    return rows


def _frame_splits(frame: Any) -> Splits:
    if "Stock Splits" not in frame:
        return []
    out: Splits = []
    for ts, ratio in frame["Stock Splits"].items():
        r = float(ratio)
        if math.isfinite(r) and r > 0 and abs(r - 1.0) > _SPLIT_EPS:
            out.append((ts.date().isoformat(), r))
    return out


def adjust_window(rows: Bars, splits: Splits) -> Bars:
    """Make one fetched window split-adjusted through its last day.

    Yahoo's ``Close`` is normally already split-adjusted. If a window
    comes back raw (the close drops by roughly the split ratio across the
    split day), back-adjust the rows before the split here so every
    window we store has the same basis.
    """
    out = list(rows)
    for split_day, ratio in sorted(splits):
        before = [i for i, r in enumerate(out) if r[0] < split_day]
        after = [i for i, r in enumerate(out) if r[0] >= split_day]
        if not before or not after:
            continue
        jump = out[before[-1]][1] / out[after[0]][1]
        if jump <= 0 or not math.isfinite(jump):
            continue
        # Closer (in log space) to the split ratio than to "no change": raw.
        if abs(math.log(jump) - math.log(ratio)) < abs(math.log(jump)):
            for i in before:
                d, c, v = out[i]
                out[i] = (d, c / ratio, v * ratio if v is not None else None)
    return out


def yahoo_fetch(symbols: list[str], start: date) -> dict[str, SymbolPrices]:
    import yfinance as yf

    out: dict[str, SymbolPrices] = {}
    fetched_on = date.today().isoformat()
    for i in range(0, len(symbols), BATCH):
        chunk = symbols[i : i + BATCH]
        try:
            # auto_adjust=False keeps dividends out of the closes (price
            # returns); splits come from the actions columns.
            df = yf.download(chunk, start=start.isoformat(), auto_adjust=False, actions=True,
                             progress=False, group_by="ticker", threads=True)
        except Exception as exc:  # yfinance raises many types; one bad batch must not stop the rest
            log.warning("yahoo batch failed (%d symbols): %s", len(chunk), exc)
            continue
        for sym in chunk:
            try:
                frame = df[sym]
                rows = _frame_rows(frame)
                # Some venues (HK, KRX) publish today's row with no close until settlement:
                # fill it from the live last trade so the price is current, not yesterday's.
                last_day = frame.index[-1].date().isoformat() if len(frame) else None
                if last_day and (not rows or rows[-1][0] != last_day) and math.isfinite(float(frame["Open"].iloc[-1])):
                    live = float(yf.Ticker(sym).fast_info.last_price)
                    if math.isfinite(live) and live > 0:
                        rows.append((last_day, live, None))
                splits = _frame_splits(frame)
                out[sym] = SymbolPrices(bars=adjust_window(rows, splits), splits=splits,
                                        basis_day=max(fetched_on, rows[-1][0]) if rows else fetched_on)
            except Exception:  # yfinance raises many types per symbol; skip that symbol only
                continue
    return out


def split_adjust(bars: list[dict[str, Any]], splits: Splits) -> list[dict[str, Any]]:
    """Back-adjust closes (and volumes) for splits after each bar's basis.

    A bar dated ``d`` whose close is already adjusted through
    ``basis_day`` (default: ``d`` itself, i.e. raw) is divided by every
    split ratio dated after ``max(d, basis_day)``. The result is one
    consistent series on today's share basis.
    """
    events = sorted((d, r) for d, r in splits if r > 0 and abs(r - 1.0) > _SPLIT_EPS)
    out = []
    for b in bars:
        day = b["timestamp"][:10]
        basis = max(day, b.get("basis_day") or day)
        factor = 1.0
        for split_day, ratio in events:
            if split_day > basis:
                factor *= ratio
        vol = b.get("volume")
        out.append({
            "timestamp": b["timestamp"],
            "close": b["close"] / factor,
            "volume": vol * factor if vol is not None and factor != 1.0 else vol,
        })
    return out


def stored_splits(store: ResearchStore, instrument_id: str) -> Splits:
    return [(r["day"], r["ratio"]) for r in store.query(
        "SELECT day, ratio FROM price_splits WHERE instrument_id = ? ORDER BY day", (instrument_id,))]


def merged_bars(store: ResearchStore, inst: dict[str, Any]) -> list[dict[str, Any]]:
    """Local snapshot + live bars, one per day, live wins on overlap,
    split-adjusted to today's share basis.

    The local JSONL files hold duplicate days (vendor re-pulls); ``read_bars``
    keeps one row per day and the dict below keeps one per day across sources,
    so duplicates never reach the metrics.
    """
    by_day: dict[str, dict[str, Any]] = {}
    path = OHLCV_DIR / f"{inst['local_symbol']}.jsonl"
    if path.exists():
        for b in read_bars(path)[0]:
            day = b["timestamp"][:10]
            # Local closes are raw: basis is the bar's own day.
            by_day[day] = {"timestamp": day, "close": b["close"], "volume": b.get("volume"), "basis_day": day}
    for r in store.query("SELECT day, close, volume, basis_day FROM price_bars WHERE instrument_id = ?",
                         (inst["instrument_id"],)):
        by_day[r["day"]] = {"timestamp": r["day"], "close": r["close"], "volume": r["volume"],
                            "basis_day": r["basis_day"] or r["day"]}
    ordered = [by_day[d] for d in sorted(by_day)]
    return split_adjust(ordered, stored_splits(store, inst["instrument_id"]))


def _due(store: ResearchStore, insts: list[dict[str, Any]], now: float) -> list[dict[str, Any]]:
    checked = {r["instrument_id"]: r["checked_at"] for r in store.query("SELECT * FROM price_refresh")}
    return [i for i in insts if now - checked.get(i["instrument_id"], 0) >= REFRESH_TTL_SEC]


def _normalise(value: Bars | SymbolPrices | None) -> SymbolPrices:
    if value is None:
        return SymbolPrices(bars=[])
    if isinstance(value, SymbolPrices):
        return value
    return SymbolPrices(bars=list(value))


def _apply(store: ResearchStore, inst: dict[str, Any], fetched: Bars | SymbolPrices) -> None:
    iid, local = inst["instrument_id"], inst["local_symbol"]
    got = _normalise(fetched)
    store.insert_many("price_splits", [{"instrument_id": iid, "day": d, "ratio": r} for d, r in got.splits])
    store.insert_many("price_bars", [
        {"instrument_id": iid, "day": d, "close": c, "volume": v, "basis_day": got.basis_day}
        for d, c, v in got.bars
    ])
    bars = merged_bars(store, inst)
    source_id = f"SRC-OHLCV-{local}"
    rows = [{**r, "provider": PROVIDER} for r in _market_rows(iid, local, bars, inst["currency"], source_id)]
    first, last = bars[0]["timestamp"], bars[-1]["timestamp"]
    with store.connect() as conn:
        conn.execute("UPDATE instruments SET last_bar = ?, first_bar = ? WHERE instrument_id = ?", (last, first, iid))
        conn.execute(
            "UPDATE source_documents SET provider = ?, title = ?, published_at = ?, retrieved_at = ?, "
            "locator = ?, excerpt = ? WHERE source_id = ?",
            (PROVIDER, f"{local} daily close ({first} → {last})", last, utcnow(), f"{len(bars)} daily bars",
             f"{len(bars)} daily bars from {first} to {last}. Last close {bars[-1]['close']:.2f} "
             f"{inst['currency']} on {last} (Yahoo Finance; history split-adjusted, not dividend-adjusted; "
             "the latest session may still be trading).",
             source_id),
        )
    store.insert_many("financial_observations", rows)


def _record_coverage(store: ResearchStore, instrument_id: str, start: date) -> None:
    """Remember the earliest day whose splits we have fetched (never moves later)."""
    with store.connect() as conn:
        conn.execute(
            "INSERT INTO price_split_coverage (instrument_id, covered_from) VALUES (?, ?) "
            "ON CONFLICT(instrument_id) DO UPDATE SET covered_from = MIN(covered_from, excluded.covered_from)",
            (instrument_id, start.isoformat()),
        )


def _fetch_start(store: ResearchStore, due: list[dict[str, Any]]) -> date:
    """Earliest day the next fetch must cover.

    Normally the last bar minus a short overlap. A listing whose split
    history has never been fetched (new listing, or first run after the
    split tables were added) goes back to its first bar so a split inside
    the frozen local snapshot is seen too.
    """
    covered = {r["instrument_id"]: r["covered_from"] for r in store.query("SELECT * FROM price_split_coverage")}
    starts: list[date] = []
    for inst in due:
        first, last = inst.get("first_bar"), inst.get("last_bar")
        cov = covered.get(inst["instrument_id"])
        if not last:
            starts.append(date.today() - timedelta(days=FIRST_FETCH_DAYS))
        elif first and (cov is None or cov > first[:10]):
            starts.append(date.fromisoformat(first[:10]))
        else:
            starts.append(date.fromisoformat(last[:10]) - timedelta(days=BACKFILL_DAYS))
    return min(starts)


def refresh_prices(store: ResearchStore, insts: Iterable[dict[str, Any]], *, fetch: Fetch = yahoo_fetch,
                   force: bool = False) -> dict[str, int]:
    """Top up due listings. Returns counts; never raises."""
    listed = [i for i in insts if i.get("local_symbol")]
    with _lock:  # one refresher at a time; a concurrent page load waits, then sees fresh rows
        now = time.time()
        due = listed if force else _due(store, listed, now)
        if not due:
            return {"due": 0, "updated": 0, "failed": 0}
        start = _fetch_start(store, due)
        try:
            data = fetch([i["local_symbol"] for i in due], start)
        except Exception as exc:
            log.warning("price refresh failed: %s", exc)
            data = {}
        updated = 0
        for inst in due:
            got = _normalise(data.get(inst["local_symbol"]))
            if not got.bars:
                continue
            try:
                _apply(store, inst, got)
                _record_coverage(store, inst["instrument_id"], start)
                updated += 1
            except Exception as exc:  # a bad listing must not block the others
                log.warning("price apply failed for %s: %s", inst["instrument_id"], exc)
        store.insert_many("price_refresh", [{"instrument_id": i["instrument_id"], "checked_at": now} for i in due])
    log.info("price refresh: %d due, %d updated", len(due), updated)
    return {"due": len(due), "updated": updated, "failed": len(due) - updated}


def start_background_refresh(get_store: Callable[[], ResearchStore],
                             interval_sec: float = REFRESH_TTL_SEC) -> threading.Thread:
    """Daemon thread: refresh every listing now, then every ``interval_sec``."""

    def loop() -> None:
        while True:
            try:
                store = get_store()
                refresh_prices(store, store.list_instruments())
            except Exception as exc:
                log.warning("background price refresh error: %s", exc)
            time.sleep(interval_sec)

    thread = threading.Thread(target=loop, name="research-price-refresh", daemon=True)
    thread.start()
    return thread
