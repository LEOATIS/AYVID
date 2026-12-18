"""Point-in-time Shock Lab mode: no hindsight lists, graph-derived exposures.

Hermetic: ``graph_intelligence.pit_graph`` is replaced by a small fake that
follows its published contract (``load_edges`` / ``exposed_as_of`` using only
edges filed before ``as_of``), prices are synthetic, and the orchestrator is
a spy. No network and no data files.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import math
import sys
import types
from dataclasses import dataclass

import pytest

# ── Fake point-in-time graph (contract of graph_intelligence/pit_graph.py) ──


@dataclass(frozen=True)
class Edge:
    src: str
    dst: str
    relation: str
    weight: float | None
    filed_at: dt.date
    source_url: str
    accession: str | None
    excerpt: str
    form: str


@dataclass(frozen=True)
class Exposure:
    ticker: str
    hops: int
    relation: str
    score: float
    via: tuple[Edge, ...]


def _edge(src, dst, relation, filed, acc):
    return Edge(src, dst, relation, None, filed, f"https://example.test/{acc}", acc, "x", "10-K")


FAKE_EDGES = [
    # TSM supplies NVDA (filed before the DeepSeek shock).
    _edge("TSM", "NVDA", "supplier", dt.date(2024, 4, 18), "0001-24-000001"),
    # AMD competes with NVDA.
    _edge("AMD", "NVDA", "competitor", dt.date(2024, 2, 1), "0002-24-000002"),
    # Filed after the shock date: must never be used for that shock.
    _edge("AVGO", "NVDA", "supplier", dt.date(2025, 2, 20), "0003-25-000003"),
    # Spirit supplies Boeing.
    _edge("SPR", "BA", "supplier", dt.date(2019, 2, 6), "0004-19-000004"),
]


def _fake_exposed_as_of(center, as_of, edges=None, max_hops=2, min_score=0.0):
    centers = [center] if isinstance(center, str) else list(center)
    _fake_exposed_as_of.calls.append((tuple(centers), as_of, edges))
    out = []
    for e in edges if edges is not None else FAKE_EDGES:
        if e.filed_at >= as_of or e.dst not in centers:
            continue
        out.append(Exposure(e.src, 1, e.relation, 0.5, (e,)))
    return out


_fake_exposed_as_of.calls = []


@pytest.fixture
def fake_graph(monkeypatch):
    import graph_intelligence

    mod = types.ModuleType("graph_intelligence.pit_graph")
    mod.Edge = Edge
    mod.Exposure = Exposure
    mod.load_edges = lambda path=None: list(FAKE_EDGES)
    mod.exposed_as_of = _fake_exposed_as_of
    _fake_exposed_as_of.calls = []
    monkeypatch.setitem(sys.modules, "graph_intelligence.pit_graph", mod)
    monkeypatch.setattr(graph_intelligence, "pit_graph", mod, raising=False)
    return mod


@pytest.fixture
def spy(monkeypatch, tmp_path):
    """Orchestrator spy: records every context, always SKIPs."""
    from types import SimpleNamespace

    import graph_intelligence.agents.strategy_orchestrator as so

    monkeypatch.setenv("AYVID_PRIORS_PATH", str(tmp_path / "no_priors.json"))
    seen: dict[str, list] = {}

    def fake(ctx):
        seen.setdefault(ctx.ticker, []).append(ctx)
        return SimpleNamespace(action="SKIP", expected_r=0.0)

    monkeypatch.setattr(so, "rule_based_orchestrate", fake)
    return seen


def _bars(symbol, start, end, path):
    """Business-day bars from start to end; ``path(day)`` gives the close."""
    from shared.types import OHLCVBar

    out, d, i = [], start, 0
    while d <= end:
        if d.weekday() < 5:
            c = path(d) * (1 + 0.002 * math.sin(i))
            out.append(
                OHLCVBar(
                    timestamp=dt.datetime.combine(d, dt.time()),
                    symbol=symbol,
                    open=c,
                    high=c * 1.005,
                    low=c * 0.995,
                    close=c,
                    volume=1_000_000,
                )
            )
            i += 1
        d += dt.timedelta(days=1)
    return out


def _prices_for(symbols, start, end, drops: dict[str, tuple[dt.date, float]] | None = None):
    drops = drops or {}

    def path_for(sym):
        def path(d):
            if sym in drops and d >= drops[sym][0]:
                return 100.0 * (1 + drops[sym][1])
            return 100.0

        return path

    return {s: _bars(s, start, end, path_for(s)) for s in symbols}


def _legacy_context(scenario_id: str) -> dict:
    """The shock context run_scenario_backtest builds from SHOCK_SCENARIOS."""
    from backtesting.engine import SHOCK_SCENARIOS

    scen = SHOCK_SCENARIOS[scenario_id]
    causal = scen["causal_intel"]
    return {
        "supply_chain_shock": True,
        "shock_source": scen["name"],
        "shock_tickers": set(scen["tickers"]),
        "shock_magnitude": -0.08,
        "causal_intel": causal,
        "beneficiary_tickers": set(causal.get("beneficiary_tickers", [])),
        "victim_tickers": set(causal.get("victim_tickers", [])),
        "index_bias": causal.get("index_bias", {}),
    }


def _valid_context():
    from backtesting.point_in_time import PIT_SCENARIOS, build_pit_shock_context

    spec = PIT_SCENARIOS["deepseek_jan_2025"]
    return build_pit_shock_context(
        spec, _fake_exposed_as_of(list(spec.centers), spec.shock_date, FAKE_EDGES)
    )


# ── Catalogue and rule ────────────────────────────────────────────


def test_pit_catalogue_covers_the_20_scenarios_with_day0_facts_only():
    from dataclasses import fields

    from backtesting.engine import SHOCK_SCENARIOS
    from backtesting.point_in_time import PIT_SCENARIOS, PitScenario

    assert set(PIT_SCENARIOS) == set(SHOCK_SCENARIOS)
    assert len(PIT_SCENARIOS) == 20
    assert {f.name for f in fields(PitScenario)} == {
        "scenario_id",
        "shock_date",
        "centers",
        "sign",
        "note",
    }
    for spec in PIT_SCENARIOS.values():
        assert spec.sign in (-1, 1)
        assert spec.centers


@pytest.mark.parametrize("sign", [-1, 1])
def test_direction_rule(sign):
    from backtesting.point_in_time import PIT_SCENARIOS, build_pit_shock_context

    spec = PIT_SCENARIOS["deepseek_jan_2025"]
    spec = type(spec)(spec.scenario_id, spec.shock_date, spec.centers, sign, spec.note)
    exposures = [
        Exposure("TSM", 1, "supplier", 0.9, ()),
        Exposure("DELL", 1, "customer", 0.4, ()),
        Exposure("AMD", 1, "competitor", 0.6, ()),
    ]
    ctx = build_pit_shock_context(spec, exposures)
    assert ctx["directions"] == {"NVDA": sign, "TSM": sign, "DELL": sign, "AMD": -sign}
    victims = {"NVDA", "TSM", "DELL"} if sign < 0 else {"AMD"}
    assert ctx["victim_tickers"] == victims


# ── Refusing hand-written lists ───────────────────────────────────


@pytest.mark.parametrize("scenario_id", ["deepseek_jan_2025", "svb_collapse_2023"])
def test_assert_refuses_legacy_scenario_context(scenario_id):
    from backtesting.point_in_time import PointInTimeViolation, assert_point_in_time_context

    with pytest.raises(PointInTimeViolation):
        assert_point_in_time_context(_legacy_context(scenario_id))


@pytest.mark.parametrize(
    "field,value",
    [
        ("index_bias", {"^IXIC": "BEARISH"}),
        ("expected_direction", "BEARISH"),
        ("causal_intel", {"victim_tickers": ["AVGO"]}),
        ("index_bias", {}),
    ],
)
def test_assert_refuses_any_hand_written_field(field, value):
    from backtesting.point_in_time import PointInTimeViolation, assert_point_in_time_context

    ctx = _valid_context()
    assert_point_in_time_context(ctx)  # the clean context passes
    ctx[field] = value
    with pytest.raises(PointInTimeViolation):
        assert_point_in_time_context(ctx)


def test_assert_refuses_lists_that_do_not_follow_from_the_graph():
    from backtesting.point_in_time import PointInTimeViolation, assert_point_in_time_context

    ctx = _valid_context()
    ctx["beneficiary_tickers"] = set(ctx["beneficiary_tickers"]) | {"BABA", "JD"}
    with pytest.raises(PointInTimeViolation):
        assert_point_in_time_context(ctx)

    ctx = _valid_context()
    ctx["directions"] = {**ctx["directions"], "BIDU": 1}
    with pytest.raises(PointInTimeViolation):
        assert_point_in_time_context(ctx)


def test_assert_refuses_edges_filed_on_or_after_shock_date():
    from backtesting.point_in_time import (
        PIT_SCENARIOS,
        PointInTimeViolation,
        assert_point_in_time_context,
        build_pit_shock_context,
    )

    spec = PIT_SCENARIOS["deepseek_jan_2025"]
    late = [e for e in FAKE_EDGES if e.src == "AVGO"]
    ctx = build_pit_shock_context(spec, [Exposure("AVGO", 1, "supplier", 0.9, tuple(late))])
    with pytest.raises(PointInTimeViolation):
        assert_point_in_time_context(ctx)


def test_run_backtest_point_in_time_refuses_legacy_context_before_loading():
    from backtesting.engine import run_backtest
    from backtesting.point_in_time import PointInTimeViolation

    with pytest.raises(PointInTimeViolation):
        asyncio.run(
            run_backtest(
                tickers=["NVDA"],
                start_date="2025-01-27",
                end_date="2025-04-28",
                shock_context=_legacy_context("deepseek_jan_2025"),
                price_data={},
                index_symbols=[],
                point_in_time=True,
            )
        )
    with pytest.raises(PointInTimeViolation):
        asyncio.run(run_backtest(tickers=["NVDA"], price_data={}, point_in_time=True))


def test_run_scenario_backtest_refuses_point_in_time():
    from backtesting.engine import run_scenario_backtest

    with pytest.raises(ValueError):
        asyncio.run(run_scenario_backtest("deepseek_jan_2025", point_in_time=True))


def test_decision_context_refuses_index_bias_in_point_in_time():
    from execution_engine.math.decision_context import build_decision_context

    bars = _bars("^IXIC", dt.date(2024, 9, 2), dt.date(2024, 12, 31), lambda d: 100.0)
    with pytest.raises(ValueError):
        build_decision_context(
            "^IXIC",
            bars,
            asset_class="INDEX",
            shock_context={"point_in_time": True, "index_bias": {"^IXIC": "BEARISH"}},
        )


# ── End to end on fake graph and prices ───────────────────────────


def test_run_pit_scenario_trades_only_graph_exposures(fake_graph, spy):
    from backtesting.point_in_time import PIT_INDEX_SYMBOLS, run_pit_scenario

    shock = dt.date(2025, 1, 27)
    symbols = ["NVDA", "TSM", "AMD", "AVGO", "BABA", "JD", "BIDU", *PIT_INDEX_SYMBOLS]
    prices = _prices_for(
        symbols, dt.date(2024, 8, 1), dt.date(2025, 5, 5), {"NVDA": (shock, -0.17)}
    )

    result, ctx = asyncio.run(
        run_pit_scenario("deepseek_jan_2025", price_data=prices, edges=FAKE_EDGES)
    )

    assert _fake_exposed_as_of.calls[-1][:2] == (("NVDA",), shock)
    # AVGO's edge was filed after the shock; BABA/JD/BIDU are the legacy
    # hand-written beneficiaries. None of them is in the universe.
    assert set(ctx["directions"]) == {"NVDA", "TSM", "AMD"}
    assert set(spy) == {"NVDA", "TSM", "AMD", *PIT_INDEX_SYMBOLS}

    after = [c for c in spy["TSM"] if c.shock_magnitude != 0.0]
    assert after and all(c.is_victim and c.shock_magnitude < 0 for c in after)
    amd = [c for c in spy["AMD"] if c.shock_magnitude != 0.0]
    assert amd and all(c.is_beneficiary and c.shock_magnitude > 0 for c in amd)
    # V2 entry window: the graph tags stand until 30 calendar days after
    # the shock, then the scenario stops opening new graph trades.
    window = dt.timedelta(days=30)
    in_window = [c for c in spy["NVDA"] if c.as_of <= shock + window]
    late = [c for c in spy["NVDA"] if c.as_of > shock + window]
    assert in_window and all(c.is_victim for c in in_window)
    assert late and not any(c.is_victim or c.is_beneficiary for c in late)
    # No index bias: the legacy catalogue said ^IXIC BEARISH.
    assert {c.shock_bias for c in spy["^IXIC"]} == {""}
    assert result.metadata["mode"] == "point_in_time"


def test_pit_rerun_records_missing_prices_and_summary(fake_graph, spy, tmp_path):
    from backtesting import pit_rerun

    def loader(symbol, start, end):
        if symbol == "TSM":
            return []  # missing, must not be faked
        drops = {"NVDA": (dt.date(2025, 1, 27), -0.17), "BA": (dt.date(2019, 3, 11), -0.1)}
        return _prices_for([symbol], start, end, drops)[symbol]

    report = asyncio.run(
        pit_rerun.run_pit_rerun(
            edges=FAKE_EDGES,
            price_loader=loader,
            scenario_ids=["deepseek_jan_2025", "boeing_737max_2019"],
        )
    )
    json.dumps(report, default=str)  # serialisable

    rows = {r["scenario_id"]: r for r in report["scenarios"]}
    ds = rows["deepseek_jan_2025"]
    assert ds["status"] == "ok"
    assert "TSM" in ds["missing_prices"]
    assert "TSM" not in ds["traded_universe"]
    accs = {edge["accession"] for e in ds["exposures"] for edge in e["via"]}
    assert accs == {"0001-24-000001", "0002-24-000002"}
    assert ds["day0_center_move_pct"]["NVDA"] < -10
    assert rows["boeing_737max_2019"]["exposures"][0]["ticker"] == "SPR"

    s = report["summary"]
    assert s["n_ok"] == 2
    assert "non_overlapping" in s["all"] and "non_overlapping" in s["without_best_two"]
    assert report["rules"]["simulated_tracks"] == "off"


def test_summary_excludes_best_two_and_does_not_compound_overlaps():
    from backtesting.pit_rerun import summarise

    def row(sid, start, end, ret):
        return {
            "scenario_id": sid,
            "status": "ok",
            "shock_date": start,
            "end_date": end,
            "return_pct": ret,
            "pnl_usd": ret * 10_000,
            "costs_usd": 10.0,
            "n_trades": 2,
            "n_winners": 1,
        }

    rows = [
        row("a", "2020-01-01", "2020-04-01", 20.0),
        row("b", "2020-02-01", "2020-05-01", -5.0),  # overlaps a
        row("c", "2020-06-01", "2020-09-01", 15.0),
        row("d", "2021-01-01", "2021-04-01", -2.0),
        {"scenario_id": "e", "status": "no_prices", "shock_date": "2022-01-01"},
    ]
    s = summarise(rows)
    assert s["best_two"] == ["a", "c"]
    assert s["not_run"] == {"e": "no_prices"}
    assert s["all"]["n_scenarios"] == 4
    assert s["all"]["total_pnl_usd"] == pytest.approx(280_000)
    assert s["without_best_two"]["scenario_ids"] == ["b", "d"]
    assert s["without_best_two"]["mean_return_pct"] == pytest.approx(-3.5)
    nov = s["all"]["non_overlapping"]
    assert nov["included"] == ["a", "c", "d"]
    assert nov["skipped_overlapping"] == ["b"]
    assert nov["compounded_return_pct"] == pytest.approx((1.2 * 1.15 * 0.98 - 1) * 100)


def test_frame_to_bars_drops_nan_and_strips_timezone():
    import pandas as pd

    from backtesting.pit_rerun import _frame_to_bars

    idx = pd.DatetimeIndex(["2024-06-07", "2024-06-10", "2024-06-11"], tz="America/New_York")
    df = pd.DataFrame(
        {
            "Open": [1.0, 2.0, float("nan")],
            "High": [1.1, 2.1, 3.1],
            "Low": [0.9, 1.9, 2.9],
            "Close": [1.0, 2.0, float("nan")],
            "Volume": [10, float("nan"), 30],
        },
        index=idx,
    )
    bars = _frame_to_bars(df, "NVDA")
    assert [b.timestamp for b in bars] == [dt.datetime(2024, 6, 7), dt.datetime(2024, 6, 10)]
    assert bars[1].volume == 0


def test_cli_writes_json(fake_graph, spy, tmp_path, monkeypatch):
    from backtesting import pit_rerun

    def loader(symbol, start, end):
        return _prices_for([symbol], start, end)[symbol]

    monkeypatch.setattr(pit_rerun, "fetch_adjusted_bars", loader)
    out = tmp_path / "pit.json"
    assert pit_rerun.main(["--out", str(out), "--only", "boeing_737max_2019"]) == 0
    data = json.loads(out.read_text())
    assert data["mode"] == "point_in_time"
    assert [r["scenario_id"] for r in data["scenarios"]] == ["boeing_737max_2019"]


def test_pit_mode_fails_clearly_without_graph_module(monkeypatch):
    import graph_intelligence
    from backtesting.point_in_time import PointInTimeGraphMissing, load_pit_edges

    monkeypatch.setitem(sys.modules, "graph_intelligence.pit_graph", None)
    monkeypatch.delattr(graph_intelligence, "pit_graph", raising=False)
    with pytest.raises(PointInTimeGraphMissing):
        load_pit_edges()
