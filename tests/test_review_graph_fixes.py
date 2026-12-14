"""Regression tests for the graph / research review fixes.

Covers: seed edge direction (supplier → buyer), EDGAR full-text hits filtered to
the searched filer, EDGAR cache TTLs, growth-rate vs revenue-share parsing,
NULL-confidence seed edges in ``upsert_proposed_edge``, partner relationships in
the edge proposer, CI vs minimality conditioning sets, like-for-like gross
margin lows and year-over-year adjacency for growth.
"""

from __future__ import annotations

import asyncio
import importlib
import importlib.util
import os
import sys
import time
import types
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[1]


# ── 1. Seed edge direction ─────────────────────────────────────────────────
def test_seed_tuples_are_supplier_to_buyer() -> None:
    from graph_intelligence.tools.seed_supply_chain import GLOBAL_SUPPLY_CHAIN

    pairs = {(s, d) for s, d, _, _ in GLOBAL_SUPPLY_CHAIN}
    for supplier, buyer in [
        ("2317.TW", "AAPL"),  # Foxconn assembles for Apple
        ("DENSO", "TM"),
        ("GE", "BA"),
        ("PANASONIC", "TSLA"),
        ("INTC", "DELL"),
        ("PG", "WALMART"),
        ("TSM", "AAPL"),
        ("ASML", "TSM"),
    ]:
        assert (supplier, buyer) in pairs, (supplier, buyer)
        assert (buyer, supplier) not in pairs, (buyer, supplier)


@pytest.fixture(scope="module")
def seeded_store(tmp_path_factory: pytest.TempPathFactory):
    pytest.importorskip("numpy")
    from backend.services.research_seed import seed_research_db
    from backend.services.research_store import ResearchStore

    store = ResearchStore(tmp_path_factory.mktemp("seed") / "research.db")
    seed_research_db(store, force=True)
    return store


def test_seeded_supplier_edges_are_supplier_type(seeded_store) -> None:
    rows = seeded_store.query("SELECT * FROM supply_chain_edges WHERE source_id = 'SRC-GRAPH-SEED'")
    by_key = {(r["src_symbol"], r["dst_symbol"]): r for r in rows}
    for key in [("GE", "BA"), ("FDX", "AMZN"), ("ALBEMARLE", "TSLA"), ("2317.TW", "AAPL")]:
        assert by_key[key]["relationship_type"] == "SUPPLIER", key
    assert not any(r["relationship_type"] == "CUSTOMER" for r in rows)


def test_upstream_exposure_reads_as_supplier(seeded_store) -> None:
    from backend.services.research_orchestrator import ResearchOrchestrator, Run

    orch = ResearchOrchestrator(seeded_store)
    rows = orch._exposures(Run(query="q"), [{"symbol": "BA", "local_symbol": "BA"}], "GENERAL")
    up = {r["from"]: r for r in rows if r["direction"] == "UPSTREAM"}
    assert {"GE", "HON", "RTX"} <= set(up)
    assert up["GE"]["mechanism"].startswith("GE supplies BA")
    assert all(r["relationship_type"] in ("SUPPLIER", "COMMODITY_INPUT", "GEOGRAPHIC_CHOKEPOINT")
               for r in up.values())
    # Competitor edges (MSFT → GOOGL) are never shown as GOOGL's upstream dependency.
    rows = orch._exposures(Run(query="q"), [{"symbol": "GOOGL", "local_symbol": "GOOGL"}], "GENERAL")
    assert not [r for r in rows if r["direction"] == "UPSTREAM" and r["relationship_type"] == "COMPETITOR"]


# ── 2. EDGAR full-text hits must belong to the searched filer ─────────────
def test_fetch_recent_filings_keeps_only_own_cik(monkeypatch: pytest.MonkeyPatch) -> None:
    from data_primitives.extractors import sec_edgar

    hits = [
        {"_id": "0000999999-25-000001:other.htm",
         "_source": {"ciks": ["0000999999"], "adsh": "0000999999-25-000001", "form": "10-K",
                     "file_date": "2025-02-01", "display_names": ["Other Corp (OTH) (CIK 0000999999)"]}},
        {"_id": "0000320193-25-000010:aapl-10k.htm",
         "_source": {"ciks": ["0000320193"], "adsh": "0000320193-25-000010", "form": "10-K",
                     "file_date": "2025-11-01", "display_names": ["Apple Inc. (AAPL) (CIK 0000320193)"]}},
    ]
    seen: dict[str, Any] = {}

    class FakeResp:
        def raise_for_status(self) -> None: ...
        def json(self) -> dict[str, Any]:
            return {"hits": {"hits": hits}}

    class FakeClient:
        def __init__(self, *a: Any, **k: Any) -> None: ...
        async def __aenter__(self) -> FakeClient:
            return self
        async def __aexit__(self, *a: Any) -> bool:
            return False
        async def get(self, url: str, params: dict[str, Any] | None = None) -> FakeResp:
            seen["params"] = params
            return FakeResp()

    async def fake_lookup(ticker: str) -> str | None:
        return "0000320193" if ticker == "AAPL" else None

    monkeypatch.setattr(sec_edgar.httpx, "AsyncClient", FakeClient)
    monkeypatch.setattr(sec_edgar, "lookup_cik", fake_lookup)

    out = asyncio.run(sec_edgar.fetch_recent_filings("AAPL"))
    assert seen["params"]["ciks"] == "0000320193"
    assert len(out) == 1
    assert out[0]["accession"] == "0000320193-25-000010"
    assert out[0]["url"] == "https://www.sec.gov/Archives/edgar/data/320193/000032019325000010/aapl-10k.htm"
    assert out[0]["company_name"].startswith("Apple")
    # Unknown CIK: cannot attribute hits to the ticker, so nothing is returned.
    assert asyncio.run(sec_edgar.fetch_recent_filings("ZZZZ")) == []


# ── 3. Cache TTLs ──────────────────────────────────────────────────────────
def test_edgar_client_ttl_for_mutable_urls(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from graph_intelligence import pit_extract as pe

    sub = "https://data.sec.gov/submissions/CIK0000320193.json"
    doc = "https://www.sec.gov/Archives/edgar/data/320193/000032019325000010/a.htm"
    client = pe.EdgarClient(tmp_path)
    for url in (sub, doc):
        p = client.cache_path(url)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"old")
        old = time.time() - 2 * pe.MUTABLE_CACHE_TTL_S
        os.utime(p, (old, old))
    monkeypatch.setattr(client, "_fetch", lambda url: b"new")
    assert client.get(doc) == b"old"  # immutable archive: cached forever
    assert client.get(sub) == b"new"  # stale submissions JSON: refetched
    assert client.get(sub) == b"new"  # and now fresh
    offline = pe.EdgarClient(tmp_path, offline=True)
    p = offline.cache_path(sub)
    old = time.time() - 2 * pe.MUTABLE_CACHE_TTL_S
    os.utime(p, (old, old))
    assert offline.get(sub) == b"new"  # offline uses any cache


def test_sec_edgar_cik_cache_expires(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from data_primitives.extractors import sec_edgar

    path = tmp_path / "cik_cache.json"
    path.write_text('{"AAPL": "0000320193"}')
    monkeypatch.setattr(sec_edgar, "_CIK_CACHE_PATH", path)
    monkeypatch.setattr(sec_edgar, "_cik_map", None)
    assert sec_edgar._cik_cache_fresh()
    old = time.time() - 2 * sec_edgar._CIK_CACHE_TTL_S
    os.utime(path, (old, old))
    assert not sec_edgar._cik_cache_fresh()

    class Offline:
        def __init__(self, *a: Any, **k: Any) -> None: ...
        async def __aenter__(self) -> Offline:
            return self
        async def __aexit__(self, *a: Any) -> bool:
            return False
        async def get(self, *a: Any, **k: Any) -> Any:
            raise sec_edgar.httpx.HTTPError("offline")

    monkeypatch.setattr(sec_edgar.httpx, "AsyncClient", Offline)
    # Stale cache is still used when the refresh fails.
    assert asyncio.run(sec_edgar.lookup_cik("AAPL")) == "0000320193"


# ── 4. Growth rates are not revenue shares ────────────────────────────────
def test_growth_rate_is_not_customer_share() -> None:
    from graph_intelligence.pit_extract import NameResolver, extract_customers

    r = NameResolver.from_file()
    neg, _ = extract_customers(
        ["Apple revenue increased 45% year over year and Apple remains our largest customer."], "XYZ", r)
    assert [c for c in neg if c.weight is not None] == []
    pos, _ = extract_customers(["Apple accounted for 45% of our net revenue."], "XYZ", r)
    assert [(c.src, c.dst, c.weight) for c in pos] == [("XYZ", "AAPL", 0.45)]
    mixed, _ = extract_customers(
        ["Revenue from Apple grew 30% and Apple represented 20% of our net revenue."], "XYZ", r)
    assert [c.weight for c in mixed] == [0.2]


# ── 5. upsert_proposed_edge on a NULL-confidence seed edge ────────────────
def _load_neo4j_tools(monkeypatch: pytest.MonkeyPatch):
    for name in ("neo4j", "tenacity"):
        try:
            importlib.import_module(name)
        except ImportError:
            stub = types.ModuleType(name)
            if name == "neo4j":
                stub.AsyncDriver = object
                stub.AsyncGraphDatabase = object
            else:
                stub.retry = lambda *a, **k: (lambda f: f)
                for attr in ("retry_if_exception_type", "stop_after_attempt", "wait_exponential"):
                    setattr(stub, attr, lambda *a, **k: None)
            monkeypatch.setitem(sys.modules, name, stub)
    monkeypatch.delitem(sys.modules, "graph_intelligence.tools.neo4j_tools", raising=False)
    mod = importlib.import_module("graph_intelligence.tools.neo4j_tools")
    monkeypatch.setitem(sys.modules, "graph_intelligence.tools.neo4j_tools", mod)
    return mod


def test_upsert_proposed_edge_null_confidence_seed(monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("pydantic")
    nt = _load_neo4j_tools(monkeypatch)
    queries: list[str] = []

    class Result:
        def __init__(self, rec: dict[str, Any]) -> None:
            self.rec = rec
        async def single(self) -> dict[str, Any]:
            return self.rec

    class Session:
        async def __aenter__(self) -> Session:
            return self
        async def __aexit__(self, *a: Any) -> bool:
            return False
        async def run(self, q: str, **params: Any) -> Result:
            queries.append(q)
            if "OPTIONAL MATCH" in q:
                return Result({"exists": True, "conf": None, "method": None})
            return Result({"conf": None})

    class Driver:
        def session(self, **k: Any) -> Session:
            return Session()

    async def get_driver() -> Driver:
        return Driver()

    monkeypatch.setattr(nt, "get_driver", get_driver)
    state = asyncio.run(nt.upsert_proposed_edge("GE", "BA", source_filing="https://sec.gov/x"))
    assert state == {"created": False, "confidence_before": None, "confidence_after": None}
    assert "r IS NOT NULL AS exists" in queries[0]
    merge = queries[1]
    on_match = merge[merge.index("ON MATCH SET"):]
    assert "CASE WHEN r.confidence IS NULL THEN r.source_filing" in on_match


# ── 6. Partner relationships are not supply edges ─────────────────────────
def test_partner_relationship_skipped() -> None:
    from data_primitives.extractors import edge_proposer

    out = edge_proposer._walk_filing_payload({"supply_chain_dependencies": [
        {"entity": "Foxconn", "relationship": "partner"},
        {"entity": "TSMC", "relationship": "supplier"},
    ]}, "AAPL")
    assert [(o["src_raw"], o["dst_raw"]) for o in out] == [("TSMC", "AAPL")]


# ── 7. CI vs minimality conditioning sets; permutation benchmark ───────────
def _falsification():
    np = pytest.importorskip("numpy")
    path = REPO / "graph_intelligence/causal_falsification/falsification_tests.py"
    spec = importlib.util.spec_from_file_location("_ft_under_test", path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = mod  # dataclasses resolve annotations via sys.modules
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.modules.pop(spec.name, None)
    return mod, np


def test_ci_and_minimality_use_different_conditioning_sets() -> None:
    ft, np = _falsification()
    rng = np.random.default_rng(0)
    n = 600
    a = rng.standard_normal(n)
    b = 0.9 * a + 0.3 * rng.standard_normal(n)
    c = 0.9 * a + 0.3 * rng.standard_normal(n)  # C is caused by A, not by B
    data = {"A": a, "B": b, "C": c}
    # Candidate chain A → B → C (the true A → C edge is missing).
    rep = ft.run_all_tests([("A", "B"), ("B", "C")], data, benchmark_permutations=10)
    ci = {(v.src, v.dst): v for v in rep.ci_violations}
    unnecessary = {(m.src, m.dst) for m in rep.unnecessary_edges}
    # CI conditions on Pa(B) = {A}: B ⊥ C | A, so B → C is a CI violation ...
    assert ("B", "C") in ci and ci[("B", "C")].conditioning_set == ("A",)
    # ... while minimality conditions on Pa(C) minus B = {}: B and C are
    # marginally dependent, so the edge is not flagged as unnecessary.
    assert ("B", "C") not in unnecessary
    assert ci.keys() != unnecessary


def test_benchmark_uses_permutations(monkeypatch: pytest.MonkeyPatch) -> None:
    ft, np = _falsification()
    rng = np.random.default_rng(1)
    data = {k: rng.standard_normal(100) for k in "ABCD"}
    seen: list[list[tuple[str, str]]] = []
    real = ft._count_ci_violations

    def spy(edges, returns):
        seen.append(list(edges))
        return real(edges, returns)

    monkeypatch.setattr(ft, "_count_ci_violations", spy)
    ft.random_graph_benchmark([("A", "B"), ("C", "D")], data, permutations=25)
    for edges in seen[1:]:
        nodes = [x for e in edges for x in e]
        assert len(set(nodes)) == 4  # a bijective relabelling never merges nodes


# ── 8. Bear-case gross-margin low is like-for-like ─────────────────────────
def _obs(period: str, value: float, status: str = "REPORTED") -> dict[str, Any]:
    return {"observation_id": f"OBS-X-GM-{period}", "fiscal_period": period, "value": str(value),
            "status": status, "source_id": f"SRC-{period}", "scale": "PERCENT", "currency": None}


class _StubStore:
    def __init__(self, series: list[dict[str, Any]]) -> None:
        self.series = series
    def observations(self, iid: str, code: str | None = None) -> list[dict[str, Any]]:
        return self.series
    def get_source(self, sid: str) -> dict[str, Any]:
        return {"source_id": sid}
    def sources_for(self, iid: str) -> list[dict[str, Any]]:
        return []


def _bear_for(series: list[dict[str, Any]], latest: dict[str, Any]) -> list[dict[str, Any]]:
    from backend.services.research_orchestrator import ResearchOrchestrator, Run

    orch = ResearchOrchestrator.__new__(ResearchOrchestrator)
    orch.store = _StubStore(series)
    metrics = {"X": {"latest": {"GROSS_MARGIN_PCT": latest}, "refs": {"GROSS_MARGIN_PCT": "S1"},
                     "stale": {"is_stale": False}}}
    out = orch._synthesise(Run(query="q"), [{"instrument_id": "X", "symbol": "X", "local_symbol": "X"}],
                           "GENERAL", metrics, [], "q")
    return [b for b in out["bear"] if "Margins are not stable" in b["text"]]


def test_gross_margin_low_same_period_type_and_label() -> None:
    latest = _obs("FY2025", 70.0)
    # A weak quarter must not be compared with an annual margin.
    assert _bear_for([latest, _obs("Q1-FY2024", 50.0), _obs("FY2024", 68.0)], latest) == []
    derived_low = _obs("FY2023", 55.0, status="DERIVED")
    bear = _bear_for([latest, derived_low, _obs("Q1-FY2024", 40.0)], latest)
    assert len(bear) == 1 and "FY2023" in bear[0]["text"]
    assert bear[0]["epistemic"] == "CALCULATED"


# ── 9. Growth needs adjacent, same-type periods ───────────────────────────
def _fact(period: str, end: str | None, value: str) -> dict[str, Any]:
    return {"metric_code": "REVENUE", "currency": "USD", "scale": "MILLIONS", "value": value,
            "period": {"fiscal_period": period, "start": None, "end": end}}


def test_comparability_requires_prior_year() -> None:
    from backend.services.claim_verify import _comparability

    ok = [_fact("FY2025", "2025-01-26", "130"), _fact("FY2024", "2024-01-28", "60")]
    assert _comparability("growth_pct", ok) is None
    gap = [_fact("FY2025", "2025-01-26", "130"), _fact("FY2023", "2023-01-29", "27")]
    assert "not one year before" in (_comparability("growth_pct", gap) or "")
    mixed = [_fact("FY2025", "2025-01-26", "130"), _fact("Q4-FY2024", "2024-01-28", "22")]
    assert "period types" in (_comparability("growth_pct", mixed) or "")
    labels_only = [_fact("FY2025", None, "130"), _fact("FY2023", None, "27")]
    assert _comparability("growth_pct", labels_only)


def test_seed_derived_skips_non_adjacent_years(tmp_path: Path) -> None:
    from backend.services.research_seed import seed_derived
    from backend.services.research_store import ResearchStore, is_prior_year

    assert is_prior_year("2025-01-26", "2024-01-28")
    assert not is_prior_year("2025-01-26", "2023-01-29")
    store = ResearchStore(tmp_path / "r.db")
    store.insert("instruments", {
        "instrument_id": "US:TEST:X", "symbol": "X", "local_symbol": "X", "name": "X",
        "exchange": "TEST", "currency": "USD", "country": "US", "data_tier": "FULL",
    })
    rows = []
    for period, end, val in (("FY2022", "2022-01-30", "26"), ("FY2023", "2023-01-29", "27"),
                             ("FY2025", "2025-01-26", "130")):
        rows.append({
            "observation_id": f"OBS-X-REVENUE-{period}", "instrument_id": "US:TEST:X",
            "metric_code": "REVENUE", "metric_label": "Revenue", "value": val, "currency": "USD",
            "scale": "MILLIONS", "fiscal_period": period, "period_start": None, "period_end": end,
            "published_at": end, "as_of": end, "provider": "FIXTURE_FILING", "source_id": None,
            "basis": "REPORTED", "status": "REPORTED", "formula": None, "inputs": None,
        })
    store.insert_many("financial_observations", rows)
    seed_derived(store, ["US:TEST:X"])
    growth = {o["fiscal_period"] for o in store.observations("US:TEST:X", "REVENUE_GROWTH_PCT")}
    assert growth == {"FY2023"}  # FY2025 has no FY2024 to compare against
