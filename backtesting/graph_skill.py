"""Does the point-in-time supply graph call the direction? An event study.

    python -m backtesting.graph_skill --out document/backtests/graph_skill.json

The Shock Lab P&L mixes two questions: does the graph say which companies
a shock helps or hurts, and does the trading layer (entries, stops, sizing)
turn that into money. This module answers the first one alone, with no
trading rules at all.

For every scenario in ``PIT_SCENARIOS`` the graph gives each exposed
company a direction (+1 beneficiary, -1 victim) from filings dated before
the shock. For each one we measure its return against the S&P 500
(``^GSPC``), signed by that direction, so a positive number means the graph
called it right:

* **reaction**: from the last close before the shock to the close
  ``h`` sessions after day 0 (day 0 = first session on or after the shock
  date). This includes the day-0 move, which nobody can trade after the
  fact, so it measures whether the call was right.
* **drift**: from the day-0 close to ``h`` sessions later. This is what a
  trader acting on the day-0 close could still capture.

Horizons are fixed here: 0 (day 0 alone, reaction only), 5, 21 and 63
sessions. Statistics per horizon:

* mean signed abnormal return, hit rate and a plain t statistic;
* a 95% interval from a bootstrap that resamples whole scenarios, because
  names hit by the same shock move together;
* a sign-flip permutation p value: under "the graph knows nothing", each
  name's direction is a coin flip. The one-sided p value is the share of
  random flips whose mean is at least the observed mean. It treats names
  as independent, so it is optimistic when names cluster; read it next to
  the bootstrap interval.

Centers (the companies the shock named) are reported apart from graph
exposures: their direction is the shock's own sign, known on day 0, so
they say nothing about the graph. Names with missing prices are listed and
left out; nothing is filled in.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import random
import statistics
from pathlib import Path
from typing import Any

from backtesting.pit_rerun import (
    PRICE_SOURCE,
    PriceLoader,
    _load_prices,
    caching_loader,
    fetch_adjusted_bars,
)
from backtesting.point_in_time import (
    PIT_SCENARIOS,
    build_pit_shock_context,
    exposures_for,
    load_pit_edges,
)
from shared.types import OHLCVBar

BENCHMARK = "^GSPC"
HORIZONS: tuple[int, ...] = (0, 5, 21, 63)
RESAMPLES = 10_000
SEED = 20261218
DEFAULT_OUT = Path("document/backtests/graph_skill.json")


def _closes(bars: list[OHLCVBar]) -> list[tuple[dt.date, float]]:
    return [(b.timestamp.date(), b.close) for b in bars if b.close > 0]


def _anchor_index(series: list[tuple[dt.date, float]], shock: dt.date) -> int | None:
    """Index of day 0 (first session on or after the shock), if a prior close exists."""
    for i, (d, _) in enumerate(series):
        if d >= shock:
            return i if i > 0 else None
    return None


def _ret(series: list[tuple[dt.date, float]], i0: int, i1: int) -> float | None:
    if i1 >= len(series) or i0 < 0:
        return None
    return series[i1][1] / series[i0][1] - 1.0


def name_returns(
    bars: list[OHLCVBar],
    bench: list[OHLCVBar],
    shock: dt.date,
    horizons: tuple[int, ...] = HORIZONS,
) -> dict[str, dict[int, float]]:
    """Abnormal reaction and drift returns for one name, by horizon.

    Sessions are counted on the name's own calendar; the benchmark is read
    on the same dates (its last close on or before each date).
    """
    s = _closes(bars)
    b = _closes(bench)
    i0 = _anchor_index(s, shock)
    out: dict[str, dict[int, float]] = {"reaction": {}, "drift": {}}
    if i0 is None or not b:
        return out

    def bench_at(day: dt.date) -> float | None:
        best = None
        for d, c in b:
            if d > day:
                break
            best = c
        return best

    for h in horizons:
        i1 = i0 + h
        if i1 >= len(s):
            continue
        pre, d0, d1 = s[i0 - 1], s[i0], s[i1]
        bp, b0, b1 = bench_at(pre[0]), bench_at(d0[0]), bench_at(d1[0])
        if None in (bp, b0, b1):
            continue
        out["reaction"][h] = (d1[1] / pre[1] - 1.0) - (b1 / bp - 1.0)
        if h > 0:
            out["drift"][h] = (d1[1] / d0[1] - 1.0) - (b1 / b0 - 1.0)
    return out


def _t_stat(x: list[float]) -> float | None:
    if len(x) < 3:
        return None
    sd = statistics.stdev(x)
    return statistics.mean(x) / (sd / len(x) ** 0.5) if sd > 0 else None


def cluster_bootstrap_ci(
    clusters: list[list[float]], *, resamples: int = RESAMPLES, seed: int = SEED
) -> list[float] | None:
    """95% percentile interval for the pooled mean, resampling whole clusters."""
    clusters = [c for c in clusters if c]
    if len(clusters) < 3:
        return None
    rng = random.Random(seed)
    means: list[float] = []
    for _ in range(resamples):
        pick = [rng.choice(clusters) for _ in clusters]
        flat = [v for c in pick for v in c]
        means.append(sum(flat) / len(flat))
    means.sort()
    return [means[int(0.025 * resamples)], means[min(int(0.975 * resamples), resamples - 1)]]


def sign_flip_p(
    values: list[float], *, resamples: int = RESAMPLES, seed: int = SEED
) -> float | None:
    """One-sided p value of the mean under random directions."""
    if len(values) < 3:
        return None
    rng = random.Random(seed)
    obs = sum(values) / len(values)
    mags = [abs(v) for v in values]
    hits = 0
    for _ in range(resamples):
        m = sum(v if rng.random() < 0.5 else -v for v in mags) / len(mags)
        hits += m >= obs
    return (hits + 1) / (resamples + 1)


def summarise(rows: list[dict[str, Any]], kind: str, h: int) -> dict[str, Any]:
    by_scen: dict[str, list[float]] = {}
    for r in rows:
        v = r[kind].get(h)
        if v is not None:
            by_scen.setdefault(r["scenario_id"], []).append(v)
    vals = [v for vs in by_scen.values() for v in vs]
    if not vals:
        return {"n_names": 0, "n_scenarios": 0}
    ci = cluster_bootstrap_ci(list(by_scen.values()))
    return {
        "n_names": len(vals),
        "n_scenarios": len(by_scen),
        "mean_signed_abnormal_pct": round(statistics.mean(vals) * 100, 3),
        "median_signed_abnormal_pct": round(statistics.median(vals) * 100, 3),
        "hit_rate_pct": round(sum(v > 0 for v in vals) / len(vals) * 100, 1),
        "t_stat": None if (t := _t_stat(vals)) is None else round(t, 2),
        "cluster_bootstrap_ci95_pct": None if ci is None else [round(c * 100, 3) for c in ci],
        "sign_flip_p_one_sided": None if (p := sign_flip_p(vals)) is None else round(p, 4),
    }


def run_graph_skill(
    *,
    edges: list[Any] | None = None,
    price_loader: PriceLoader = fetch_adjusted_bars,
    scenario_ids: list[str] | None = None,
    horizons: tuple[int, ...] = HORIZONS,
) -> dict[str, Any]:
    if edges is None:
        edges = load_pit_edges()
    loader = caching_loader(price_loader)
    rows: list[dict[str, Any]] = []
    missing: dict[str, list[str]] = {}
    no_exposures: list[str] = []
    for sid in scenario_ids or list(PIT_SCENARIOS):
        spec = PIT_SCENARIOS[sid]
        ctx = build_pit_shock_context(spec, exposures_for(spec, edges))
        names = sorted(ctx["directions"])
        if not set(names) - set(ctx["shock_tickers"]):
            no_exposures.append(sid)
        prices, miss = _load_prices([*names, BENCHMARK], spec, loader)
        if miss:
            missing[sid] = sorted(miss)
        bench = prices.get(BENCHMARK, [])
        for t in names:
            if t not in prices or not bench:
                continue
            d = int(ctx["directions"][t])
            rets = name_returns(prices[t], bench, spec.shock_date, horizons)
            rows.append(
                {
                    "scenario_id": sid,
                    "ticker": t,
                    "role": "center" if t in ctx["shock_tickers"] else "graph",
                    "direction": d,
                    "reaction": {h: d * v for h, v in rets["reaction"].items()},
                    "drift": {h: d * v for h, v in rets["drift"].items()},
                }
            )
    stats: dict[str, Any] = {}
    for role in ("graph", "center"):
        sub = [r for r in rows if r["role"] == role]
        stats[role] = {
            "reaction": {str(h): summarise(sub, "reaction", h) for h in horizons},
            "drift": {str(h): summarise(sub, "drift", h) for h in horizons if h > 0},
        }
    return {
        "generated_at": dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "benchmark": BENCHMARK,
        "horizons_sessions": list(horizons),
        "price_source": PRICE_SOURCE,
        "method": (
            "Signed abnormal return vs the benchmark: direction * (name return - "
            "benchmark return). reaction runs from the last pre-shock close, drift "
            "from the day-0 close. Bootstrap resamples scenarios; sign-flip p "
            f"uses {RESAMPLES} flips. Seed {SEED}."
        ),
        "scenarios_without_graph_exposures": no_exposures,
        "missing_prices": missing,
        "stats": stats,
        "names": [
            {
                **r,
                "reaction": {str(h): round(v * 100, 3) for h, v in r["reaction"].items()},
                "drift": {str(h): round(v * 100, 3) for h, v in r["drift"].items()},
            }
            for r in rows
        ],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--edges", type=Path, default=None, help="supply_edges_pit.jsonl path")
    ap.add_argument("--only", action="append", default=None, help="scenario id (repeatable)")
    args = ap.parse_args(argv)
    unknown = [s for s in (args.only or []) if s not in PIT_SCENARIOS]
    if unknown:
        ap.error(f"unknown scenario id(s): {', '.join(unknown)}")
    edges = load_pit_edges(args.edges) if args.edges else load_pit_edges()
    report = run_graph_skill(edges=edges, scenario_ids=args.only)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2, default=str) + "\n")
    for kind in ("reaction", "drift"):
        for h, s in report["stats"]["graph"][kind].items():
            if s.get("n_names"):
                print(
                    f"graph {kind:<8} h={h:>2}: n={s['n_names']:>3} "
                    f"mean {s['mean_signed_abnormal_pct']:+.2f}%  hit {s['hit_rate_pct']}%  "
                    f"CI95 {s['cluster_bootstrap_ci95_pct']}  p={s['sign_flip_p_one_sided']}"
                )
    print(f"Written to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
