"""Point-in-time rerun of the 20 historical shocks.

    python -m backtesting.pit_rerun --out document/backtests/pit_rerun.json

Every scenario runs in point-in-time mode (see ``backtesting.point_in_time``
for the rules): only the shock date, the shocked center(s) and the shock's
sign are taken from the scenario; exposed companies come from the
point-in-time supply graph; no hand-written beneficiaries, victims, index
bias or expected direction are used.

Prices are real, split- and dividend-adjusted daily bars (yfinance with
``auto_adjust=True``; OpenBB's yfinance provider with
``adjustment="splits_and_dividends"`` as fallback). A symbol with no bars
is recorded as missing and not traded; nothing is filled in. The fixed-move
FX / commodity / crypto / ETF / rates tracks never run in this mode.
Costs (commissions and slippage) are taken off every trade and the curve.

``calibration/priors.json`` is not used: it was fitted on outcomes from
these same windows (and mostly on the fixed-move tracks), so it would leak
their results back in. ``--priors`` can point at a file fitted on earlier
data.

Output: per-scenario results (every trade, losers included, costs,
exposures with the filing behind each edge, missing prices) and summary
statistics with and without the best two scenarios. Scenario windows can
overlap, so returns are not compounded across all of them; the
``non_overlapping`` block compounds only a chronological set of windows
that do not overlap. Each summary also carries a bootstrap 95% interval
for the mean scenario return (fixed seed, scenarios resampled whole) and a
per-strategy breakdown.

Rules: ``--rules v2`` (default) or ``--rules v1`` (the December 14 run).
``--ablation`` runs every ``PIT_ABLATION`` variant on the same prices and
writes one comparison report (default ``document/backtests/pit_ablation.json``).
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import math
import random
import statistics
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from backtesting.point_in_time import (
    PIT_ABLATION,
    PIT_HORIZON_DAYS,
    PIT_INDEX_SYMBOLS,
    PIT_RULES_V1,
    PIT_RULES_V2,
    PIT_SCENARIOS,
    PIT_WARMUP_DAYS,
    RELATION_SIGN,
    PitRules,
    PitScenario,
    build_pit_shock_context,
    exposures_for,
    load_pit_edges,
    run_pit_scenario,
)
from shared.logger import get_logger
from shared.types import OHLCVBar

log = get_logger("pit_rerun")

DEFAULT_OUT = Path("document/backtests/pit_rerun.json")
DEFAULT_ABLATION_OUT = Path("document/backtests/pit_ablation.json")
RULE_SETS: dict[str, PitRules] = {"v1": PIT_RULES_V1, "v2": PIT_RULES_V2}
BOOTSTRAP_RESAMPLES = 10_000
BOOTSTRAP_SEED = 20261218
PRICE_SOURCE = "yfinance auto_adjust=True (fallback: OpenBB yfinance splits_and_dividends)"

PriceLoader = Callable[[str, dt.date, dt.date], list[OHLCVBar]]


# ── Prices ────────────────────────────────────────────────────────


def _frame_to_bars(df: Any, symbol: str) -> list[OHLCVBar]:
    bars: list[OHLCVBar] = []
    if df is None or len(df) == 0:
        return bars
    cols = {str(c).lower(): c for c in df.columns}
    need = ("open", "high", "low", "close")
    if not all(k in cols for k in need):
        return bars
    for idx, row in df.iterrows():
        try:
            o, h, lo, c = (float(row[cols[k]]) for k in need)
        except (TypeError, ValueError):
            continue
        if not all(math.isfinite(x) for x in (o, h, lo, c)) or c <= 0:
            continue
        vol_raw = row[cols["volume"]] if "volume" in cols else 0
        try:
            vol = int(vol_raw) if math.isfinite(float(vol_raw)) else 0
        except (TypeError, ValueError):
            vol = 0
        ts = row[cols["date"]] if "date" in cols else idx
        ts = ts.to_pydatetime() if hasattr(ts, "to_pydatetime") else ts
        if isinstance(ts, dt.date) and not isinstance(ts, dt.datetime):
            ts = dt.datetime.combine(ts, dt.time())
        ts = ts.replace(tzinfo=None)
        bars.append(
            OHLCVBar(timestamp=ts, symbol=symbol, open=o, high=h, low=lo, close=c, volume=vol)
        )
    bars.sort(key=lambda b: b.timestamp)
    return bars


def fetch_adjusted_bars(symbol: str, start: dt.date, end: dt.date) -> list[OHLCVBar]:
    """Daily bars adjusted for splits and dividends; [] when unavailable."""
    try:
        import yfinance as yf

        df = yf.Ticker(symbol).history(
            start=start.isoformat(),
            end=(end + dt.timedelta(days=1)).isoformat(),
            interval="1d",
            auto_adjust=True,
            actions=False,
        )
        bars = _frame_to_bars(df, symbol)
        if bars:
            return bars
    except Exception as exc:  # network, delisted symbol, missing package
        log.info(f"yfinance had no bars for {symbol}: {exc}")
    try:
        from openbb import obb

        res = obb.equity.price.historical(
            symbol,
            start_date=start.isoformat(),
            end_date=end.isoformat(),
            provider="yfinance",
            adjustment="splits_and_dividends",
        )
        return _frame_to_bars(res.to_df(), symbol)
    except Exception as exc:
        log.info(f"OpenBB had no adjusted bars for {symbol}: {exc}")
    return []


def _load_prices(
    symbols: list[str], spec: PitScenario, loader: PriceLoader
) -> tuple[dict[str, list[OHLCVBar]], list[str]]:
    start = spec.shock_date - dt.timedelta(days=PIT_WARMUP_DAYS)
    end = spec.end_date + dt.timedelta(days=5)
    prices: dict[str, list[OHLCVBar]] = {}
    missing: list[str] = []
    for sym in symbols:
        try:
            bars = loader(sym, start, end) or []
        except Exception as exc:
            log.warning(f"price load failed for {sym}: {exc}")
            bars = []
        in_window = [b for b in bars if spec.shock_date <= b.timestamp.date() <= spec.end_date]
        if not in_window:
            missing.append(sym)
            continue
        prices[sym] = bars
    return prices, missing


def _day0_move(prices: dict[str, list[OHLCVBar]], spec: PitScenario) -> dict[str, float | None]:
    """Observed close-to-close move of each center on the first session >= shock date."""
    out: dict[str, float | None] = {}
    for c in spec.centers:
        bars = prices.get(c, [])
        before = [b for b in bars if b.timestamp.date() < spec.shock_date]
        after = [b for b in bars if b.timestamp.date() >= spec.shock_date]
        if before and after and before[-1].close > 0:
            out[c] = round((after[0].close / before[-1].close - 1) * 100, 3)
        else:
            out[c] = None
    return out


# ── Serialisation ─────────────────────────────────────────────────


def _role(ticker: str, ctx: dict[str, Any]) -> str:
    if ticker in ctx["shock_tickers"]:
        return "center"
    d = ctx["directions"].get(ticker)
    return "beneficiary" if d and d > 0 else "victim" if d and d < 0 else "none"


def _equity_trade_row(t: Any, ctx: dict[str, Any]) -> dict[str, Any]:
    side = t.signal.action.value if hasattr(t.signal.action, "value") else str(t.signal.action)
    return {
        "ticker": t.signal.ticker,
        "instrument": "equity",
        "side": side,
        "graph_role": _role(t.signal.ticker, ctx),
        "strategy": t.strategy_name,
        "entry_date": t.entry_date.date().isoformat(),
        "exit_date": t.exit_date.date().isoformat() if t.exit_date else None,
        "entry_price": round(t.entry_price, 4),
        "exit_price": round(t.exit_price, 4) if t.exit_price is not None else None,
        "shares": t.shares,
        "pnl_usd": round(t.pnl, 2),
        "costs_usd": round(t.costs_usd, 2),
        "pnl_pct": round(t.pnl_pct, 3),
        "exit_reason": t.exit_reason,
        "won": t.pnl > 0,
    }


def _fno_trade_row(ft: Any) -> dict[str, Any]:
    from backtesting.walkforward import instrument_label

    d = ft.details or {}
    return {
        "ticker": ft.underlying,
        "instrument": instrument_label(ft.instrument),
        "side": ft.direction,
        "position": d.get("position", ""),
        "strategy": ft.strategy,
        "entry_date": ft.entry_date.isoformat(),
        "exit_date": ft.exit_date.isoformat() if ft.exit_date else None,
        "lots": d.get("lots"),
        "contract": d.get("contract"),
        "capital_usd": round(ft.entry_cost, 2),
        "pnl_usd": round(ft.pnl, 2),
        "costs_usd": d.get("costs_usd"),
        "realized_r": d.get("realized_r"),
        "exit_reason": d.get("exit_reason", ""),
        "simulated": bool(d.get("simulated", False)),
        "won": ft.pnl > 0,
    }


def _scenario_row(
    spec: PitScenario,
    ctx: dict[str, Any] | None,
    prices: dict[str, list[OHLCVBar]],
    missing: list[str],
    result: Any | None,
    status: str,
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "scenario_id": spec.scenario_id,
        "note": spec.note,
        "shock_date": spec.shock_date.isoformat(),
        "end_date": spec.end_date.isoformat(),
        "centers": list(spec.centers),
        "sign": spec.sign,
        "status": status,
        "day0_center_move_pct": _day0_move(prices, spec),
        "missing_prices": sorted(missing),
        "exposures": [
            {k: e[k] for k in ("ticker", "relation", "hops", "score", "direction", "via")}
            for e in (ctx or {}).get("exposures", [])
        ],
    }
    if result is None:
        return row
    eq_trades = [_equity_trade_row(t, ctx) for t in result.trades if t.exit_date]
    fno_trades = [_fno_trade_row(ft) for ft in result.fno_trade_log if ft.exit_date]
    trades = sorted(eq_trades + fno_trades, key=lambda r: (r["entry_date"], r["ticker"]))
    tx = (result.extra_stats or {}).get("transaction_costs", {}) or {}
    row.update(
        {
            "traded_universe": sorted(t for t in prices if t not in PIT_INDEX_SYMBOLS),
            "initial_equity": result.initial_equity,
            "final_equity": round(result.final_equity, 2),
            "return_pct": round(result.total_return_pct, 4),
            "pnl_usd": round(result.final_equity - result.initial_equity, 2),
            "costs_usd": round(float(tx.get("total_costs_usd", 0.0)), 2),
            "max_drawdown_pct": round(result.max_drawdown_pct, 3),
            "sharpe": round(result.sharpe_ratio, 3),
            "n_trades": len(trades),
            "n_winners": sum(1 for t in trades if t["won"]),
            "n_losers": sum(1 for t in trades if not t["won"]),
            "trades": trades,
            "equity_curve": result.equity_curve,
        }
    )
    return row


# ── Summary ───────────────────────────────────────────────────────


def bootstrap_mean_ci(
    values: list[float],
    *,
    resamples: int = BOOTSTRAP_RESAMPLES,
    seed: int = BOOTSTRAP_SEED,
    level: float = 0.95,
) -> list[float] | None:
    """Percentile bootstrap interval for the mean (None below 3 values)."""
    if len(values) < 3:
        return None
    rng = random.Random(seed)
    n = len(values)
    means = sorted(sum(rng.choice(values) for _ in range(n)) / n for _ in range(resamples))
    lo = means[int((1 - level) / 2 * resamples)]
    hi = means[min(int((1 + level) / 2 * resamples), resamples - 1)]
    return [round(lo, 4), round(hi, 4)]


def _by_strategy(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        for t in r.get("trades", []):
            s = out.setdefault(t["strategy"] or "unknown", {"n_trades": 0, "pnl_usd": 0.0, "wins": 0})
            s["n_trades"] += 1
            s["pnl_usd"] += t["pnl_usd"]
            s["wins"] += 1 if t["won"] else 0
    for s in out.values():
        s["pnl_usd"] = round(s["pnl_usd"], 2)
        s["win_rate_pct"] = round(s.pop("wins") / s["n_trades"] * 100, 1)
    return dict(sorted(out.items()))


def _stats(rows: list[dict[str, Any]]) -> dict[str, Any]:
    rets = [r["return_pct"] for r in rows]
    n_trades = sum(r["n_trades"] for r in rows)
    winners = sum(r["n_winners"] for r in rows)
    return {
        "n_scenarios": len(rows),
        "scenario_ids": [r["scenario_id"] for r in rows],
        "mean_return_pct": round(statistics.mean(rets), 4) if rets else 0.0,
        "median_return_pct": round(statistics.median(rets), 4) if rets else 0.0,
        "pct_positive": round(sum(1 for x in rets if x > 0) / len(rets) * 100, 1) if rets else 0.0,
        "worst_return_pct": round(min(rets), 4) if rets else 0.0,
        "best_return_pct": round(max(rets), 4) if rets else 0.0,
        # Each scenario starts from the same capital, so dollar P&L adds up
        # without compounding.
        "total_pnl_usd": round(sum(r["pnl_usd"] for r in rows), 2),
        "total_costs_usd": round(sum(r["costs_usd"] for r in rows), 2),
        "n_trades": n_trades,
        "trade_win_rate_pct": round(winners / n_trades * 100, 1) if n_trades else 0.0,
        # Scenarios are resampled whole, so trades inside one scenario stay
        # together. An interval that spans zero is no evidence of an edge.
        "mean_return_ci95_pct": bootstrap_mean_ci(rets),
        "by_strategy": _by_strategy(rows),
    }


def _non_overlapping(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Compound a chronological, non-overlapping subset of windows.

    Greedy by shock date: a scenario is taken when its window starts after
    the last taken window ends; otherwise it is listed as skipped.
    """
    taken: list[dict[str, Any]] = []
    skipped: list[str] = []
    last_end: dt.date | None = None
    for r in sorted(rows, key=lambda x: x["shock_date"]):
        start = dt.date.fromisoformat(r["shock_date"])
        if last_end is not None and start <= last_end:
            skipped.append(r["scenario_id"])
            continue
        taken.append(r)
        last_end = dt.date.fromisoformat(r["end_date"])
    growth = 1.0
    for r in taken:
        growth *= 1.0 + r["return_pct"] / 100.0
    return {
        "included": [r["scenario_id"] for r in taken],
        "skipped_overlapping": skipped,
        "compounded_return_pct": round((growth - 1.0) * 100, 4),
    }


def summarise(rows: list[dict[str, Any]]) -> dict[str, Any]:
    ok = [r for r in rows if r["status"] == "ok"]
    best_two = sorted(ok, key=lambda r: r["return_pct"], reverse=True)[:2]
    best_ids = {r["scenario_id"] for r in best_two}
    rest = [r for r in ok if r["scenario_id"] not in best_ids]
    return {
        "n_scenarios": len(rows),
        "n_ok": len(ok),
        "not_run": {r["scenario_id"]: r["status"] for r in rows if r["status"] != "ok"},
        "best_two": [r["scenario_id"] for r in best_two],
        "all": {**_stats(ok), "non_overlapping": _non_overlapping(ok)},
        "without_best_two": {**_stats(rest), "non_overlapping": _non_overlapping(rest)},
    }


# ── Runner ────────────────────────────────────────────────────────


async def run_pit_rerun(
    *,
    edges: list[Any] | None = None,
    price_loader: PriceLoader = fetch_adjusted_bars,
    initial_equity: float = 1_000_000.0,
    scenario_ids: list[str] | None = None,
    priors_path: Path | None = None,
    rules: PitRules = PIT_RULES_V2,
) -> dict[str, Any]:
    from graph_intelligence.agents.strategy_orchestrator import priors_override

    if edges is None:
        edges = load_pit_edges()
    ids = scenario_ids or list(PIT_SCENARIOS)
    rows: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory() as tmp:
        priors = priors_path or Path(tmp) / "no_priors.json"  # absent file → no priors
        with priors_override(priors):
            for sid in ids:
                spec = PIT_SCENARIOS[sid]
                ctx = build_pit_shock_context(spec, exposures_for(spec, edges))
                symbols = sorted(ctx["directions"]) + list(PIT_INDEX_SYMBOLS)
                prices, missing = _load_prices(symbols, spec, price_loader)
                if not prices:
                    rows.append(_scenario_row(spec, ctx, prices, missing, None, "no_prices"))
                    continue
                try:
                    result, ctx = await run_pit_scenario(
                        sid,
                        price_data=prices,
                        context=ctx,
                        initial_equity=initial_equity,
                        rules=rules,
                    )
                except Exception as exc:
                    log.warning(f"{sid} failed: {exc}")
                    rows.append(
                        _scenario_row(spec, ctx, prices, missing, None, f"failed: {exc}")
                    )
                    continue
                rows.append(_scenario_row(spec, ctx, prices, missing, result, "ok"))
                log.info(
                    f"{sid}: {rows[-1]['return_pct']:+.2f}% "
                    f"({rows[-1]['n_trades']} trades, missing={missing})"
                )
    return {
        "generated_at": dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "mode": "point_in_time",
        "rules": {
            "relation_sign": RELATION_SIGN,
            "horizon_days": PIT_HORIZON_DAYS,
            "warmup_days": PIT_WARMUP_DAYS,
            "index_symbols": list(PIT_INDEX_SYMBOLS),
            "direction": "sign * relation_sign[relation]; center gets sign",
            "magnitude": (
                "direction * max(0, sign * center move since last pre-shock close)"
                if rules.confirmed_center_move
                else "direction * |center move since last pre-shock close|"
            )
            + ", as of each day",
            "pit_rules": rules.to_dict(),
            "simulated_tracks": "off",
            "priors": str(priors_path) if priors_path else "none",
        },
        "price_source": PRICE_SOURCE,
        "initial_equity": initial_equity,
        "summary": summarise(rows),
        "scenarios": rows,
    }


def caching_loader(loader: PriceLoader) -> PriceLoader:
    """Fetch each (symbol, start, end) once, so every variant sees the same bars."""
    cache: dict[tuple[str, dt.date, dt.date], list[OHLCVBar]] = {}

    def load(symbol: str, start: dt.date, end: dt.date) -> list[OHLCVBar]:
        key = (symbol, start, end)
        if key not in cache:
            cache[key] = loader(symbol, start, end)
        return cache[key]

    return load


async def run_ablation(
    *,
    edges: list[Any] | None = None,
    price_loader: PriceLoader = fetch_adjusted_bars,
    initial_equity: float = 1_000_000.0,
    scenario_ids: list[str] | None = None,
    priors_path: Path | None = None,
    variants: tuple[PitRules, ...] = PIT_ABLATION,
) -> dict[str, Any]:
    """Run every rule variant on the same prices and compare summaries."""
    if edges is None:
        edges = load_pit_edges()
    loader = caching_loader(price_loader)
    out: list[dict[str, Any]] = []
    reports: dict[str, dict[str, Any]] = {}
    for rules in variants:
        rep = await run_pit_rerun(
            edges=edges,
            price_loader=loader,
            initial_equity=initial_equity,
            scenario_ids=scenario_ids,
            priors_path=priors_path,
            rules=rules,
        )
        reports[rules.name] = rep
        s = rep["summary"]
        out.append(
            {
                "variant": rules.name,
                "rules": rules.to_dict(),
                "n_ok": s["n_ok"],
                "all": s["all"],
                "without_best_two": {
                    k: s["without_best_two"][k]
                    for k in ("mean_return_pct", "total_pnl_usd", "mean_return_ci95_pct")
                },
            }
        )
    return {
        "generated_at": dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "mode": "point_in_time_ablation",
        "note": (
            "Same prices, graph and scenarios for every variant. v1 is the "
            "December 14 rule set; v2 is the default, committed before any "
            "v2 run. Each v1+X row switches on one V2 rule alone."
        ),
        "price_source": PRICE_SOURCE,
        "initial_equity": initial_equity,
        "variants": out,
        "reports": reports,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--edges", type=Path, default=None, help="supply_edges_pit.jsonl path")
    ap.add_argument("--only", action="append", default=None, help="scenario id (repeatable)")
    ap.add_argument("--initial-equity", type=float, default=1_000_000.0)
    ap.add_argument("--priors", type=Path, default=None, help="priors.json fitted on earlier data")
    ap.add_argument("--rules", choices=sorted(RULE_SETS), default="v2", help="rule set (default v2)")
    ap.add_argument(
        "--ablation", action="store_true", help="run every PIT_ABLATION variant and compare"
    )
    args = ap.parse_args(argv)

    unknown = [s for s in (args.only or []) if s not in PIT_SCENARIOS]
    if unknown:
        ap.error(f"unknown scenario id(s): {', '.join(unknown)}")
    edges = load_pit_edges(args.edges) if args.edges else load_pit_edges()
    if args.ablation:
        out = args.out if args.out != DEFAULT_OUT else DEFAULT_ABLATION_OUT
        abl = asyncio.run(
            run_ablation(
                edges=edges,
                price_loader=fetch_adjusted_bars,
                initial_equity=args.initial_equity,
                scenario_ids=args.only,
                priors_path=args.priors,
            )
        )
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(abl, indent=2, default=str) + "\n")
        for v in abl["variants"]:
            a = v["all"]
            print(
                f"{v['variant']:<26} trades {a['n_trades']:>4}  "
                f"mean {a['mean_return_pct']:+.3f}%  CI95 {a['mean_return_ci95_pct']}  "
                f"P&L ${a['total_pnl_usd']:,.0f}"
            )
        print(f"Written to {out}")
        return 0
    report = asyncio.run(
        run_pit_rerun(
            edges=edges,
            price_loader=fetch_adjusted_bars,
            initial_equity=args.initial_equity,
            scenario_ids=args.only,
            priors_path=args.priors,
            rules=RULE_SETS[args.rules],
        )
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2, default=str) + "\n")
    s = report["summary"]
    print(
        f"{s['n_ok']}/{s['n_scenarios']} scenarios run. "
        f"All: mean {s['all']['mean_return_pct']:+.2f}%, "
        f"P&L ${s['all']['total_pnl_usd']:,.0f}. "
        f"Without best two ({', '.join(s['best_two'])}): "
        f"mean {s['without_best_two']['mean_return_pct']:+.2f}%, "
        f"P&L ${s['without_best_two']['total_pnl_usd']:,.0f}. "
        f"Written to {args.out}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
