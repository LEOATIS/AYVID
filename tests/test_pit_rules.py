"""Point-in-time rules V1 vs V2: fills, risk budget, magnitude, shorts.

Hermetic like test_point_in_time.py: fake graph, synthetic prices, and a
scripted orchestrator. Each test pins one rule so a regression names it.
"""

# Fixtures are imported from test_point_in_time, which ruff reads as redefinition.
# ruff: noqa: F811

from __future__ import annotations

import asyncio
import datetime as dt

import pytest

from tests.test_point_in_time import (  # noqa: F401  (pytest fixtures)
    FAKE_EDGES,
    _prices_for,
    fake_graph,
    spy,
)

SHOCK = dt.date(2025, 1, 27)


def _symbols():
    from backtesting.point_in_time import PIT_INDEX_SYMBOLS

    return ["NVDA", "TSM", "AMD", "AVGO", *PIT_INDEX_SYMBOLS]


def _decision(ticker: str, direction: str, max_risk_pct: float = 2.0):
    from graph_intelligence.agents.strategy_orchestrator import TradeDecision

    return TradeDecision(
        action="EXECUTE",
        instrument_type="EQUITY",
        direction=direction,
        ticker=ticker,
        strategy_name="test_strategy",
        analysis_timeframe="D1",
        entry_timeframe="D1",
        conviction=0.7,
        sizing_method="KELLY_EQUITY",
        max_risk_pct=max_risk_pct,
        stop_loss_method="ATR",
        take_profit_method="ATR",
        rationale="scripted",
        expected_r=2.0,
        min_r=1.5,
    )


@pytest.fixture
def scripted(monkeypatch, tmp_path):
    """Orchestrator that trades ``target`` once, on its first graph day."""
    from types import SimpleNamespace

    import graph_intelligence.agents.strategy_orchestrator as so

    monkeypatch.setenv("AYVID_PRIORS_PATH", str(tmp_path / "no_priors.json"))
    state = {"target": "TSM", "direction": "LONG", "risk": 2.0, "decided": []}

    def fake(ctx):
        if ctx.ticker == state["target"] and not state["decided"] and ctx.shock_magnitude != 0.0:
            state["decided"].append(ctx)
            return _decision(ctx.ticker, state["direction"], state["risk"])
        return SimpleNamespace(action="SKIP", expected_r=0.0)

    monkeypatch.setattr(so, "rule_based_orchestrate", fake)
    return state


def _run(rules, prices):
    from backtesting.point_in_time import run_pit_scenario

    result, _ = asyncio.run(
        run_pit_scenario("deepseek_jan_2025", price_data=prices, edges=FAKE_EDGES, rules=rules)
    )
    return result


def _prices():
    return _prices_for(
        _symbols(),
        dt.date(2024, 8, 1),
        dt.date(2025, 5, 5),
        {"NVDA": (SHOCK, -0.17), "TSM": (SHOCK, -0.08)},
    )


def _trades(result, ticker):
    return [t for t in result.trades if t.signal.ticker == ticker]


# ── Fills ─────────────────────────────────────────────────────────


def test_v1_fills_at_the_decision_close(fake_graph, scripted):
    from backtesting.point_in_time import PIT_RULES_V1

    result = _run(PIT_RULES_V1, _prices())
    (trade,) = _trades(result, "TSM")
    ctx = scripted["decided"][0]
    assert trade.entry_price == pytest.approx(ctx.current_price)
    assert trade.entry_date.date() == ctx.as_of


def test_v2_fills_at_the_next_sessions_open(fake_graph, scripted):
    from backtesting.point_in_time import PIT_RULES_V2

    prices = _prices()
    result = _run(PIT_RULES_V2, prices)
    (trade,) = _trades(result, "TSM")
    decided_on = scripted["decided"][0].as_of
    nxt = next(b for b in prices["TSM"] if b.timestamp.date() > decided_on)
    assert trade.entry_date.date() == nxt.timestamp.date()
    assert trade.entry_price == pytest.approx(nxt.open)
    # Stop and target keep the decided distance around the actual fill.
    assert trade.stop_loss_price == pytest.approx(trade.entry_price - trade.initial_risk_per_share)
    assert result.metadata["pit_rules"]["name"] == "v2"


def test_v2_exits_fill_at_the_next_open_too(fake_graph, scripted):
    from backtesting.point_in_time import PIT_RULES_V2

    prices = _prices()
    result = _run(PIT_RULES_V2, prices)
    (trade,) = _trades(result, "TSM")
    assert trade.exit_date is not None
    bar = next(b for b in prices["TSM"] if b.timestamp.date() == trade.exit_date.date())
    if trade.exit_reason != "window_end":
        assert trade.exit_price == pytest.approx(bar.open)


# ── Risk budget ───────────────────────────────────────────────────


def test_risk_budget_caps_the_loss_at_the_stop(fake_graph, scripted):
    from backtesting.point_in_time import PIT_RULES_V1, PIT_RULES_V2

    scripted["risk"] = 0.01
    result = _run(PIT_RULES_V2, _prices())
    (trade,) = _trades(result, "TSM")
    budget = result.initial_equity * 0.01 / 100.0
    assert trade.shares * trade.initial_risk_per_share <= budget * 1.0001

    scripted["decided"].clear()
    legacy = _run(PIT_RULES_V1, _prices())
    (old,) = _trades(legacy, "TSM")
    assert old.shares > trade.shares  # V1 ignored the budget


# ── Confirmed center move ─────────────────────────────────────────


def _recovering_prices():
    """NVDA drops 17% on the shock, then finishes 5% above where it started."""
    from tests.test_point_in_time import _bars

    recovered = SHOCK + dt.timedelta(days=10)

    def nvda(d):
        if d < SHOCK:
            return 100.0
        return 105.0 if d >= recovered else 83.0

    prices = _prices_for(_symbols(), dt.date(2024, 8, 1), dt.date(2025, 5, 5))
    prices["NVDA"] = _bars("NVDA", dt.date(2024, 8, 1), dt.date(2025, 5, 5), nvda)
    return prices, recovered


def test_confirmed_move_switches_off_a_reversed_shock(fake_graph, spy):
    from backtesting.point_in_time import PIT_RULES_V1, PIT_RULES_V2

    prices, recovered = _recovering_prices()
    window_end = SHOCK + dt.timedelta(days=30)

    _run(PIT_RULES_V1, prices)
    v1 = [c for c in spy["TSM"] if recovered + dt.timedelta(days=3) <= c.as_of <= window_end]
    assert v1 and all(abs(c.shock_magnitude) > 0 for c in v1)

    spy.clear()
    _run(PIT_RULES_V2, prices)
    v2 = [c for c in spy["TSM"] if recovered + dt.timedelta(days=3) <= c.as_of <= window_end]
    assert v2 and all(c.shock_magnitude == 0.0 for c in v2)
    early = [c for c in spy["TSM"] if SHOCK <= c.as_of < recovered]
    assert early and all(c.shock_magnitude < 0 for c in early)


# ── Victim shorts ─────────────────────────────────────────────────


def _victim_ctx(**kw):
    from graph_intelligence.agents.strategy_orchestrator import MarketContext

    base = dict(
        ticker="TSM",
        current_price=100.0,
        atr=2.0,
        supply_chain_shock=True,
        shock_source="test",
        shock_magnitude=-0.03,
        is_victim=True,
        rsi=35.0,
        z_score=-1.8,
        volume_ratio=1.3,
        ret_5d=-0.05,
        trend_regime="STRONG_TREND",
        hurst=0.6,
        market_breadth=0.3,
        trend_strength=-1.0,
    )
    base.update(kw)
    return MarketContext(**base)


def test_victim_short_only_when_allowed():
    from graph_intelligence.agents.strategies.equity import orchestrate

    off = orchestrate(_victim_ctx(allow_equity_short=False))
    assert off.strategy_name != "supply_chain_victim_short"

    on = orchestrate(_victim_ctx(allow_equity_short=True))
    assert on.action == "EXECUTE"
    assert on.direction == "SHORT"
    assert on.strategy_name == "supply_chain_victim_short"


def test_victim_short_needs_a_negative_shock():
    from graph_intelligence.agents.strategies.equity import orchestrate

    up = orchestrate(_victim_ctx(allow_equity_short=True, shock_magnitude=0.03))
    assert up.strategy_name != "supply_chain_victim_short"


def test_victim_short_is_a_known_strategy():
    from graph_intelligence.agents.strategist import schema

    names = repr(vars(schema))
    assert "supply_chain_victim_short" in names


def test_short_pays_borrow(fake_graph, scripted):
    from backtesting.engine import SHORT_BORROW_RATE_ANNUAL
    from backtesting.point_in_time import PIT_RULES_V2
    from shared.cost_model import equity_costs

    scripted["direction"] = "SHORT"
    result = _run(PIT_RULES_V2, _prices())
    (trade,) = _trades(result, "TSM")
    base = equity_costs(
        entry_price=trade.entry_price,
        exit_price=trade.exit_price,
        shares=trade.shares,
        as_of=trade.entry_date.date(),
    ).total
    days = max((trade.exit_date.date() - trade.entry_date.date()).days, 1)
    borrow = trade.entry_price * trade.shares * SHORT_BORROW_RATE_ANNUAL * days / 365.0
    assert trade.costs_usd == pytest.approx(base + borrow)


def test_v2_closes_the_entry_window(fake_graph, spy):
    from backtesting.point_in_time import PIT_RULES_V2

    _run(PIT_RULES_V2, _prices())
    late = [c for c in spy["TSM"] if c.as_of > SHOCK + dt.timedelta(days=30)]
    assert late and all(c.shock_magnitude == 0.0 and not c.is_victim for c in late)


def test_ablation_variants_are_named_and_distinct():
    from backtesting.point_in_time import PIT_ABLATION, PIT_RULES_V1, PIT_RULES_V2

    names = [r.name for r in PIT_ABLATION]
    assert len(set(names)) == len(names)
    assert PIT_ABLATION[0] == PIT_RULES_V1
    assert PIT_ABLATION[-1] == PIT_RULES_V2
