"""Assemble the draft ShockBench dataset (no prices, no network).

One JSON object per shock event:
  event fields taken from backtesting/engine.py SHOCK_SCENARIOS (date, sign),
  a center chosen here from what was named on day 0 (see CENTERS), the
  companies exposed to that center as knowable on day 0 from
  graph_intelligence.pit_graph.exposed_as_of (filings filed strictly before
  the event date, each with its filing source), and realized-return columns
  left null for a separate price job to fill.

The scenarios' hand-picked beneficiary/victim lists are NOT used: they were
written with hindsight.

    python document/shockbench/scripts/build_shockbench.py
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import sys
from datetime import date
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT))

from graph_intelligence.pit_graph import (  # noqa: E402
    DEFAULT_EDGES_PATH,
    Edge,
    edge_to_dict,
    exposed_as_of,
    load_edges,
)

ENGINE_PATH = REPO_ROOT / "backtesting/engine.py"
OUT_PATH = REPO_ROOT / "document/shockbench/data/shockbench_v0_draft.jsonl"
MANIFEST_PATH = REPO_ROOT / "document/shockbench/data/manifest.json"
SCHEMA_VERSION = "0.1.0"
RETURN_WINDOWS = (1, 5, 20, 60)  # trading days after the event's reference close
MAX_HOPS = 2

SIGN = {"BEARISH": -1, "BULLISH": 1, "MIXED": 0, "NEUTRAL": 0}

# event_id -> (center tickers, center_kind, why this center was knowable on day 0)
#   company       the shock is about a named listed company
#   sector_proxy  the shock hits a group; center = the listed firms the day-0
#                 news named first (a proxy, filter these out for a strict run)
#   macro         rates / FX / politics with no company center; exposures empty
CENTERS: dict[str, tuple[list[str], str, str]] = {
    "us_china_tariff_2018": (["AAPL"], "sector_proxy", "Tariff news centred on Apple's China-assembled hardware"),
    "powell_pivot_q4_2018": ([], "macro", "Rate-path shock, no company center"),
    "boeing_737max_2019": (["BA"], "company", "Ethiopian Airlines 737 MAX crash, Boeing named"),
    "covid_crash_2020": (["DAL", "AAL"], "sector_proxy", "Travel collapse; US airlines first named"),
    "covid_recovery_2020": ([], "macro", "Fed liquidity shock, no company center"),
    "suez_canal_2021": (["MATX"], "sector_proxy", "Container-shipping disruption; US-listed container carrier"),
    "ark_meltdown_2021": ([], "macro", "Rates / duration rotation, no company center"),
    "china_tech_crackdown_2021": (["BABA", "JD", "BIDU"], "sector_proxy", "Regulators named China platform companies"),
    "fed_hike_cycle_2022": ([], "macro", "Rate-hike cycle, no company center"),
    "russia_ukraine_2022": ([], "macro", "Geopolitical / commodity shock, no SEC-filer center"),
    "semiconductor_2022": (["MU"], "sector_proxy", "Memory/consumer-chip demand reset; DRAM glut named"),
    "uk_mini_budget_2022": ([], "macro", "UK fiscal / gilt shock, no SEC-filer center"),
    "chatgpt_ai_rally_2023": (["NVDA"], "sector_proxy", "AI demand shock routed to the GPU supplier"),
    "svb_collapse_2023": (["SIVB"], "company", "SVB Financial run"),
    "hamas_israel_2023": ([], "macro", "Geopolitical shock, no company center"),
    "red_sea_2023": (["ZIM", "MATX"], "sector_proxy", "Shipping-route disruption; container carriers"),
    "nvidia_blowout_2024": (["NVDA"], "company", "NVIDIA earnings"),
    "yen_carry_unwind_2024": ([], "macro", "FX carry unwind, no company center"),
    "trump_election_rally_2024": ([], "macro", "US election, no company center"),
    "deepseek_jan_2025": (["NVDA"], "sector_proxy", "DeepSeek R1 efficiency claim hit the AI-capex chain at NVIDIA"),
}


def load_scenarios(path: Path = ENGINE_PATH) -> dict[str, dict]:
    """Read the SHOCK_SCENARIOS literal without importing the engine (numpy etc.)."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        target = node.target if isinstance(node, ast.AnnAssign) else (
            node.targets[0] if isinstance(node, ast.Assign) else None
        )
        if isinstance(target, ast.Name) and target.id == "SHOCK_SCENARIOS":
            return ast.literal_eval(node.value)
    raise RuntimeError(f"SHOCK_SCENARIOS not found in {path}")


def _null_returns() -> dict[str, None]:
    cols: dict[str, None] = {}
    for w in RETURN_WINDOWS:
        cols[f"ret_{w}d"] = None
        cols[f"abn_ret_{w}d"] = None
    return cols


def _via(edge: Edge) -> dict:
    return edge_to_dict(edge)


def build_events(scenarios: dict[str, dict], edges: list[Edge]) -> list[dict]:
    rows = []
    for event_id, sc in scenarios.items():
        if event_id not in CENTERS:
            raise KeyError(f"no center defined for scenario {event_id}")
        centers, kind, why = CENTERS[event_id]
        event_date = date.fromisoformat(sc["start_date"])
        direction = sc.get("causal_intel", {}).get("expected_direction", "MIXED")
        exposures = exposed_as_of(centers, event_date, edges, max_hops=MAX_HOPS) if centers else []
        rows.append(
            {
                "schema_version": SCHEMA_VERSION,
                "event_id": event_id,
                "name": sc.get("name", event_id),
                "event_date": event_date.isoformat(),
                "sign": SIGN.get(direction, 0),
                "center": centers,
                "center_kind": kind,
                "center_rationale": why,
                "graph_as_of": event_date.isoformat(),
                "center_returns": [{"ticker": c, **_null_returns()} for c in centers],
                "exposures": [
                    {
                        "ticker": x.ticker,
                        "hops": x.hops,
                        "relation": x.relation,
                        "score": x.score,
                        "via": [_via(e) for e in x.via],
                        **_null_returns(),
                    }
                    for x in exposures
                ],
            }
        )
    rows.sort(key=lambda r: (r["event_date"], r["event_id"]))
    return rows


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build the draft ShockBench JSONL (no prices).")
    ap.add_argument("--edges", type=Path, default=REPO_ROOT / DEFAULT_EDGES_PATH)
    ap.add_argument("--out", type=Path, default=OUT_PATH)
    ap.add_argument("--manifest", type=Path, default=MANIFEST_PATH)
    args = ap.parse_args(argv)

    edges = load_edges(args.edges) if args.edges.exists() else []
    events = build_events(load_scenarios(), edges)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8") as fh:
        for row in events:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    edges_sha = hashlib.sha256(args.edges.read_bytes()).hexdigest() if args.edges.exists() else None
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "events": len(events),
        "events_with_center": sum(1 for r in events if r["center"]),
        "events_with_exposures": sum(1 for r in events if r["exposures"]),
        "exposure_rows": sum(len(r["exposures"]) for r in events),
        "edges_file": str(args.edges.relative_to(REPO_ROOT)) if args.edges.is_relative_to(REPO_ROOT) else str(args.edges),
        "edges_sha256": edges_sha,
        "edges_count": len(edges),
        "max_hops": MAX_HOPS,
        "return_windows_trading_days": list(RETURN_WINDOWS),
        "returns_filled": False,
    }
    args.manifest.write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(manifest, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
