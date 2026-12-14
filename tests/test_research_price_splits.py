"""Split adjustment for research prices: a 10:1 split must not read as a 90% crash."""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from backend.services import research_prices as rp
from backend.services.research_store import ResearchStore

RAW_10_FOR_1 = [  # raw (unadjusted) closes across a 10:1 split on 2024-06-10
    ("2024-06-05", 1000.0, 100.0),
    ("2024-06-06", 1010.0, 100.0),
    ("2024-06-07", 1005.0, 100.0),
    ("2024-06-10", 100.5, 1000.0),
    ("2024-06-11", 101.0, 1000.0),
]
SPLIT = [("2024-06-10", 10.0)]


def _bars(rows, basis=None):
    return [{"timestamp": d, "close": c, "volume": v, "basis_day": basis} for d, c, v in rows]


def _worst_daily_return(closes: list[float]) -> float:
    return min(b / a - 1 for a, b in zip(closes, closes[1:], strict=False))


def test_raw_series_is_back_adjusted():
    out = rp.split_adjust(_bars(RAW_10_FOR_1), SPLIT)
    closes = [b["close"] for b in out]
    assert closes == pytest.approx([100.0, 101.0, 100.5, 100.5, 101.0])
    assert [b["volume"] for b in out][:3] == pytest.approx([1000.0, 1000.0, 1000.0])
    assert _worst_daily_return(closes) > -0.01


def test_unadjusted_series_shows_the_fake_crash():
    """Guard that the fixture really is a split (and the adjustment matters)."""
    closes = [b["close"] for b in rp.split_adjust(_bars(RAW_10_FOR_1), [])]
    assert _worst_daily_return(closes) < -0.85


def test_already_adjusted_bars_are_not_adjusted_twice():
    adjusted = [(d, c / 10 if d < "2024-06-10" else c, v) for d, c, v in RAW_10_FOR_1]
    out = rp.split_adjust(_bars(adjusted, basis="2024-06-12"), SPLIT)
    assert [b["close"] for b in out] == pytest.approx([100.0, 101.0, 100.5, 100.5, 101.0])


def test_adjust_window_fixes_a_raw_yahoo_window_and_keeps_an_adjusted_one():
    fixed = rp.adjust_window(list(RAW_10_FOR_1), SPLIT)
    assert [c for _, c, _ in fixed] == pytest.approx([100.0, 101.0, 100.5, 100.5, 101.0])
    already = [(d, c / 10 if d < "2024-06-10" else c, v) for d, c, v in RAW_10_FOR_1]
    assert rp.adjust_window(already, SPLIT) == already


def test_split_adjust_ignores_noise_ratios():
    out = rp.split_adjust(_bars(RAW_10_FOR_1[:2]), [("2024-06-06", 1.0)])
    assert [b["close"] for b in out] == [1000.0, 1010.0]


# ── merge with the local JSONL snapshot ──────────────────────────────

INST = {
    "instrument_id": "US:TEST:SPLT",
    "local_symbol": "SPLT",
    "currency": "USD",
    "first_bar": "2024-06-03",
    "last_bar": "2024-06-07",
}


@pytest.fixture
def split_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ResearchStore:
    ohlcv = tmp_path / "ohlcv"
    ohlcv.mkdir()
    lines = []
    raw = [("2024-06-03", 990.0), ("2024-06-04", 995.0), ("2024-06-05", 1000.0),
           ("2024-06-06", 1010.0), ("2024-06-07", 1005.0)]
    for day, close in raw:
        bar = {"timestamp": f"{day}T00:00:00", "symbol": "SPLT", "close": close, "volume": 100}
        lines.append(json.dumps(bar))
        lines.append(json.dumps(bar))  # vendor re-pull duplicate
    (ohlcv / "SPLT.jsonl").write_text("\n".join(lines) + "\n")
    monkeypatch.setattr(rp, "OHLCV_DIR", ohlcv)

    store = ResearchStore(tmp_path / "r.db")
    store.insert("instruments", {
        "instrument_id": INST["instrument_id"], "symbol": "SPLT", "local_symbol": "SPLT",
        "name": "Split Test Corp", "exchange": "TEST", "currency": "USD", "country": "US",
        "data_tier": "TEST", "first_bar": INST["first_bar"], "last_bar": INST["last_bar"],
    })
    return store


def test_merged_bars_dedupes_local_duplicates(split_store: ResearchStore):
    days = [b["timestamp"] for b in rp.merged_bars(split_store, INST)]
    assert days == sorted(set(days))
    assert len(days) == 5


def test_refresh_with_split_adjusts_local_raw_bars(split_store: ResearchStore, monkeypatch):
    monkeypatch.setattr(rp, "_market_rows", lambda *a, **k: [])  # metrics covered elsewhere
    monkeypatch.setattr(split_store, "insert_many", _skip_obs(split_store.insert_many))
    starts = []

    def fetch(symbols, start):
        starts.append(start)
        return {"SPLT": rp.SymbolPrices(
            bars=[("2024-06-07", 100.5, 1000.0), ("2024-06-10", 100.5, 1000.0), ("2024-06-11", 101.0, 1000.0)],
            splits=SPLIT,
            basis_day="2024-06-11",
        )}

    out = rp.refresh_prices(split_store, [INST], fetch=fetch, force=True)
    assert out["updated"] == 1
    # first refresh reaches back to the first local bar to see old splits
    assert starts[0].isoformat() == INST["first_bar"]

    closes = [b["close"] for b in rp.merged_bars(split_store, INST)]
    assert closes[0] == pytest.approx(99.0)
    assert closes[-1] == pytest.approx(101.0)
    assert _worst_daily_return(closes) > -0.05
    assert all(math.isfinite(c) for c in closes)

    # coverage recorded; the next refresh uses the short overlap window
    inst2 = {**INST, "last_bar": "2024-06-11"}
    rp.refresh_prices(split_store, [inst2], fetch=fetch, force=True)
    assert starts[1].isoformat() == "2024-06-01"


def _skip_obs(insert_many):
    def wrapped(table, rows, **kw):
        if table == "financial_observations":
            return None
        return insert_many(table, rows, **kw)
    return wrapped
