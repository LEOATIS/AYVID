"""Read-only connector lookups: exposure tracing, cited metrics, analog shocks (offline)."""

from __future__ import annotations

import json

import pytest

from backend.services import connector_service as svc
from backend.services.research_store import ResearchStore

ACCN = "0001046179-25-000010"
URL = "https://www.sec.gov/Archives/edgar/data/1046179/000104617925000010/"


def _instrument(sym: str, iid: str, tier: str = "LIVE_EDGAR_AND_LOCAL_OHLCV") -> dict:
    return {"instrument_id": iid, "symbol": sym, "local_symbol": sym, "name": f"{sym} Corp",
            "exchange": "NASDAQ", "currency": "USD", "country": "US", "data_tier": tier}


def _source(sid: str, **kw) -> dict:
    return {"source_id": sid, "provider": kw.pop("provider", "SEC_EDGAR"), "title": kw.pop("title", sid),
            "retrieved_at": "2026-12-01T00:00:00+00:00", "doc_type": kw.pop("doc_type", "10-K"), **kw}


def _edge(src: str, dst: str, dep: float | None, crit: float | None, sid: str, status: str = "EXTRACTED") -> dict:
    return {"edge_id": f"EDGE-{src}-{dst}", "src_symbol": src, "dst_symbol": dst,
            "relationship_type": "SUPPLIER", "revenue_dependency_pct": dep, "criticality_score": crit,
            "source_id": sid, "evidence_status": status}


def _obs(code: str, label: str, value: str, period: str, end: str, **kw) -> dict:
    return {"observation_id": f"OBS-TSM-{code}-{period}", "instrument_id": "US:NYSE:TSM",
            "metric_code": code, "metric_label": label, "value": value, "currency": "USD",
            "scale": kw.pop("scale", "MILLIONS"), "fiscal_period": period, "period_end": end,
            "as_of": end, "provider": "SEC_EDGAR", "basis": kw.pop("basis", "GAAP"),
            "status": kw.pop("status", "REPORTED"), **kw}


def _insert(store: ResearchStore, table: str, rows: list[dict]) -> None:
    for row in rows:  # rows differ in optional columns, so insert one by one
        store.insert(table, row)


@pytest.fixture
def store(tmp_path) -> ResearchStore:
    s = ResearchStore(tmp_path / "research.db")
    _insert(s, "instruments", [_instrument("TSM", "US:NYSE:TSM"), _instrument("NVDA", "US:NASDAQ:NVDA")])
    _insert(s, "source_documents", [
        _source("SRC-XBRL-A", title="TSM 10-K XBRL", canonical_url=URL, accession_no=ACCN,
                published_at="2025-04-17"),
        _source("SRC-GRAPH-SEED", provider="SUPPLY_CHAIN_GRAPH", doc_type="GRAPH_EDGE_AUDIT",
                canonical_url="graph_intelligence/tools/seed_supply_chain.py", is_fixture=1),
    ])
    _insert(s, "supply_chain_edges", [
        _edge("TSM", "NVDA", 60, 0.9, "SRC-XBRL-A"),           # 0.54
        _edge("TSM", "AAPL", 25, 0.8, "SRC-GRAPH-SEED", "INFERRED"),  # 0.20
        _edge("NVDA", "SMCI", 50, 0.6, "SRC-GRAPH-SEED", "INFERRED"),  # 0.54*0.30
        _edge("NVDA", "TSM", 90, 0.9, "SRC-GRAPH-SEED", "INFERRED"),   # cycle back to root
        _edge("ASML", "TSM", None, None, "SRC-GRAPH-SEED", "INFERRED"),  # upstream of TSM
    ])
    xbrl = lambda tag, raw: json.dumps({"xbrl_tag": tag, "accession": ACCN, "form": "20-F",  # noqa: E731
                                        "fy": 2024, "fp": "FY", "raw_value": raw, "unit": "USD"})
    rev = _obs("REVENUE", "Revenue", "90000.0", "FY2024", "2024-12-31", source_id="SRC-XBRL-A",
               inputs=xbrl("us-gaap:Revenues", 9e10))
    gp = _obs("GROSS_PROFIT", "Gross profit", "50000.0", "FY2024", "2024-12-31", source_id="SRC-XBRL-A",
              inputs=xbrl("us-gaap:GrossProfit", 5e10))
    old = _obs("REVENUE", "Revenue", "70000.0", "FY2023", "2023-12-31", source_id="SRC-XBRL-A",
               inputs=xbrl("us-gaap:Revenues", 7e10))
    gm = _obs("GROSS_MARGIN_PCT", "Gross margin", "55.56", "FY2024", "2024-12-31", scale="PERCENT",
              status="DERIVED", basis="DETERMINISTIC_CALC", source_id="SRC-XBRL-A",
              formula="Gross profit ÷ Revenue × 100",
              inputs=json.dumps([{"name": "Gross profit", "observation_id": gp["observation_id"]},
                                 {"name": "Revenue", "observation_id": rev["observation_id"]}]))
    _insert(s, "financial_observations", [old, rev, gp, gm])
    return s


# ── exposure ──────────────────────────────────────────────────────────
def test_exposure_ranks_by_propagated_score_and_cites_each_link(store):
    out = svc.trace_exposure(store, "tsm", shock="fab outage", max_hops=2)
    assert out["ticker"] == "TSM" and out["shock"] == "fab outage"
    ranked = [(c["ticker"], c["score"]) for c in out["companies"]]
    assert ranked == [("NVDA", 0.54), ("AAPL", 0.2), ("SMCI", 0.162)]
    nvda = out["companies"][0]
    assert nvda["links"][0]["source"]["accession_no"] == ACCN
    assert nvda["links"][0]["source"]["url"] == URL
    smci = out["companies"][2]
    assert smci["path"] == ["TSM", "NVDA", "SMCI"] and smci["hops"] == 2
    assert smci["evidence_status"] == "INFERRED"
    seed = smci["links"][1]["source"]
    assert seed["url"] is None and seed["locator"].endswith("seed_supply_chain.py") and seed["is_fixture"]
    assert "TSM" not in [c["ticker"] for c in out["companies"]]  # no cycle back to the root
    assert [e["from"] for e in out["depends_on"]] == ["NVDA", "ASML"]  # by criticality
    assert {s["source_id"] for s in out["sources"]} == {"SRC-XBRL-A", "SRC-GRAPH-SEED"}


def test_exposure_respects_hop_limit_and_validates_input(store):
    one = svc.trace_exposure(store, "TSM", max_hops=1)
    assert [c["ticker"] for c in one["companies"]] == ["NVDA", "AAPL"]
    with pytest.raises(svc.ConnectorError):
        svc.trace_exposure(store, "TSM", max_hops=4)
    with pytest.raises(svc.ConnectorError):
        svc.trace_exposure(store, "TSM; DROP TABLE")


def test_exposure_for_unknown_ticker_is_empty_not_an_error(store):
    out = svc.trace_exposure(store, "ZZZZ")
    assert out["companies"] == [] and out["instrument"] is None
    assert "No supply-chain edges" in out["notes"][0]


# ── metrics ───────────────────────────────────────────────────────────
def test_reported_metric_carries_xbrl_fact(store):
    out = svc.get_metric(store, "TSM", "revenue")
    assert (out["metric"], out["value"], out["period"], out["unit"]) == ("REVENUE", "90000.0", "FY2024", "USD millions")
    assert out["formula"] is None and out["method"] == "Reported value from SEC_EDGAR"
    assert out["notes"] == []
    [fact] = out["inputs"]
    assert fact["concept"] == "us-gaap:Revenues" and fact["accession_no"] == ACCN
    assert fact["filing_url"] == URL and fact["raw_value"] == 9e10


def test_derived_metric_expands_inputs_to_xbrl_facts(store):
    out = svc.get_metric(store, "TSM", "gross margin")
    assert out["metric"] == "GROSS_MARGIN_PCT" and out["unit"] == "%" and out["status"] == "DERIVED"
    assert out["formula"] == "Gross profit ÷ Revenue × 100"
    assert out["method"].startswith("Computed in code")
    assert [(f["name"], f["concept"], f["accession_no"]) for f in out["inputs"]] == [
        ("Gross profit", "us-gaap:GrossProfit", ACCN), ("Revenue", "us-gaap:Revenues", ACCN)]


def test_metric_period_selection_and_errors(store):
    assert svc.get_metric(store, "TSM", "REVENUE", "fy2023")["value"] == "70000.0"
    with pytest.raises(svc.ConnectorNotFound, match="FY2023, FY2024"):
        svc.get_metric(store, "TSM", "REVENUE", "FY2019")
    with pytest.raises(svc.ConnectorNotFound, match="available: .*REVENUE"):
        svc.get_metric(store, "TSM", "ebitda")
    with pytest.raises(svc.ConnectorNotFound, match="not in AYVID"):
        svc.get_metric(store, "ZZZZ", "REVENUE")


# ── analogs ───────────────────────────────────────────────────────────
HINDSIGHT_KEYS = {"beneficiary_tickers", "victim_tickers", "expected_direction", "causal_chain",
                  "moves", "summary", "exposure", "index_bias", "end_date"}


@pytest.fixture(scope="module")
def candidates() -> list[dict]:
    return svc.analog_candidates(svc.load_catalog_scenarios(), svc.load_live_cases())


def test_catalogs_load_and_hold_only_knowable_fields(candidates):
    assert sum(c["source"]["kind"] == "backtest_catalog" for c in candidates) == 20
    assert any(c["source"]["kind"] == "curated_live_case" for c in candidates)
    for cand in candidates:
        assert not HINDSIGHT_KEYS & set(cand)
        assert set(cand) == {"id", "title", "date", "center", "type", "source", "_text"}


def test_analogs_are_relevant_deterministic_and_hindsight_free(candidates):
    out = svc.find_analogs("Shipping route blocked, canal closure disrupts container supply", candidates)
    assert out["analogs"][0]["id"] in {"suez_canal_2021", "red_sea_2023"}
    assert out == svc.find_analogs("Shipping route blocked, canal closure disrupts container supply", candidates)
    for a in out["analogs"]:
        assert not HINDSIGHT_KEYS & set(a) and "_text" not in a
        assert 0 < a["similarity"] <= 1 and a["matched_terms"]
    ceo = svc.find_analogs("Nvidia CEO resigns", candidates, limit=2)["analogs"]
    assert ceo[0]["center"] == "NVDA" and ceo[0]["source"]["urls"]
    assert len(ceo) <= 2


def test_analogs_validate_description(candidates):
    with pytest.raises(svc.ConnectorError):
        svc.find_analogs("  ", candidates)
    assert svc.find_analogs("zzzz qqqq", candidates)["analogs"] == []
