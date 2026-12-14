"""ShockBench return filling: P0 is the last close before the event, nulls stay null."""

import datetime as dt
import importlib.util
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "fill_returns",
    Path(__file__).resolve().parents[1] / "document" / "shockbench" / "scripts" / "fill_returns.py",
)
fill_returns = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(fill_returns)

D = dt.date


def _closes(start, prices):
    out, d = [], start
    for p in prices:
        while d.weekday() >= 5:
            d += dt.timedelta(days=1)
        out.append((d, p))
        d += dt.timedelta(days=1)
    return out


def test_p0_is_last_close_strictly_before_event():
    closes = [(D(2024, 1, 4), 100.0), (D(2024, 1, 5), 110.0), (D(2024, 1, 8), 121.0)]
    got = fill_returns.returns_from_closes(closes, D(2024, 1, 5), windows=(1, 2, 3))
    assert got[1] == (D(2024, 1, 5), 0.10000000000000009)
    assert round(got[2][1], 6) == 0.21
    assert got[3] is None  # not enough history after the event


def test_weekend_event_uses_friday_close_and_next_trading_day():
    closes = [(D(2024, 1, 5), 50.0), (D(2024, 1, 8), 45.0)]
    got = fill_returns.returns_from_closes(closes, D(2024, 1, 6), windows=(1,))
    assert got[1][0] == D(2024, 1, 8)
    assert round(got[1][1], 6) == -0.1


def test_no_history_before_event_is_null_not_zero():
    closes = [(D(2024, 1, 8), 45.0)]
    assert fill_returns.returns_from_closes(closes, D(2024, 1, 8), windows=(1, 5)) == {1: None, 5: None}


def test_fill_events_abnormal_return_uses_benchmark_same_dates():
    ev = D(2024, 3, 4)
    stock = _closes(D(2024, 2, 26), [100.0] * 5 + [90.0] * 70)
    spy = _closes(D(2024, 2, 26), [400.0] * 5 + [396.0] * 70)
    events = [{
        "event_date": ev.isoformat(),
        "center_returns": [{"ticker": "AAA"}],
        "exposures": [{"ticker": "GONE"}],
    }]

    def fetch(sym, start, end):
        return {"AAA": stock, "SPY": spy}.get(sym)

    stats = fill_returns.fill_events(events, fetch)
    c = events[0]["center_returns"][0]
    assert c["ret_1d"] == -0.1
    assert c["abn_ret_1d"] == -0.09
    assert c["ret_60d"] == -0.1
    gone = events[0]["exposures"][0]
    assert gone["ret_1d"] is None and gone["abn_ret_60d"] is None
    assert stats["tickers_without_prices"] == ["GONE@2024-03-04"]
