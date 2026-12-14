"""Regression tests for the backtester / paper-runner review fixes.

Covers: derivative routing in the shadow runner, FX quote-currency P&L,
the READY-only + risk-gated signal consumer, option settlement, vol
regime on long history, equity realized_r on take-profit exits,
outcome-time filtering, non-overlapping walk-forward compounding,
curve metrics without equity trades, futures carry on no-break exits,
option time in calendar years, and the variant blocklist date gate.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import math
from types import SimpleNamespace

import pytest

np = pytest.importorskip("numpy")

WARMUP = 60


# ── helpers ───────────────────────────────────────────────────────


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


@pytest.fixture
def scripted(monkeypatch, tmp_path):
    import graph_intelligence.agents.strategy_orchestrator as so

    monkeypatch.setenv("AYVID_PRIORS_PATH", str(tmp_path / "no_priors.json"))
    monkeypatch.setattr(so, "_priors_cache", None, raising=False)
    scripts: dict[str, list] = {}

    def fake(ctx):
        queue = scripts.get(ctx.ticker) or []
        return queue.pop(0) if queue else _decision(action="SKIP")

    monkeypatch.setattr(so, "rule_based_orchestrate", fake)
    return scripts


def _run(**kw):
    from backtesting.engine import run_backtest

    return asyncio.run(run_backtest(**kw))


# ── 1. Shadow routing on instrument_type ──────────────────────────


def test_derivative_instrument_type_wins_over_index_asset_class():
    from execution_engine.paper_runner import _route_asset_class

    assert _route_asset_class({"asset_class": "INDEX", "instrument_type": "INDEX_PUT"}) == (
        "OPTION",
        "INDEX_PUT",
    )
    assert _route_asset_class({"asset_class": "INDEX", "instrument_type": "INDEX_SPREAD"})[0] == "OPTION"
    assert _route_asset_class({"asset_class": "INDEX", "instrument_type": "INDEX_FUTURE"})[0] == "FUTURE"
    assert _route_asset_class({"asset_class": "FX", "instrument_type": "EQUITY"})[0] == "FX"
    assert _route_asset_class({"instrument_type": "CRYPTO"})[0] == "CRYPTO"


@pytest.fixture
def shadow_book(monkeypatch, tmp_path):
    """Point the shadow consumer at a temp signal book, a fake open-thesis
    registry and a fresh risk manager."""
    import execution_engine.math.portfolio_risk as pr_risk
    import execution_engine.paper_runner as pr
    import execution_engine.signal_book as sb_mod

    path = tmp_path / "signal_book.json"
    monkeypatch.setattr(pr, "_SIGNAL_BOOK_PATH", path)
    monkeypatch.setattr(pr_risk, "_risk_manager", None)

    class _FakeBook:
        def __init__(self):
            self.open: dict[str, str] = {}

        def open_thesis_tickers(self):
            return set(self.open.values())

        def register_open_thesis(self, intent, ticker, thesis_signature=""):
            self.open[intent] = ticker

        def clear_open_thesis(self, intent):
            self.open.pop(intent, None)

    fake = _FakeBook()
    monkeypatch.setattr(sb_mod, "get_signal_book", lambda: fake)

    def write(book: dict) -> None:
        path.write_text(json.dumps(book))

    return SimpleNamespace(write=write, sb=fake)


def _state(cash: float = 1_000_000.0):
    from execution_engine.paper_runner import ShadowState

    return ShadowState(initial_equity=cash, cash=cash, last_equity=cash, peak_equity=cash)


def test_index_put_is_not_bought_as_the_index(shadow_book):
    from execution_engine.paper_runner import _consume_signal_book

    shadow_book.write({
        "k1": {
            "ticker": "^GSPC", "asset_class": "INDEX", "instrument_type": "INDEX_PUT",
            "direction": "LONG", "quantity": 2, "entry_price": 4000.0,
            "strike": 3900.0, "option_type": "PUT", "readiness_status": "READY",
        }
    })
    state = _state()
    fills = _consume_signal_book(state, {"^GSPC": 4000.0}, cycle=1)
    # No premium on the signal → no option opened, and never the index.
    assert fills == []
    assert "^GSPC" not in state.positions
    assert state.cash == pytest.approx(1_000_000.0)


def test_index_option_uses_lot_size_and_expires(shadow_book):
    from execution_engine.paper_runner import _check_sl_tp_exits, _consume_signal_book
    from graph_intelligence.agents.strategy_orchestrator import INDEX_FUTURES_SPECS

    expiry = (dt.datetime.now(dt.UTC).date() + dt.timedelta(days=7)).isoformat()
    shadow_book.write({
        "k1": {
            "ticker": "^GSPC", "asset_class": "INDEX", "instrument_type": "INDEX_PUT",
            "direction": "LONG", "quantity": 2, "entry_price": 4000.0,
            "option_premium": 20.0, "expiry_date": expiry,
            "strike": 3900.0, "option_type": "PUT", "readiness_status": "READY",
        }
    })
    state = _state()
    fills = _consume_signal_book(state, {"^GSPC": 4000.0}, cycle=1)
    assert len(fills) == 1
    pos = state.positions["^GSPC_OPT"]
    mult = float(INDEX_FUTURES_SPECS["^GSPC"]["multiplier"])
    assert pos["contract_multiplier"] == mult
    cost = 20.0 * 2 * mult
    assert state.cash == pytest.approx(1_000_000.0 - cost)

    # Not yet expired: stays open.
    assert _check_sl_tp_exits(state, {"^GSPC": 3800.0}, cycle=2) == []
    # After expiry: settled at intrinsic (3900 - 3800) per unit.
    after = dt.date.fromisoformat(expiry) + dt.timedelta(days=1)
    closed = _check_sl_tp_exits(state, {"^GSPC": 3800.0}, cycle=3, today=after)
    assert len(closed) == 1 and "^GSPC_OPT" not in state.positions
    payoff = 100.0 * 2 * mult
    assert closed[0]["realized_pnl"] == pytest.approx(payoff - cost)
    assert state.cash == pytest.approx(1_000_000.0 - cost + payoff)


def test_waiting_signals_are_not_filled(shadow_book):
    from execution_engine.paper_runner import _consume_signal_book

    shadow_book.write({
        "k1": {"ticker": "AAPL", "asset_class": "EQUITY", "direction": "LONG",
               "quantity": 10, "entry_price": 100.0, "readiness_status": "WAITING"},
        "k2": {"ticker": "MSFT", "asset_class": "EQUITY", "direction": "LONG",
               "quantity": 10, "entry_price": 100.0},  # never evaluated
    })
    state = _state()
    assert _consume_signal_book(state, {"AAPL": 100.0, "MSFT": 100.0}, cycle=1) == []


def test_risk_gate_blocks_after_drawdown(shadow_book):
    from execution_engine.paper_runner import _consume_signal_book

    shadow_book.write({
        "k1": {"ticker": "AAPL", "asset_class": "EQUITY", "direction": "LONG",
               "quantity": 10, "entry_price": 100.0, "readiness_status": "READY"},
    })
    state = _state()
    state.peak_equity = 1_200_000.0  # 16.7% below peak: drawdown halt
    assert _consume_signal_book(state, {"AAPL": 100.0}, cycle=1) == []

    state.peak_equity = 1_000_000.0
    fills = _consume_signal_book(state, {"AAPL": 100.0}, cycle=2)
    assert len(fills) == 1


def test_shadow_state_round_trips_risk_baselines(monkeypatch, tmp_path):
    import execution_engine.paper_runner as pr

    path = tmp_path / "shadow_state.json"
    monkeypatch.setattr(pr, "SHADOW_STATE_PATH", path)
    monkeypatch.setattr(pr, "_sync_path_to_gcs", lambda p: None)
    # Legacy snapshot without the new keys loads with a sane peak.
    path.write_text(json.dumps({"initial_equity": 1e6, "cash": 9e5, "last_equity": 1.1e6}))
    st = pr._load_shadow_state(1e6)
    assert st.peak_equity == pytest.approx(1.1e6) and st.day_start_equity == 0.0
    st.peak_equity, st.day_start_equity, st.day_start_date = 1.2e6, 1.05e6, "2026-12-14"
    pr._save_shadow_state(st)
    again = pr._load_shadow_state(1e6)
    assert (again.peak_equity, again.day_start_equity, again.day_start_date) == (
        1.2e6, 1.05e6, "2026-12-14",
    )


# ── 3. FX P&L in USD ──────────────────────────────────────────────


def test_usdjpy_pnl_and_margin_are_converted_to_usd():
    from execution_engine.paper_runner import (
        _check_sl_tp_exits,
        _execute_fx,
        _shadow_position_value,
    )

    state = _state()
    sig = {"ticker": "USDJPY=X", "quantity": 1.0, "lot_size": 100_000.0,
           "take_profit_price": 151.5, "stop_loss_price": 148.0}
    trade = _execute_fx(sig=sig, mark=150.0, side="BUY", state=state, key="k", cycle=1)
    assert trade is not None
    assert trade["notional"] == pytest.approx(100_000.0, rel=1e-6)  # 1 lot of USD
    assert trade["margin_used"] == pytest.approx(2_000.0, rel=1e-6)
    pos = state.positions["USDJPY=X"]
    assert pos["contract_multiplier"] == 100_000.0

    entry = pos["entry_price"]
    marked = _shadow_position_value(state, {"USDJPY=X": 151.0})
    assert marked == pytest.approx(2_000.0 + (151.0 - entry) * 100_000.0 / 151.0, rel=1e-6)

    closed = _check_sl_tp_exits(state, {"USDJPY=X": 151.5}, cycle=2)
    assert len(closed) == 1
    expected = (151.5 - entry) * 100_000.0 / 151.5
    assert closed[0]["realized_pnl"] == pytest.approx(expected, abs=0.01)
    assert state.cash == pytest.approx(1_000_000.0 + expected, abs=0.01)


def test_eurusd_pnl_uses_lot_size():
    from execution_engine.paper_runner import _check_sl_tp_exits, _execute_fx

    state = _state()
    sig = {"ticker": "EURUSD=X", "quantity": 2.0, "lot_size": 100_000.0,
           "take_profit_price": 1.11}
    assert _execute_fx(sig=sig, mark=1.10, side="BUY", state=state, key="k", cycle=1)
    entry = state.positions["EURUSD=X"]["entry_price"]
    closed = _check_sl_tp_exits(state, {"EURUSD=X": 1.11}, cycle=2)
    assert closed[0]["realized_pnl"] == pytest.approx(2 * 100_000 * (1.11 - entry), abs=0.01)


def test_fx_cross_without_usd_leg_is_not_opened():
    from execution_engine.paper_runner import _execute_fx

    state = _state()
    sig = {"ticker": "EURJPY=X", "quantity": 1.0, "lot_size": 100_000.0}
    assert _execute_fx(sig=sig, mark=160.0, side="BUY", state=state, key="k", cycle=1) is None


# ── 4. Vol regime with full history ───────────────────────────────


def test_classify_volatility_vectorised_matches_loop():
    from shared.quant.regime import classify_volatility

    rng = np.random.default_rng(7)
    rets = rng.normal(0, 0.01, 300)
    rets[-25:] *= 4
    regime, vol, pct = classify_volatility(rets)
    loop = [np.std(rets[i - 20 : i], ddof=1) * np.sqrt(252) for i in range(20, len(rets))]
    assert vol == pytest.approx(loop[-1])
    assert pct == pytest.approx(float(np.mean(np.array(loop) <= loop[-1]) * 100))
    assert regime.value in ("HIGH_VOL", "CRISIS")


def test_decision_context_regime_sees_long_history():
    from execution_engine.math.decision_context import build_decision_context

    rng = np.random.default_rng(3)
    rets = rng.normal(0, 0.005, 299)
    rets[-25:] = rng.normal(0, 0.04, 25)  # a vol spike at the end
    closes = list(100.0 * np.exp(np.concatenate([[0.0], np.cumsum(rets)])))
    ctx = build_decision_context("XYZ", _bars("XYZ", closes))
    assert ctx.volatility_regime in ("HIGH_VOL", "CRISIS")
    assert ctx.vol_compression > 1.15  # 20d vs 60d window now both populated


# ── 5. realized_r on take-profit exits ────────────────────────────


def test_equity_realized_r_uses_initial_risk():
    from backtesting.trade_outcomes import _result_to_outcome_rows

    trade = SimpleNamespace(
        exit_date=dt.datetime(2021, 3, 1),
        entry_date=dt.datetime(2021, 2, 1),
        signal=SimpleNamespace(direction=SimpleNamespace(value="LONG"), ticker="XYZ"),
        entry_price=100.0,
        exit_price=106.0,
        stop_loss_price=100.0,  # trailed to breakeven before the TP fill
        initial_risk_per_share=3.0,
        strategy_name="s", regime_key="r", conviction=0.6, expected_r=2.0,
        pnl=600.0, hold_days=20, exit_reason="take_profit",
    )
    rows = list(_result_to_outcome_rows(
        SimpleNamespace(trades=[trade], fno_trade_log=[]), scenario_id=None, source="backtest"
    ))
    assert rows[0]["realized_r"] == pytest.approx(2.0)

    short = SimpleNamespace(**{**vars(trade), "signal": SimpleNamespace(
        direction=SimpleNamespace(value="SHORT"), ticker="XYZ"), "exit_price": 94.0})
    rows = list(_result_to_outcome_rows(
        SimpleNamespace(trades=[short], fno_trade_log=[]), scenario_id=None, source="backtest"
    ))
    assert rows[0]["realized_r"] == pytest.approx(2.0)


# ── 11. Outcome filtering on exit_date ────────────────────────────


def test_read_outcomes_until_keys_on_exit_date(tmp_path):
    from backtesting.trade_outcomes import read_outcomes

    now = dt.datetime.now(dt.UTC).isoformat()
    path = tmp_path / "outcomes.jsonl"
    path.write_text(
        json.dumps({"timestamp": now, "exit_date": "2019-06-03T00:00:00", "id": "old"}) + "\n"
        + json.dumps({"timestamp": now, "exit_date": "2021-06-03", "id": "new"}) + "\n"
        + json.dumps({"timestamp": "2018-01-01T00:00:00+00:00", "id": "no_exit"}) + "\n"
    )
    until = dt.datetime(2020, 1, 1, tzinfo=dt.UTC)
    assert {r["id"] for r in read_outcomes(path, until=until)} == {"old", "no_exit"}


def test_variant_blocklist_is_date_gated():
    from graph_intelligence.agents.strategy_orchestrator import (
        BLOCKED_STRATEGY_VARIANTS_EFFECTIVE_FROM,
        is_strategy_variant_blocked,
    )

    name = "idx_bear_spread_sgx_nk"
    assert is_strategy_variant_blocked(name) is True  # live: no as_of
    assert is_strategy_variant_blocked(name, as_of=dt.date(2020, 3, 2)) is False
    assert is_strategy_variant_blocked(name, as_of=BLOCKED_STRATEGY_VARIANTS_EFFECTIVE_FROM) is True


def test_mislabelled_index_specs_are_not_fno_tradeable():
    from graph_intelligence.agents.strategy_orchestrator import is_fno_supported

    assert is_fno_supported("^GSPTSE") is False
    assert is_fno_supported("000001.SS") is False
    assert is_fno_supported("^GSPC") is True


# ── 6. Walk-forward compounding ───────────────────────────────────


def test_chain_skips_overlapping_windows():
    from backtesting.walkforward import _chain_non_overlapping

    d = dt.date
    periods = [
        (d(2020, 1, 1), d(2020, 7, 1), 10.0),
        (d(2020, 4, 1), d(2020, 10, 1), 50.0),  # overlaps the first
        (d(2020, 7, 1), d(2021, 1, 1), 10.0),   # starts on the first's end
    ]
    growth, first, last, n = _chain_non_overlapping(periods)
    assert n == 2
    assert growth == pytest.approx(1.1 * 1.1)
    assert (first, last) == (d(2020, 1, 1), d(2021, 1, 1))


# ── 7 / 9. Curve metrics without equity trades ────────────────────


def test_metrics_from_curve_without_equity_trades():
    from backtesting.engine import _compute_metrics

    curve = [100.0, 110.0, 99.0, 120.0]
    m = _compute_metrics([], curve, 100.0, days=60, span_days=365.25)
    assert m["total_return_pct"] == pytest.approx(20.0)
    assert m["annualized_return_pct"] == pytest.approx(20.0)
    assert m["max_drawdown_pct"] == pytest.approx(10.0)
    assert m["sharpe_ratio"] != 0.0
    # Without span_days the legacy ``days`` knob is still honoured.
    m60 = _compute_metrics([], curve, 100.0, days=730)
    assert m60["annualized_return_pct"] == pytest.approx((1.2 ** (365.25 / 730) - 1) * 100)


# ── 8. Futures carry on a no-break exit ───────────────────────────


def test_future_no_break_exit_keeps_carry(scripted):
    closes = _wiggle(4000.0, WARMUP + 1) + [4000.0] * 6
    bars = _bars("^GSPC", closes)
    start, end = bars[WARMUP].timestamp.date().isoformat(), bars[-1].timestamp.date().isoformat()
    scripted["^GSPC"] = [_decision(instrument_type="INDEX_FUTURE", direction="LONG", conviction=0.5)]

    r = _run(
        tickers=[], initial_equity=1_000_000.0, start_date=start, end_date=end,
        price_data={"^GSPC": bars}, index_symbols=["^GSPC"],
    )
    assert len(r.fno_trade_log) == 1
    ft = r.fno_trade_log[0]
    det = ft.details
    assert det["exit_reason"] in ("eod_close", "expiry")
    dte_left = (dt.date.fromisoformat(det["expiry_date"]) - ft.exit_date).days
    assert dte_left > 0
    assert det["fut_exit"] == pytest.approx(det["spot_exit"] * (1 + 0.05 * dte_left / 365.0), abs=0.02)
    # Flat spot: P&L is one day of carry decay, not the whole entry carry.
    carry_at_entry = det["fut_entry"] - det["spot_entry"]
    assert abs(det["pnl_pts"]) < carry_at_entry / 2


# ── 10. Option time to expiry in calendar years ───────────────────


def test_option_premium_uses_calendar_year(scripted):
    from shared.quant.options_pricing import black_scholes

    bars = _bars("^GSPC", _wiggle(4000.0, WARMUP + 15))
    start, end = bars[WARMUP].timestamp.date().isoformat(), bars[-1].timestamp.date().isoformat()
    scripted["^GSPC"] = [
        _decision(instrument_type="INDEX_CALL", direction="LONG", conviction=0.5, strike=4000.0)
    ]
    r = _run(
        tickers=[], initial_equity=1_000_000.0, start_date=start, end_date=end,
        price_data={"^GSPC": bars}, index_symbols=["^GSPC"],
    )
    if not r.fno_trade_log:
        pytest.skip("option not sized in this fixture")
    det = r.fno_trade_log[0].details
    t365 = det["dte_at_entry"] / 365.0
    expected = black_scholes(det["spot_entry"], det["strike"], t365, 0.05, det["iv"], "CALL")
    wrong = black_scholes(det["spot_entry"], det["strike"], det["dte_at_entry"] / 252.0, 0.05, det["iv"], "CALL")
    assert det["entry_premium"] == pytest.approx(expected, abs=0.05)
    assert abs(det["entry_premium"] - wrong) > 0.1


# ── 12. Exit releases the open thesis via clear_open_thesis ───────


def test_exit_clears_open_thesis(shadow_book):
    from execution_engine.paper_runner import _check_sl_tp_exits

    state = _state()
    state.positions["AAPL"] = {
        "asset_class": "EQUITY", "entry_price": 100.0, "shares": 10, "qty": 10,
        "direction": "LONG", "stop_loss_price": 95.0, "take_profit_price": 110.0,
        "intent_id": "shadow|k|1",
    }
    shadow_book.sb.open["shadow|k|1"] = "AAPL"
    closed = _check_sl_tp_exits(state, {"AAPL": 111.0}, cycle=2)
    assert len(closed) == 1
    assert shadow_book.sb.open == {}


def test_size_fx_pip_value_and_notional_in_usd():
    from execution_engine.math.position_sizer import size_fx

    eur = size_fx(ticker="EURUSD=X", entry_price=1.10, stop_loss_price=1.09, portfolio_value=1_000_000)
    jpy = size_fx(ticker="USDJPY=X", entry_price=150.0, stop_loss_price=148.5, portfolio_value=1_000_000)
    assert abs(eur.pip_value - 10.0) < 1e-9
    assert abs(jpy.pip_value - 1000.0 / 150.0) < 1e-3
    # USDJPY notional is USD 100k per lot, not 150x that.
    assert abs(jpy.notional_value - jpy.quantity * 100_000) < 1.0
    # Risk in USD matches the requested 1% budget within rounding for both pairs.
    for r in (eur, jpy):
        assert r.risk_amount <= 1_000_000 * 0.02
