"""Point-in-time (PIT) shock scenarios: what was knowable on day 0.

The legacy ``SHOCK_SCENARIOS`` catalogue in ``backtesting.engine`` carries
beneficiary and victim tickers, ``index_bias`` and ``expected_direction``
written per scenario after the fact. Feeding those into a backtest tells
the strategy which side of the trade won. This module replaces them.

For each of the same 20 scenarios a PIT run keeps only:

* the shock date (the day the event was public),
* the shocked center ticker(s) the event itself named, or a market proxy
  ETF when the event named no company,
* the shock's sign for the center (-1 bad news, +1 good news).

Everything else is derived by fixed rules declared here, before any run:

* **Exposed companies** come from ``graph_intelligence.pit_graph
  .exposed_as_of(centers, shock_date)``, which reads only supply-chain
  disclosures filed before the shock date.
* **Direction rule** (``RELATION_SIGN``): an exposed company moves in
  direction ``sign * RELATION_SIGN[relation]``, where relation is the
  exposed company's relation to the center. A supplier of a hurt center
  loses demand, a customer loses supply, a competitor gains share.
  Direction +1 makes it a beneficiary (bullish), -1 a victim (bearish).
  The center itself has direction ``sign``.
* **Magnitude rule**: an exposed ticker's shock magnitude on day d is
  ``direction * |move of the center(s) from the last close before the
  shock date to the close of d|`` (computed in the engine from bars up
  to d only). The center uses its own 5-day move, as before. Under the
  default rules (``PIT_RULES_V2``) only the part of the center's move in
  the shock's own direction counts, floored at zero, and graph exposures
  stop opening trades ``entry_window_days`` after the shock; see
  ``PitRules`` for every simulation rule and the V1 behaviour.
* **Window rule**: the trading window is the shock date plus
  ``PIT_HORIZON_DAYS`` calendar days for every scenario, not the
  hand-picked end dates of the legacy catalogue.
* **Index rule**: Track 1 trades the same ``PIT_INDEX_SYMBOLS`` in every
  scenario, with no index bias. The legacy per-scenario index lists
  (e.g. the FTSE puts in SVB) were chosen with hindsight.

``assert_point_in_time_context`` enforces this: the engine calls it when
``run_backtest(point_in_time=True)`` and refuses any context that carries
hand-written lists or whose lists do not follow from the exposures.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, replace
from typing import Any

PIT_HORIZON_DAYS = 91
PIT_WARMUP_DAYS = 150
PIT_INDEX_SYMBOLS: tuple[str, ...] = ("^GSPC", "^IXIC")

# Declared before any scenario is run. Keys are the exposed company's
# relation to the shocked center, as ``Exposure.relation`` reports it.
RELATION_SIGN: dict[str, int] = {
    "supplier": +1,  # sells to the center: a hurt center buys less
    "customer": +1,  # buys from the center: a hurt center ships less
    "competitor": -1,  # rival: a hurt center loses share to it
}


@dataclass(frozen=True)
class PitRules:
    """Trading and simulation rules for a point-in-time run.

    ``V1`` is the rule set behind the December 14 rerun. ``V2`` was written
    down and committed before any V2 run (see the git history of this
    file) and is the default. Each field can be switched alone, so
    ``pit_rerun --ablation`` shows what every change does on its own.

    * ``confirmed_center_move``: the magnitude an exposed ticker sees is
      the center's move *in the shock's direction* since the last
      pre-shock close, floored at zero. V1 used ``|move|``, so a center
      that had recovered past its pre-shock price (the shock reversed)
      still drove full-size "beneficiary" and "victim" signals.
    * ``fill_at_next_open``: an equity order decided on day T's close is
      filled at T+1's open, and a stop or target seen on T's close exits
      at T+1's open. V1 filled at the same close it decided on, which is
      not tradable.
    * ``risk_budget``: equity size is capped so a stop-out loses at most
      the orchestrator's ``max_risk_pct`` of Track 2 capital. V1 ignored
      ``max_risk_pct`` and sized on conviction alone, so a 3-ATR stop on a
      volatile name could lose several times the intended budget.
    * ``entry_window_days``: shock-driven entries are allowed only this
      many calendar days after the shock date (30 days, about the
      one-month horizon over which customer-supplier news is found to
      spread in Cohen and Frazzini, "Economic Links and Predictable
      Returns", 2008). V1 kept entering on the shock up to 91 days later.
    * ``short_victims``: the graph's victims can be shorted, mirroring the
      beneficiary long. V1 was long-only, so for the 16 negative shocks
      the graph's main call (exposed suppliers and customers fall) was
      never traded in its own direction.
    """

    name: str
    confirmed_center_move: bool = True
    fill_at_next_open: bool = True
    risk_budget: bool = True
    entry_window_days: int | None = 30
    short_victims: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "confirmed_center_move": self.confirmed_center_move,
            "fill_at_next_open": self.fill_at_next_open,
            "risk_budget": self.risk_budget,
            "entry_window_days": self.entry_window_days,
            "short_victims": self.short_victims,
        }


PIT_RULES_V1 = PitRules(
    name="v1",
    confirmed_center_move=False,
    fill_at_next_open=False,
    risk_budget=False,
    entry_window_days=None,
    short_victims=False,
)
PIT_RULES_V2 = PitRules(name="v2")

# One change at a time, from V1 to V2, in a fixed order.
PIT_ABLATION: tuple[PitRules, ...] = (
    PIT_RULES_V1,
    replace(PIT_RULES_V1, name="v1+confirmed_move", confirmed_center_move=True),
    replace(PIT_RULES_V1, name="v1+next_open_fills", fill_at_next_open=True),
    replace(PIT_RULES_V1, name="v1+risk_budget", risk_budget=True),
    replace(PIT_RULES_V1, name="v1+entry_window", entry_window_days=30),
    replace(PIT_RULES_V1, name="v1+short_victims", short_victims=True),
    replace(PIT_RULES_V2, name="v2_long_only", short_victims=False),
    PIT_RULES_V2,
)


# Keys a PIT shock context may hold, and nothing else.
_ALLOWED_KEYS = frozenset(
    {
        "point_in_time",
        "supply_chain_shock",
        "shock_source",
        "shock_tickers",
        "shock_date",
        "sign",
        "directions",
        "beneficiary_tickers",
        "victim_tickers",
        "exposures",
        "scenario_id",
    }
)
# Hand-written fields from the legacy catalogue. Present at all, even
# empty, means the caller passed the wrong kind of context.
_FORBIDDEN_KEYS = frozenset(
    {
        "causal_intel",
        "index_bias",
        "expected_direction",
        "shock_magnitude",
        "fx_targets",
        "commodity_targets",
        "crypto_targets",
        "etf_targets",
        "rates_targets",
    }
)


class PointInTimeViolation(ValueError):
    """A shock context carries information that was not knowable on day 0."""


class PointInTimeGraphMissing(RuntimeError):
    """``graph_intelligence.pit_graph`` is not available."""


@dataclass(frozen=True)
class PitScenario:
    scenario_id: str
    shock_date: dt.date
    centers: tuple[str, ...]
    sign: int
    note: str

    @property
    def end_date(self) -> dt.date:
        return self.shock_date + dt.timedelta(days=PIT_HORIZON_DAYS)


def _s(sid: str, day: str, centers: tuple[str, ...], sign: int, note: str) -> PitScenario:
    return PitScenario(sid, dt.date.fromisoformat(day), centers, sign, note)


# One row per legacy scenario id. The date is the day the event was
# public (for after-the-close news, the next session). Centers are what
# the event named on that day; where it named no company, a market proxy
# ETF stands in and the supply graph will return no exposures for it.
PIT_SCENARIOS: dict[str, PitScenario] = {
    s.scenario_id: s
    for s in (
        _s("us_china_tariff_2018", "2018-06-15", ("FXI",), -1,
           "USTR publishes the $50B China tariff list; China large caps as proxy"),
        _s("powell_pivot_q4_2018", "2018-10-03", ("SPY",), -1,
           "Powell: 'a long way from neutral'; US market proxy"),
        _s("boeing_737max_2019", "2019-03-10", ("BA",), -1,
           "Ethiopian Airlines 737 MAX crash (Sunday)"),
        _s("covid_crash_2020", "2020-02-24", ("SPY",), -1,
           "Italy outbreak weekend, first global selloff session; US market proxy"),
        _s("covid_recovery_2020", "2020-03-23", ("SPY",), +1,
           "Fed announces open-ended QE; US market proxy"),
        _s("suez_canal_2021", "2021-03-23", ("2603.TW",), -1,
           "Ever Given grounds in the Suez Canal; Evergreen Marine named as operator"),
        _s("ark_meltdown_2021", "2021-02-25", ("ARKK",), -1,
           "10-year yield spikes through 1.5%; long-duration growth proxy"),
        _s("china_tech_crackdown_2021", "2021-07-02", ("DIDI",), -1,
           "CAC opens cybersecurity review of DiDi"),
        _s("fed_hike_cycle_2022", "2022-01-05", ("QQQ",), -1,
           "Hawkish December FOMC minutes; Nasdaq-100 proxy"),
        _s("russia_ukraine_2022", "2022-02-24", ("RSX",), -1,
           "Russia invades Ukraine; Russia equity ETF proxy"),
        _s("semiconductor_2022", "2022-07-01", ("MU",), -1,
           "Micron guides far below consensus (after the 30 June close)"),
        _s("uk_mini_budget_2022", "2022-09-23", ("EWU",), -1,
           "Kwarteng mini-budget; UK equity ETF proxy"),
        _s("chatgpt_ai_rally_2023", "2023-01-23", ("MSFT",), +1,
           "Microsoft announces multi-year multi-billion investment in OpenAI"),
        _s("svb_collapse_2023", "2023-03-09", ("SIVB",), -1,
           "SVB announces loss on securities sale and capital raise"),
        _s("hamas_israel_2023", "2023-10-07", ("EIS",), -1,
           "Hamas attack on Israel (Saturday); Israel equity ETF proxy"),
        _s("red_sea_2023", "2023-12-15", ("MAERSK-B.CO",), -1,
           "Maersk pauses Red Sea transits after Houthi attacks"),
        _s("nvidia_blowout_2024", "2024-02-22", ("NVDA",), +1,
           "NVIDIA Q4 FY24 results (after the 21 Feb close)"),
        _s("yen_carry_unwind_2024", "2024-07-31", ("EWJ",), -1,
           "Bank of Japan raises rates; Japan equity ETF proxy"),
        _s("trump_election_rally_2024", "2024-11-06", ("IWM",), +1,
           "US election result; US small-cap proxy"),
        _s("deepseek_jan_2025", "2025-01-27", ("NVDA",), -1,
           "DeepSeek R1 efficiency claims hit US AI hardware"),
    )
}


# ── Graph access ──────────────────────────────────────────────────


def _pit_graph():
    try:
        from graph_intelligence import pit_graph
    except ImportError as exc:  # pragma: no cover - exercised in CI only
        raise PointInTimeGraphMissing(
            "point-in-time mode needs graph_intelligence.pit_graph "
            "(load_edges / exposed_as_of), which is not installed in this "
            f"checkout: {exc}"
        ) from exc
    for name in ("exposed_as_of", "load_edges"):
        if not hasattr(pit_graph, name):
            raise PointInTimeGraphMissing(f"graph_intelligence.pit_graph has no {name}()")
    return pit_graph


def load_pit_edges(path: Any | None = None) -> list[Any]:
    """Load the point-in-time edge list via ``pit_graph.load_edges``."""
    graph = _pit_graph()
    return graph.load_edges(path) if path is not None else graph.load_edges()


def exposures_for(spec: PitScenario, edges: list[Any] | None) -> list[Any]:
    """Exposures of ``spec.centers`` from disclosures filed before day 0."""
    graph = _pit_graph()
    return list(graph.exposed_as_of(list(spec.centers), spec.shock_date, edges=edges))


# ── Context building and checking ─────────────────────────────────


def _edge_dict(edge: Any) -> dict[str, Any]:
    filed = getattr(edge, "filed_at", None)
    return {
        "src": getattr(edge, "src", None),
        "dst": getattr(edge, "dst", None),
        "relation": getattr(edge, "relation", None),
        "weight": getattr(edge, "weight", None),
        "filed_at": filed.isoformat() if hasattr(filed, "isoformat") else filed,
        "form": getattr(edge, "form", None),
        "accession": getattr(edge, "accession", None),
        "source_url": getattr(edge, "source_url", None),
        "excerpt": getattr(edge, "excerpt", None),
    }


def _derive_directions(
    centers: tuple[str, ...] | list[str] | set[str],
    sign: int,
    exposures: list[dict[str, Any]],
) -> dict[str, int]:
    """Apply RELATION_SIGN. The strongest exposure wins when a ticker repeats."""
    directions: dict[str, int] = {c: sign for c in centers}
    best: dict[str, float] = {}
    for e in exposures:
        t = e["ticker"]
        if t in centers or e["relation"] not in RELATION_SIGN:
            continue
        score = float(e.get("score") or 0.0)
        if t not in best or score > best[t]:
            best[t] = score
            directions[t] = sign * RELATION_SIGN[e["relation"]]
    return directions


def build_pit_shock_context(spec: PitScenario, exposures: list[Any]) -> dict[str, Any]:
    """Build the engine's shock context from day-0 facts and the graph."""
    if spec.sign not in (-1, 1):
        raise PointInTimeViolation(f"{spec.scenario_id}: sign must be -1 or +1")
    exp_rows: list[dict[str, Any]] = []
    for e in exposures:
        rel = getattr(e, "relation", None)
        exp_rows.append(
            {
                "ticker": getattr(e, "ticker"),
                "hops": int(getattr(e, "hops", 0) or 0),
                "relation": rel,
                "score": float(getattr(e, "score", 0.0) or 0.0),
                "via": [_edge_dict(edge) for edge in getattr(e, "via", ()) or ()],
            }
        )
    directions = _derive_directions(spec.centers, spec.sign, exp_rows)
    for row in exp_rows:
        row["direction"] = directions.get(row["ticker"]) if row["relation"] in RELATION_SIGN else None
    return {
        "point_in_time": True,
        "scenario_id": spec.scenario_id,
        "supply_chain_shock": True,
        "shock_source": f"{spec.scenario_id} (point-in-time)",
        "shock_tickers": set(spec.centers),
        "shock_date": spec.shock_date.isoformat(),
        "sign": spec.sign,
        "directions": directions,
        "beneficiary_tickers": {t for t, d in directions.items() if d > 0},
        "victim_tickers": {t for t, d in directions.items() if d < 0},
        "exposures": exp_rows,
    }


def assert_point_in_time_context(ctx: dict[str, Any] | None) -> None:
    """Raise PointInTimeViolation unless ``ctx`` holds only day-0 facts.

    Checks, in order: the context was built for PIT mode; it has none of
    the hand-written legacy fields; every edge behind an exposure was
    filed before the shock date; and the direction map, beneficiary list
    and victim list are exactly what the declared rules derive from the
    centers, the sign and the exposures.
    """
    if not ctx or not ctx.get("point_in_time"):
        raise PointInTimeViolation(
            "point_in_time=True needs a shock context from "
            "backtesting.point_in_time.build_pit_shock_context"
        )
    present = sorted(k for k in _FORBIDDEN_KEYS if k in ctx)
    if present:
        raise PointInTimeViolation(
            f"point-in-time context carries hand-written fields: {', '.join(present)}"
        )
    unknown = sorted(set(ctx) - _ALLOWED_KEYS)
    if unknown:
        raise PointInTimeViolation(f"point-in-time context has unknown keys: {', '.join(unknown)}")
    sign = ctx.get("sign")
    if sign not in (-1, 1):
        raise PointInTimeViolation("point-in-time context needs sign -1 or +1")
    try:
        shock_date = dt.date.fromisoformat(str(ctx["shock_date"]))
    except (KeyError, ValueError) as exc:
        raise PointInTimeViolation("point-in-time context needs an ISO shock_date") from exc
    centers = set(ctx.get("shock_tickers") or ())
    if not centers:
        raise PointInTimeViolation("point-in-time context names no shocked center")
    exposures = list(ctx.get("exposures") or [])
    for row in exposures:
        for edge in row.get("via") or []:
            filed = edge.get("filed_at")
            if filed is None or dt.date.fromisoformat(str(filed)) >= shock_date:
                raise PointInTimeViolation(
                    f"exposure {row.get('ticker')} rests on an edge filed {filed}, "
                    f"not before the shock date {shock_date}"
                )
    expected = _derive_directions(centers, int(sign), exposures)
    if {k: int(v) for k, v in (ctx.get("directions") or {}).items()} != expected:
        raise PointInTimeViolation(
            "directions do not follow from the exposures under RELATION_SIGN"
        )
    if set(ctx.get("beneficiary_tickers") or ()) != {t for t, d in expected.items() if d > 0}:
        raise PointInTimeViolation("beneficiary list does not follow from the exposures")
    if set(ctx.get("victim_tickers") or ()) != {t for t, d in expected.items() if d < 0}:
        raise PointInTimeViolation("victim list does not follow from the exposures")


async def run_pit_scenario(
    scenario_id: str,
    *,
    price_data: dict[str, list[Any]],
    edges: list[Any] | None = None,
    context: dict[str, Any] | None = None,
    initial_equity: float = 1_000_000.0,
    rules: PitRules | None = None,
    **kwargs: Any,
) -> tuple[Any, dict[str, Any]]:
    """Run one scenario in point-in-time mode on the given prices.

    Returns ``(BacktestResult, shock_context)``. ``price_data`` must cover
    the centers, the exposed tickers and ``PIT_INDEX_SYMBOLS`` from
    ``PIT_WARMUP_DAYS`` before the shock date; anything missing is not
    traded. Nothing is appended to ``calibration/trade_outcomes.jsonl``.
    ``context`` reuses a context already built for this scenario; it is
    still checked by the engine.
    """
    from backtesting.engine import run_backtest

    spec = PIT_SCENARIOS[scenario_id]
    ctx = context if context is not None else build_pit_shock_context(
        spec, exposures_for(spec, edges)
    )
    tickers = sorted(ctx["directions"])
    result = await run_backtest(
        tickers=tickers,
        initial_equity=initial_equity,
        days=(spec.end_date - spec.shock_date).days,
        start_date=spec.shock_date.isoformat(),
        end_date=spec.end_date.isoformat(),
        shock_context=ctx,
        price_data=price_data,
        index_symbols=list(PIT_INDEX_SYMBOLS),
        point_in_time=True,
        pit_rules=rules or PIT_RULES_V2,
        **kwargs,
    )
    result.metadata = result.metadata or {}
    result.metadata.update(
        {
            "scenario": scenario_id,
            "mode": "point_in_time",
            "pit_note": spec.note,
            "pit_rules": (rules or PIT_RULES_V2).to_dict(),
        }
    )
    return result, ctx


__all__ = [
    "PIT_ABLATION",
    "PIT_HORIZON_DAYS",
    "PIT_INDEX_SYMBOLS",
    "PIT_RULES_V1",
    "PIT_RULES_V2",
    "PIT_SCENARIOS",
    "PIT_WARMUP_DAYS",
    "RELATION_SIGN",
    "PitRules",
    "PitScenario",
    "PointInTimeGraphMissing",
    "PointInTimeViolation",
    "assert_point_in_time_context",
    "build_pit_shock_context",
    "exposures_for",
    "load_pit_edges",
    "run_pit_scenario",
]
