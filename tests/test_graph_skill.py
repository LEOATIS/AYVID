"""Graph-skill event study and the rerun's new statistics, on synthetic data."""

# Fixtures are imported from test_point_in_time, which ruff reads as redefinition.
# ruff: noqa: F811

from __future__ import annotations

import asyncio
import datetime as dt

import pytest

from tests.test_point_in_time import (  # noqa: F401  (pytest fixtures)
    FAKE_EDGES,
    _bars,
    _prices_for,
    fake_graph,
    spy,
)

SHOCK = dt.date(2025, 1, 27)


def _flat(sym):
    return _bars(sym, dt.date(2024, 8, 1), dt.date(2025, 5, 5), lambda d: 100.0)


def test_name_returns_reaction_and_drift():
    from backtesting.graph_skill import name_returns

    def path(d):
        if d < SHOCK:
            return 100.0
        return 90.0 if d < SHOCK + dt.timedelta(days=14) else 80.0

    from shared.types import OHLCVBar

    def clean(sym, f):
        return [
            OHLCVBar(
                timestamp=b.timestamp,
                symbol=sym,
                open=f(b.timestamp.date()),
                high=f(b.timestamp.date()),
                low=f(b.timestamp.date()),
                close=f(b.timestamp.date()),
                volume=1,
            )
            for b in _flat(sym)
        ]

    out = name_returns(clean("X", path), clean("^GSPC", lambda d: 100.0), SHOCK)
    assert out["reaction"][0] == pytest.approx(-0.10)
    assert out["drift"][21] == pytest.approx(80 / 90 - 1)
    assert 0 not in out["drift"]


def test_sign_flip_p_small_for_consistent_calls_and_large_for_noise():
    from backtesting.graph_skill import sign_flip_p

    assert sign_flip_p([0.02] * 20) < 0.01
    noise = [0.02 if i % 2 else -0.02 for i in range(20)]
    assert sign_flip_p(noise) > 0.3


def test_cluster_bootstrap_keeps_clusters_whole():
    from backtesting.graph_skill import cluster_bootstrap_ci

    lo, hi = cluster_bootstrap_ci([[0.01, 0.01], [0.02], [0.03, 0.03, 0.03]])
    assert 0.01 - 1e-12 <= lo <= hi <= 0.03 + 1e-12
    assert cluster_bootstrap_ci([[0.01], [0.02]]) is None


def test_graph_skill_scores_a_correct_victim_call(fake_graph):
    from backtesting.graph_skill import run_graph_skill

    def loader(symbol, start, end):
        drops = {"NVDA": (SHOCK, -0.17), "TSM": (SHOCK, -0.08), "AMD": (SHOCK, 0.05)}
        return _prices_for([symbol], start, end, drops)[symbol]

    rep = run_graph_skill(
        edges=FAKE_EDGES, price_loader=loader, scenario_ids=["deepseek_jan_2025"]
    )
    by = {r["ticker"]: r for r in rep["names"]}
    # TSM is a victim (supplier of a hurt center) that fell: a right call.
    assert by["TSM"]["role"] == "graph" and by["TSM"]["direction"] == -1
    assert by["TSM"]["reaction"]["0"] > 0
    # AMD is a beneficiary (competitor) that rose: also right.
    assert by["AMD"]["direction"] == 1 and by["AMD"]["reaction"]["0"] > 0
    assert by["NVDA"]["role"] == "center"
    assert rep["stats"]["graph"]["reaction"]["0"]["n_names"] == 2
    assert rep["stats"]["graph"]["reaction"]["0"]["hit_rate_pct"] == 100.0


def test_bootstrap_mean_ci_is_seeded_and_ordered():
    from backtesting.pit_rerun import bootstrap_mean_ci

    vals = [-1.0, 0.5, 2.0, -0.3, 0.8]
    a = bootstrap_mean_ci(vals)
    assert a == bootstrap_mean_ci(vals)
    assert a[0] <= sum(vals) / len(vals) <= a[1]
    assert bootstrap_mean_ci([1.0, 2.0]) is None


def test_ablation_runs_every_variant_on_one_price_fetch(fake_graph, spy):
    from backtesting import pit_rerun
    from backtesting.point_in_time import PIT_ABLATION

    calls: list[str] = []

    def loader(symbol, start, end):
        calls.append(symbol)
        return _prices_for([symbol], start, end, {"NVDA": (SHOCK, -0.17)})[symbol]

    rep = asyncio.run(
        pit_rerun.run_ablation(
            edges=FAKE_EDGES, price_loader=loader, scenario_ids=["deepseek_jan_2025"]
        )
    )
    assert [v["variant"] for v in rep["variants"]] == [r.name for r in PIT_ABLATION]
    assert len(calls) == len(set(calls))  # fetched once, reused by every variant
    v2 = rep["reports"]["v2"]
    assert v2["rules"]["pit_rules"]["name"] == "v2"
    assert "by_strategy" in v2["summary"]["all"]
