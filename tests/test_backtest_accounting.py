"""Accounting fixes in the Shock Lab backtest engine.

Hermetic: prices are synthetic and injected through ``run_backtest(price_data=...)``,
the orchestrator is replaced by a scripted fake, and priors are pointed at a
file that does not exist. No network, no data_store reads.

Covered:
  1. Losses beyond the stop are booked in full (no -1R clip).
  2. Option sizing respects zero lots and skips when one lot is over budget.
  3. Short positions (equity, credit spreads) carry the right P&L sign.
  4. Equity commissions and slippage reach the equity curve.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import math
from types import SimpleNamespace

import pytest

WARMUP = 60


def _bdays(start: dt.date, n: int) -> list[dt.date]:
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += dt.timedelta(days=1)
    return out


def _bars(symbol: str, closes: list[float], start: dt.date = dt.date(2021, 1, 4)):
    from shared.types import OHLCVBar

    return [
        OHLCVBar(
            timestamp=dt.datetime.combine(day, dt.time()),
            symbol=symbol,
            open=c,
            high=c * 1.005,
            low=c * 0.995,
            close=c,
            volume=1_000_000,
        )
        for day, c in zip(_bdays(start, len(closes)), closes)
    ]


def _wiggle(base: float, n: int) -> list[float]:
    return [base * (1 + 0.002 * math.sin(i)) for i in range(n)]


def _window(bars) -> tuple[str, str]:
    return bars[WARMUP].timestamp.date().isoformat(), bars[-1].timestamp.date().isoformat()


def _decision(**kw):
    base = dict(
        action="EXECUTE",
        direction="LONG",
        conviction=0.70,
        expected_r=2.0,
        min_r=1.5,
        strategy_name="test_strategy",
        rationale="scripted test decision",
        graph_intel=False,
        strike=None,
        second_leg=None,
    )
    base.update(kw)
    return SimpleNamespace(**base)


def _skip():
    return _decision(action="SKIP")


@pytest.fixture
def scripted(monkeypatch, tmp_path):
    """Replace the orchestrator; return a setter for per-ticker scripts.

    A script is a list of decisions handed out one per call for that ticker;
    once it runs out every call is a SKIP.
    """
    import graph_intelligence.agents.strategy_orchestrator as so

    monkeypatch.setenv("AYVID_PRIORS_PATH", str(tmp_path / "no_priors.json"))
    monkeypatch.setattr(so, "_priors_cache", None, raising=False)
    scripts: dict[str, list] = {}

    def fake(ctx):
        queue = scripts.get(ctx.ticker) or []
        return queue.pop(0) if queue else _skip()

    monkeypatch.setattr(so, "rule_based_orchestrate", fake)
    return scripts


def _run(**kw):
    from backtesting.engine import run_backtest

    return asyncio.run(run_backtest(**kw))


# ── 1. No -1R clip ────────────────────────────────────────────────


def test_realized_r_is_not_clipped():
    from backtesting.engine import _realized_r

    assert _realized_r(-25_000.0, 10_000.0) == pytest.approx(-2.5)


def test_future_gap_through_stop_books_full_loss(scripted):
    closes = _wiggle(4000.0, WARMUP + 1) + [3200.0] * 14  # -20% gap the day after entry
    bars = _bars("^GSPC", closes)
    start, end = _window(bars)
    scripted["^GSPC"] = [_decision(instrument_type="INDEX_FUTURE", direction="LONG")]

    r = _run(
        tickers=[],
        initial_equity=1_000_000.0,
        start_date=start,
        end_date=end,
        price_data={"^GSPC": bars},
        index_symbols=["^GSPC"],
    )

    assert len(r.fno_trade_log) == 1
    ft = r.fno_trade_log[0]
    risk = ft.details["risk_1R_usd"]
    assert ft.pnl < -2 * risk, "a -20% gap must cost far more than 1R"
    assert ft.details["realized_r"] < -2
    assert r.final_equity == pytest.approx(r.initial_equity + ft.pnl, abs=0.05)


# ── 2. Option sizing ──────────────────────────────────────────────


def test_option_lots_zero_when_budget_cannot_carry_one_lot():
    from backtesting.engine import _compute_lots_from_risk, _option_lots

    # 2% of $5k = $100 risk budget; one lot risks 0.6 * 27 * 50 = $810.
    assert _compute_lots_from_risk(5_000, 27 * 0.6, 50, 1.0) == 0
    assert _option_lots(5_000, 27 * 0.6, 27 * 50, 50, 1.0, days_to_expiry=5) == 0


def test_option_lots_zero_when_one_lot_premium_exceeds_cap():
    from backtesting.engine import _option_lots

    # Risk allows 2 lots, but one lot's premium ($40k) is over 30% of $100k.
    assert _option_lots(100_000, 10.0, 40_000.0, 50, 1.0, days_to_expiry=5) == 0


def test_option_lots_short_dated_scaling_can_reach_zero():
    from backtesting.engine import _option_lots

    # Risk sizing gives 1 lot; 2 DTE scales it to 0.4 -> 0, not up to 1.
    assert _option_lots(100_000, 30.0, 100.0, 50, 1.0, days_to_expiry=2) == 0


def test_engine_skips_option_when_sizing_says_zero(scripted):
    bars = _bars("^GSPC", _wiggle(4000.0, WARMUP + 15))
    start, end = _window(bars)
    scripted["^GSPC"] = [
        _decision(instrument_type="INDEX_PUT", direction="LONG", conviction=0.5, strike=4000.0)
    ]

    r = _run(
        tickers=[],
        initial_equity=10_000.0,
        start_date=start,
        end_date=end,
        price_data={"^GSPC": bars},
        index_symbols=["^GSPC"],
    )

    assert r.fno_trade_log == []
    assert r.final_equity == pytest.approx(10_000.0)


# ── 3. Shorts ─────────────────────────────────────────────────────


def test_equity_short_profits_when_price_falls(scripted):
    closes = _wiggle(100.0, WARMUP + 1) + [100.0 - 1.0 * i for i in range(1, 15)]
    bars = _bars("XYZ", closes)
    start, end = _window(bars)
    scripted["XYZ"] = [_decision(instrument_type="EQUITY", direction="SHORT")]

    r = _run(
        tickers=["XYZ"],
        initial_equity=1_000_000.0,
        start_date=start,
        end_date=end,
        price_data={"XYZ": bars},
        index_symbols=[],
    )

    assert len(r.trades) == 1
    t = r.trades[0]
    assert t.signal.action.value == "SHORT"
    assert t.exit_price < t.entry_price
    assert t.pnl > 0
    assert r.final_equity > r.initial_equity
    assert r.final_equity == pytest.approx(r.initial_equity + t.pnl, abs=0.01)
    # Marked to market while open: the curve rises as the price falls.
    eq = [p["equity"] for p in r.equity_curve]
    assert eq[2] > eq[1]


def test_equity_short_mark_value_moves_against_price():
    from backtesting.engine import BacktestTrade, _equity_mark_value
    from shared.types import AlphaHorizon, AlphaScore, TradeAction, TradeSignal

    def pos(action):
        sig = TradeSignal(
            intent_id="t",
            execute=True,
            timestamp=dt.datetime(2021, 1, 4),
            ticker="XYZ",
            direction=action,
            alpha_horizon=AlphaHorizon.SECOND_ORDER,
            alpha_score=AlphaScore(
                ticker="XYZ",
                direction=action,
                factor_score=0.7,
                bayesian_conviction=0.7,
                unified_conviction=0.7,
                expected_r=2.0,
                min_r=1.5,
                rationale="t",
            ),
            strategy_name="t",
            rationale="t",
        )
        return BacktestTrade(
            signal=sig, entry_price=100.0, entry_date=dt.datetime(2021, 1, 4), shares=10
        )

    assert _equity_mark_value(pos(TradeAction.LONG), 90.0) == pytest.approx(900.0)
    assert _equity_mark_value(pos(TradeAction.SHORT), 90.0) == pytest.approx(1100.0)


def test_credit_spread_legs_are_short_premium():
    from backtesting.engine import _spread_bounds, _spread_legs, _spread_value

    # Bearish call credit spread as the orchestrator emits it: sell 4100C, buy 4200C.
    legs = _spread_legs(
        "SHORT", 4100.0, {"strike": 4200.0, "direction": "LONG", "type": "CALL"}
    )
    assert legs == [(4100.0, "CALL", -1), (4200.0, "CALL", +1)]
    v0 = _spread_value(legs, 4000.0, 10 / 252, 0.05, 0.2)
    assert v0 < 0, "a credit spread is opened for a net credit"
    up = _spread_value(legs, 4300.0, 5 / 252, 0.05, 0.2) - v0
    down = _spread_value(legs, 3900.0, 5 / 252, 0.05, 0.2) - v0
    assert up < 0 < down, "a bearish credit spread loses when the index rallies"
    max_loss, max_profit = _spread_bounds(legs, v0)
    assert max_profit == pytest.approx(-v0)
    assert max_loss == pytest.approx(100.0 + v0)


def test_iron_condor_legs():
    from backtesting.engine import _spread_legs

    legs = _spread_legs(
        "SHORT", 4200.0, {"put_short": 3800.0, "put_long": 3700.0, "call_long": 4300.0}
    )
    assert sorted(legs) == sorted(
        [(4200.0, "CALL", -1), (4300.0, "CALL", +1), (3800.0, "PUT", -1), (3700.0, "PUT", +1)]
    )
    assert _spread_legs("LONG", 4000.0, {}) is None  # no invented second strike


def test_engine_credit_spread_loses_on_rally(scripted):
    closes = _wiggle(4000.0, WARMUP + 1) + [4000.0 * (1 + 0.01 * i) for i in range(1, 15)]
    bars = _bars("^GSPC", closes)
    start, end = _window(bars)
    scripted["^GSPC"] = [
        _decision(
            instrument_type="INDEX_SPREAD",
            direction="SHORT",
            conviction=0.5,
            strike=4040.0,
            second_leg={"strike": 4200.0, "direction": "LONG", "type": "CALL"},
        )
    ]

    r = _run(
        tickers=[],
        initial_equity=1_000_000.0,
        start_date=start,
        end_date=end,
        price_data={"^GSPC": bars},
        index_symbols=["^GSPC"],
    )

    assert len(r.fno_trade_log) == 1
    ft = r.fno_trade_log[0]
    assert ft.details["position"] == "short_premium"
    assert ft.details["entry_value"] < 0
    assert ft.pnl < 0, "short calls lose when the index rises"


def test_walkforward_labels_real_instruments():
    from backtesting.walkforward import instrument_label

    assert instrument_label("INDEX_FUTURE") == "index_future"
    assert instrument_label("INDEX_PUT") == "put_option"
    assert instrument_label("INDEX_SPREAD") == "option_spread"
    assert instrument_label("FX") == "fx"
    assert instrument_label("COMMODITY_FUTURE") == "commodity_future"
    assert instrument_label("CRYPTO") == "crypto"
    assert "futures" not in {
        instrument_label(x) for x in ("FX", "CRYPTO", "ETF", "RATE_FUTURE", "COMMODITY_FUTURE")
    }


# ── 4. Costs reach the curve ──────────────────────────────────────


def test_equity_costs_reduce_equity_curve(scripted):
    bars = _bars("XYZ", [100.0] * (WARMUP + 15))
    start, end = _window(bars)
    scripted["XYZ"] = [_decision(instrument_type="EQUITY", direction="LONG")]

    r = _run(
        tickers=["XYZ"],
        initial_equity=1_000_000.0,
        start_date=start,
        end_date=end,
        price_data={"XYZ": bars},
        index_symbols=[],
    )

    assert len(r.trades) == 1
    t = r.trades[0]
    assert t.costs_usd > 0
    assert t.pnl == pytest.approx(-t.costs_usd)
    assert r.final_equity == pytest.approx(r.initial_equity - t.costs_usd, abs=0.01)
    assert r.equity_curve[-1]["equity"] == pytest.approx(r.final_equity, abs=0.01)
    tx = r.extra_stats["transaction_costs"]
    assert tx["equity_costs_usd"] == pytest.approx(t.costs_usd, abs=0.01)


def test_fno_exit_in_last_five_days_reaches_curve(scripted):
    # A 6-day window: entry on day 0 (the only day new trades open), exit on
    # day 1, which is inside the last five days where the old loop skipped
    # F&O settlement, so the P&L never reached cash or the curve.
    closes = _wiggle(4000.0, WARMUP + 1) + [3900.0] * 5
    bars = _bars("^GSPC", closes)
    start, end = _window(bars)
    scripted["^GSPC"] = [
        _decision(instrument_type="INDEX_FUTURE", direction="SHORT", conviction=0.5)
    ]

    r = _run(
        tickers=[],
        initial_equity=1_000_000.0,
        start_date=start,
        end_date=end,
        price_data={"^GSPC": bars},
        index_symbols=["^GSPC"],
    )

    assert len(r.equity_curve) == 7  # initial point + 6 window days
    assert len(r.fno_trade_log) == 1
    ft = r.fno_trade_log[0]
    assert ft.pnl != 0
    assert r.final_equity == pytest.approx(r.initial_equity + ft.pnl, abs=0.05)


# ── 5. F&O marked to market while open ────────────────────────────


def test_fno_mark_on_carries_latest_mark():
    from backtesting.engine import FnOTrade

    ft = FnOTrade(
        trade_id="t", strategy="s", underlying="^GSPC", instrument="INDEX_FUTURE",
        direction="LONG", entry_date=dt.date(2021, 1, 4), exit_date=dt.date(2021, 1, 8),
        marks={dt.date(2021, 1, 5): 100.0, dt.date(2021, 1, 7): -50.0},
    )
    assert ft.mark_on(dt.date(2021, 1, 4)) == 0.0
    assert ft.mark_on(dt.date(2021, 1, 6)) == 100.0  # no bar that day: carry the last mark
    assert ft.mark_on(dt.date(2021, 1, 7)) == -50.0


def test_open_future_moves_the_curve_before_exit(scripted):
    # Slow slide against a long future: no stop or target for several days,
    # so the curve must move while the trade is open, not only on exit.
    slide = [4000.0 * (1 - 0.0004 * i) for i in range(1, 15)]
    closes = _wiggle(4000.0, WARMUP + 1) + slide
    bars = _bars("^GSPC", closes)
    start, end = _window(bars)
    scripted["^GSPC"] = [_decision(instrument_type="INDEX_FUTURE", direction="LONG", conviction=0.85)]  # held to expiry

    r = _run(
        tickers=[],
        initial_equity=1_000_000.0,
        start_date=start,
        end_date=end,
        price_data={"^GSPC": bars},
        index_symbols=["^GSPC"],
    )

    assert len(r.fno_trade_log) == 1
    ft = r.fno_trade_log[0]
    assert ft.hold_days >= 2 and ft.marks
    held = [
        p["equity"] for p in r.equity_curve
        if ft.entry_date.isoformat() < p.get("date", "") < ft.exit_date.isoformat()
    ]
    assert held and min(held) < r.initial_equity  # the open loss shows up while held
    assert r.final_equity == pytest.approx(r.initial_equity + ft.pnl, abs=0.05)
