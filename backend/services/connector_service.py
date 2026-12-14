"""Read-only lookups behind the Claude connector (``/api/v1/connector``).

Three questions, each answered from data AYVID already stores, with the
source of every link and every number attached:

* ``trace_exposure`` — who a shock at one company reaches through the
  supply-chain graph, ranked by the same dependency × criticality product the
  research pipeline uses.
* ``get_metric`` — one reported or derived figure with its formula and the
  XBRL facts (concept, value, period, accession, filing URL) it was built from.
* ``find_analogs`` — past shocks whose description resembles a new one, from
  the backtest catalog and the hand-checked live cases. Only facts knowable on
  the day are returned: date, center, type and source. No outcomes, no P&L.

Nothing here writes to the store or calls the network. The module only needs
the standard library and a ``ResearchStore``, so it is testable without the
web stack.
"""

from __future__ import annotations

import ast
import json
import math
import re
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from backend.services.research_store import ResearchStore

REPO_ROOT = Path(__file__).resolve().parents[2]
ENGINE_PATH = REPO_ROOT / "backtesting" / "engine.py"
LIVE_CASES_PATH = Path(__file__).with_name("live_cases.json")

MAX_HOPS = 3
MAX_COMPANIES = 25
FRONTIER_WIDTH = 12
DEFAULT_DEPENDENCY_PCT = 10.0
DEFAULT_CRITICALITY = 0.5

TICKER_RE = re.compile(r"^[A-Za-z0-9.\-^=]{1,15}$")


class ConnectorError(ValueError):
    """Bad input the caller can fix (mapped to HTTP 422)."""


class ConnectorNotFound(LookupError):
    """The ticker, metric or period is not in the store (mapped to HTTP 404)."""


# ── shared helpers ────────────────────────────────────────────────────
def _norm_ticker(ticker: str) -> str:
    t = (ticker or "").strip().upper()
    if not TICKER_RE.match(t):
        raise ConnectorError("ticker must be 1-15 characters of letters, digits, '.', '-', '^' or '='")
    return t


def find_instrument(store: ResearchStore, ticker: str) -> dict[str, Any] | None:
    rows = store.instruments_by_symbol(ticker)
    usable = [r for r in rows if r.get("data_tier") != "REFERENCE_ONLY"]
    return (usable or rows or [None])[0]


def _source_ref(source: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Citation for one source document. ``url`` is only set for web addresses."""
    if not source:
        return None
    url = source.get("canonical_url")
    is_web = isinstance(url, str) and url.startswith(("https://", "http://"))
    return {
        "source_id": source["source_id"],
        "title": source.get("title"),
        "provider": source.get("provider"),
        "doc_type": source.get("doc_type"),
        "accession_no": source.get("accession_no"),
        "url": url if is_web else None,
        "locator": None if is_web else (url or source.get("locator")),
        "published_at": source.get("published_at"),
        "is_fixture": bool(source.get("is_fixture")),
    }


# ── exposure ──────────────────────────────────────────────────────────
def trace_exposure(
    store: ResearchStore,
    ticker: str,
    *,
    shock: str | None = None,
    max_hops: int = 2,
    limit: int = MAX_COMPANIES,
) -> dict[str, Any]:
    """Companies reached by a shock at ``ticker``, ranked by propagated score.

    A hop's weight is ``revenue_dependency_pct / 100 × criticality_score`` and
    a path's score is the product of its hops, as in the research pipeline.
    ``shock`` is echoed back as context; it does not change any score.
    """
    if not 1 <= max_hops <= MAX_HOPS:
        raise ConnectorError(f"max_hops must be between 1 and {MAX_HOPS}")
    limit = max(1, min(limit, MAX_COMPANIES))
    sym_in = _norm_ticker(ticker)
    inst = find_instrument(store, sym_in)
    root = (inst.get("local_symbol") or inst["symbol"]) if inst else sym_in

    sources: dict[str, dict[str, Any] | None] = {}

    def cite(source_id: str | None) -> dict[str, Any] | None:
        if not source_id:
            return None
        if source_id not in sources:
            sources[source_id] = _source_ref(store.get_source(source_id))
        return sources[source_id]

    def link(edge: dict[str, Any], hop: int) -> dict[str, Any]:
        return {
            "edge_id": edge["edge_id"],
            "hop": hop,
            "from": edge["src_symbol"],
            "to": edge["dst_symbol"],
            "relation": edge["relationship_type"],
            "revenue_dependency_pct": edge.get("revenue_dependency_pct"),
            "criticality_score": edge.get("criticality_score"),
            "evidence_status": edge.get("evidence_status"),
            "uncertainty_note": edge.get("uncertainty_note"),
            "source": cite(edge.get("source_id")),
        }

    best: dict[str, dict[str, Any]] = {}
    frontier: list[tuple[str, list[dict[str, Any]], float]] = [(root, [], 1.0)]
    for hop in range(1, max_hops + 1):
        nxt: list[tuple[str, list[dict[str, Any]], float]] = []
        for sym, path, score in frontier:
            visited = {root, *(step["to"] for step in path)}
            for edge in store.edges_from(sym):
                dst = edge["dst_symbol"]
                if dst in visited:
                    continue
                dep = edge.get("revenue_dependency_pct")
                crit = edge.get("criticality_score")
                weight = (DEFAULT_DEPENDENCY_PCT if dep is None else dep) / 100 * (
                    DEFAULT_CRITICALITY if crit is None else crit
                )
                new_score = score * weight
                new_path = [*path, link(edge, hop)]
                nxt.append((dst, new_path, new_score))
                held = best.get(dst)
                if held is None or new_score > held["score"]:
                    best[dst] = {"score": new_score, "path": new_path}
        frontier = sorted(nxt, key=lambda x: -x[2])[:FRONTIER_WIDTH]

    ranked = sorted(best.items(), key=lambda kv: (-kv[1]["score"], len(kv[1]["path"]), kv[0]))
    companies = []
    for rank, (sym, hit) in enumerate(ranked[:limit], start=1):
        last = hit["path"][-1]
        companies.append({
            "rank": rank,
            "ticker": sym,
            "hops": len(hit["path"]),
            "relation": last["relation"],
            "score": round(hit["score"], 6),
            "evidence_status": _weakest([step["evidence_status"] for step in hit["path"]]),
            "path": [root, *(step["to"] for step in hit["path"])],
            "links": hit["path"],
        })

    upstream = [
        link(edge, 1)
        for edge in store.query(
            "SELECT * FROM supply_chain_edges WHERE dst_symbol = ? ORDER BY criticality_score DESC",
            (root,),
        )
    ][:limit]

    return {
        "ticker": root,
        "instrument": _instrument_ref(inst),
        "shock": shock,
        "max_hops": max_hops,
        "scoring": (
            "Score = product over the path of (revenue dependency % / 100) × criticality. "
            f"Missing values default to {DEFAULT_DEPENDENCY_PCT:g}% and {DEFAULT_CRITICALITY:g}. "
            "The shock text does not change scores."
        ),
        "companies": companies,
        "depends_on": upstream,
        "sources": [s for s in sources.values() if s],
        "notes": _exposure_notes(companies, upstream),
    }


_EVIDENCE_ORDER = {"EXTRACTED": 0, "INFERRED": 1, "HYPOTHESIS": 2}


def _weakest(statuses: Iterable[str | None]) -> str | None:
    known = [s for s in statuses if s]
    return max(known, key=lambda s: _EVIDENCE_ORDER.get(s, 3)) if known else None


def _instrument_ref(inst: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if not inst:
        return None
    return {k: inst.get(k) for k in ("instrument_id", "symbol", "name", "exchange", "country", "cik")}


def _exposure_notes(companies: list[dict[str, Any]], upstream: list[dict[str, Any]]) -> list[str]:
    notes = []
    if not companies and not upstream:
        notes.append("No supply-chain edges touch this ticker in AYVID's graph.")
    if any(c["evidence_status"] != "EXTRACTED" for c in companies):
        notes.append(
            "Some paths rest on INFERRED or HYPOTHESIS edges (curated estimates, not figures "
            "disclosed in a filing). Their source shows where the estimate came from."
        )
    return notes


# ── metrics ───────────────────────────────────────────────────────────
METRIC_ALIASES: dict[str, str] = {
    "SALES": "REVENUE",
    "REVENUES": "REVENUE",
    "TOTAL_REVENUE": "REVENUE",
    "GROSS_MARGIN": "GROSS_MARGIN_PCT",
    "OPERATING_MARGIN": "OPERATING_MARGIN_PCT",
    "OP_MARGIN": "OPERATING_MARGIN_PCT",
    "NET_MARGIN": "NET_MARGIN_PCT",
    "REVENUE_GROWTH": "REVENUE_GROWTH_PCT",
    "GROWTH": "REVENUE_GROWTH_PCT",
    "FCF": "FREE_CASH_FLOW",
    "FCF_MARGIN": "FCF_MARGIN_PCT",
    "EPS": "EPS_DILUTED",
    "DILUTED_EPS": "EPS_DILUTED",
    "DEBT": "LONG_TERM_DEBT",
    "CASH_AND_EQUIVALENTS": "CASH",
    "EQUITY": "STOCKHOLDERS_EQUITY",
    "SHAREHOLDERS_EQUITY": "STOCKHOLDERS_EQUITY",
    "OCF": "OPERATING_CASH_FLOW",
    "PRICE": "CLOSE_PRICE",
    "VOLATILITY": "REALIZED_VOL_ANN",
    "DRAWDOWN": "MAX_DRAWDOWN_PCT",
}


def _metric_key(text: str) -> str:
    return re.sub(r"[^A-Z0-9]+", "_", text.upper()).strip("_")


def resolve_metric(requested: str, observations: list[dict[str, Any]]) -> str:
    """Map a code, label or common alias onto a metric code present in ``observations``."""
    key = _metric_key(requested or "")
    if not key or len(key) > 64:
        raise ConnectorError("metric must be a metric code or name, e.g. REVENUE or 'gross margin'")
    available = {o["metric_code"]: o["metric_label"] for o in observations}
    by_label = {_metric_key(label): code for code, label in available.items()}
    for candidate in (key, METRIC_ALIASES.get(key), by_label.get(key)):
        if candidate and candidate in available:
            return candidate
    raise ConnectorNotFound(
        f"metric '{requested}' not available; available: {', '.join(sorted(available)) or 'none'}"
    )


def get_metric(
    store: ResearchStore, ticker: str, metric: str, period: str | None = None
) -> dict[str, Any]:
    """One figure with its unit, period, formula and the XBRL facts behind it."""
    sym = _norm_ticker(ticker)
    inst = find_instrument(store, sym)
    if inst is None:
        raise ConnectorNotFound(f"ticker {sym} is not in AYVID's research universe")
    observations = store.observations(inst["instrument_id"])
    code = resolve_metric(metric, observations)
    rows = [o for o in observations if o["metric_code"] == code]  # ordered by period_end
    if period and period.strip().lower() not in ("", "latest"):
        want = period.strip().upper()
        if len(want) > 32:
            raise ConnectorError("period must be a fiscal period such as FY2025 or Q2-FY2026")
        rows = [o for o in rows if o["fiscal_period"].upper() == want]
        if not rows:
            periods = sorted({o["fiscal_period"] for o in observations if o["metric_code"] == code})
            raise ConnectorNotFound(
                f"{code} has no value for period {want}; available: {', '.join(periods)}"
            )
    obs = rows[-1]

    sources: dict[str, dict[str, Any] | None] = {}

    def cite(source_id: str | None) -> dict[str, Any] | None:
        if not source_id:
            return None
        if source_id not in sources:
            sources[source_id] = _source_ref(store.get_source(source_id))
        return sources[source_id]

    derived = obs["status"] == "DERIVED"
    facts = _input_facts(store, obs, cite)
    return {
        "ticker": inst["symbol"],
        "instrument": _instrument_ref(inst),
        "metric": code,
        "label": obs["metric_label"],
        "value": obs["value"],
        "unit": _unit(obs),
        "scale": obs["scale"],
        "currency": obs.get("currency"),
        "period": obs["fiscal_period"],
        "period_start": obs.get("period_start"),
        "period_end": obs.get("period_end"),
        "as_of": obs.get("as_of"),
        "status": obs["status"],
        "basis": obs.get("basis"),
        "provider": obs.get("provider"),
        "formula": obs.get("formula") if derived else None,
        "method": "Computed in code from the inputs below" if derived
        else f"Reported value from {obs.get('provider')}",
        "inputs": facts,
        "source": cite(obs.get("source_id")),
        "sources": [s for s in sources.values() if s],
        "observation_id": obs["observation_id"],
        "notes": _metric_notes(obs, list(sources.values())),
    }


def _metric_notes(obs: Mapping[str, Any], sources: list[dict[str, Any] | None]) -> list[str]:
    notes = []
    if any(s and s.get("is_fixture") for s in sources):
        notes.append(
            "Some inputs come from AYVID's bundled fixture filings, not a live SEC XBRL pull; "
            "they carry no accession number."
        )
    if obs.get("status") == "STALE":
        notes.append("This value is marked STALE in AYVID's store.")
    return notes


def _unit(obs: Mapping[str, Any]) -> str:
    scale = obs["scale"]
    if scale == "PERCENT":
        return "%"
    if scale == "RATIO":
        return "ratio"
    cur = obs.get("currency") or ""
    return {"MILLIONS": f"{cur} millions", "BILLIONS": f"{cur} billions"}.get(scale, cur or "units").strip()


def _loads(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return None
    return value


def _fact(obs: Mapping[str, Any], cite: Any) -> dict[str, Any]:
    """An observation as a cited fact; XBRL detail when the observation came from XBRL."""
    meta = _loads(obs.get("inputs"))
    xbrl = meta if isinstance(meta, dict) and meta.get("xbrl_tag") else {}
    source = cite(obs.get("source_id"))
    return {
        "metric": obs.get("metric_code"),
        "concept": xbrl.get("xbrl_tag"),
        "value": obs.get("value"),
        "raw_value": xbrl.get("raw_value"),
        "unit": xbrl.get("unit") or _unit(obs),
        "period": obs.get("fiscal_period"),
        "period_end": obs.get("period_end"),
        "form": xbrl.get("form"),
        "accession_no": xbrl.get("accession") or (source or {}).get("accession_no"),
        "filing_url": (source or {}).get("url"),
        "source_id": obs.get("source_id"),
        "is_fixture": bool((source or {}).get("is_fixture")),
    }


def _input_facts(store: ResearchStore, obs: dict[str, Any], cite: Any) -> list[dict[str, Any]]:
    if obs["status"] != "DERIVED":
        return [_fact(obs, cite)]
    facts = []
    for item in _loads(obs.get("inputs")) or []:
        if not isinstance(item, dict):
            continue
        row = None
        if item.get("observation_id"):
            row = store.one(
                "SELECT * FROM financial_observations WHERE observation_id = ?",
                (item["observation_id"],),
            )
        if row is not None:
            facts.append({"name": item.get("name"), **_fact(row, cite)})
        else:  # input recorded inline only (e.g. price statistics)
            facts.append({
                "name": item.get("name"), "metric": item.get("metric_code"), "concept": None,
                "value": item.get("value"), "period": item.get("fiscal_period"),
                "accession_no": None, "filing_url": None, "source_id": item.get("source_id"),
            })
            cite(item.get("source_id"))
    return facts


# ── analog shocks ─────────────────────────────────────────────────────
_STOP = frozenset(
    "a an and are as at be by for from has have in into is it its of on or over the this to "
    "was were with after before amid new its their than that which who will 2018 2019 2020 "
    "2021 2022 2023 2024 2025 2026".split()
)
_TOKEN_RE = re.compile(r"[a-z0-9]+")


def _stem(tok: str) -> str:
    for suffix in ("ations", "ation", "ings", "ing", "ies", "ed", "es", "s"):
        if len(tok) > len(suffix) + 3 and tok.endswith(suffix):
            return tok[: -len(suffix)] + ("y" if suffix == "ies" else "")
    return tok


def tokens(text: str) -> set[str]:
    return {_stem(t) for t in _TOKEN_RE.findall((text or "").lower()) if t not in _STOP and len(t) > 1}


def load_catalog_scenarios(path: Path = ENGINE_PATH) -> dict[str, dict[str, Any]]:
    """``SHOCK_SCENARIOS`` from the backtest engine, read without importing it."""
    src = path.read_text()
    for node in ast.parse(src).body:
        target = getattr(node, "target", None) or (getattr(node, "targets", None) or [None])[0]
        value = getattr(node, "value", None)
        if isinstance(target, ast.Name) and target.id == "SHOCK_SCENARIOS" and value is not None:
            return ast.literal_eval(value)
    raise ConnectorNotFound("SHOCK_SCENARIOS not found in backtesting/engine.py")


def load_live_cases(path: Path = LIVE_CASES_PATH) -> list[dict[str, Any]]:
    return list(json.loads(path.read_text()).get("cases", []))


def analog_candidates(
    scenarios: Mapping[str, Mapping[str, Any]], cases: Iterable[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """Normalise both catalogs to knowable-at-the-time records plus the text they match on.

    Outcome fields (beneficiaries, victims, expected direction, causal chain,
    price moves, summaries that report moves) are left out of both.
    """
    out: list[dict[str, Any]] = []
    for sid, scen in scenarios.items():
        shock_type = (scen.get("causal_intel") or {}).get("shock_type")
        out.append({
            "id": sid,
            "title": scen.get("name"),
            "date": scen.get("start_date"),
            "center": None,
            "type": shock_type,
            "source": {"kind": "backtest_catalog", "ref": "backtesting/engine.py SHOCK_SCENARIOS"},
            "_text": " ".join(
                filter(None, [scen.get("name"), (shock_type or "").replace("_", " "),
                              scen.get("description"), sid.replace("_", " ")])
            ),
        })
    for case in cases:
        out.append({
            "id": case.get("id"),
            "title": case.get("title"),
            "date": case.get("event_date"),
            "center": case.get("root"),
            "type": case.get("kind"),
            "source": {
                "kind": "curated_live_case",
                "ref": "backend/services/live_cases.json",
                "urls": [s.get("url") for s in case.get("sources") or [] if s.get("url")],
            },
            "_text": " ".join(
                filter(None, [case.get("title"), case.get("kind"), case.get("short"), case.get("root")])
            ),
        })
    return out


def find_analogs(
    description: str, candidates: list[dict[str, Any]], *, limit: int = 5
) -> dict[str, Any]:
    """Rank candidates by cosine similarity of stemmed word sets. Deterministic."""
    text = (description or "").strip()
    if len(text) < 3:
        raise ConnectorError("description must be at least 3 characters")
    if len(text) > 2000:
        raise ConnectorError("description must be at most 2000 characters")
    limit = max(1, min(limit, 20))
    query = tokens(text)
    scored = []
    for cand in candidates:
        cand_tokens = tokens(cand["_text"])
        shared = query & cand_tokens
        if not shared:
            continue
        sim = len(shared) / math.sqrt(len(query) * len(cand_tokens))
        scored.append((sim, cand, shared))
    scored.sort(key=lambda x: (-x[0], -(int((x[1]["date"] or "0")[:4] or 0)), x[1]["id"] or ""))
    return {
        "description": text,
        "method": "Cosine similarity of stemmed word sets over title, type and catalog description.",
        "analogs": [
            {**{k: v for k, v in cand.items() if not k.startswith("_")},
             "similarity": round(sim, 4), "matched_terms": sorted(shared)}
            for sim, cand, shared in scored[:limit]
        ],
        "notes": [
            "Only facts knowable when each shock happened are returned: date, center, type, source. "
            "Outcomes and returns are deliberately left out.",
            "Backtest catalog entries record no single center company, so center is null for them.",
        ],
    }
