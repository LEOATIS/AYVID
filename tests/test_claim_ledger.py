"""Claim ledger + citation verifier (hermetic: no network, canned companyfacts)."""

from __future__ import annotations

import copy
import json
import sqlite3
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from backend.services.claim_ledger import (
    build_ledger,
    entry_hash,
    load_ledger,
    record_ledger,
)
from backend.services.claim_verify import (
    CompanyFacts,
    VerifyUnavailable,
    recompute,
    sentence_numbers,
    verify_ledger,
)
from backend.services.research_store import Actor, ResearchStore

NVDA = "US:NASDAQ:NVDA"
AMD = "US:NASDAQ:AMD"
K25 = "0001045810-25-000023"
ARCHIVE = f"https://www.sec.gov/Archives/edgar/data/1045810/{K25.replace('-', '')}/"
FY25 = ("2024-01-29", "2025-01-26")
FY24 = ("2023-01-30", "2024-01-28")


# ── canned research data ─────────────────────────────────────────────
def _src(source_id: str, **kw: Any) -> dict[str, Any]:
    base = {
        "source_id": source_id, "provider": "SEC_EDGAR", "title": source_id, "publisher": "SEC EDGAR",
        "canonical_url": None, "published_at": "2025-02-26", "retrieved_at": "2026-12-14T00:00:00+00:00",
        "doc_type": "10-K", "instrument_id": NVDA, "accession_no": None, "locator": None, "excerpt": "",
        "content_hash": "abc", "access_status": "AVAILABLE", "is_fixture": 0,
    }
    return {**base, **kw}


SOURCES = [
    _src(f"SRC-XBRL-{K25}", canonical_url=ARCHIVE, accession_no=K25),
    _src("SRC-AMD-10K", provider="FIXTURE_FILING", instrument_id=AMD, is_fixture=1, published_at="2025-02-05",
         canonical_url="https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=2488&type=10-K",
         excerpt="AMD relies on TSMC for wafer manufacturing. Data center revenue grew."),
    _src("SRC-OHLCV-NVDA", provider="LOCAL_OHLCV", doc_type="PRICE_SERIES", published_at="2025-08-29"),
    _src("SRC-GRAPH-SEED", provider="SUPPLY_CHAIN_GRAPH", doc_type="GRAPH_EDGE_AUDIT", instrument_id=None,
         is_fixture=1),
]


def _xbrl_obs(code: str, label: str, period: str, value: str, tag: str, span: tuple[str, str]) -> dict[str, Any]:
    return {
        "observation_id": f"OBS-NVDA-{code}-{period}", "instrument_id": NVDA, "metric_code": code,
        "metric_label": label, "value": value, "currency": "USD", "scale": "MILLIONS",
        "fiscal_period": period, "period_start": span[0], "period_end": span[1], "published_at": "2025-02-26",
        "as_of": "2025-02-26", "provider": "SEC_EDGAR", "source_id": f"SRC-XBRL-{K25}", "basis": "GAAP",
        "status": "REPORTED", "formula": None,
        "inputs": json.dumps({"xbrl_tag": tag, "accession": K25, "form": "10-K", "fy": 2025, "fp": "FY",
                              "raw_value": int(Decimal(value) * 1_000_000), "unit": "USD"}),
    }


def _calc_input(o: dict[str, Any]) -> dict[str, Any]:  # mirrors research_calc._input
    return {"name": o["metric_label"], "metric_code": o["metric_code"], "value": o["value"],
            "currency": o["currency"], "scale": o["scale"], "fiscal_period": o["fiscal_period"],
            "source_id": o["source_id"], "observation_id": o["observation_id"], "as_of": o["as_of"]}


REV25 = _xbrl_obs("REVENUE", "Revenue", "FY2025", "130497", "us-gaap:Revenues", FY25)
REV24 = _xbrl_obs("REVENUE", "Revenue", "FY2024", "60922", "us-gaap:Revenues", FY24)
GP25 = _xbrl_obs("GROSS_PROFIT", "Gross profit", "FY2025", "97858", "us-gaap:GrossProfit", FY25)


def _derived(code: str, label: str, value: str, formula: str, inputs: list[dict[str, Any]]) -> dict[str, Any]:
    return {**REV25, "observation_id": f"OBS-{NVDA}-{code}-FY2025", "metric_code": code, "metric_label": label,
            "value": value, "scale": "PERCENT", "basis": "DETERMINISTIC_CALC", "status": "DERIVED",
            "formula": formula, "inputs": json.dumps([_calc_input(i) for i in inputs])}


GM25 = _derived("GROSS_MARGIN_PCT", "Gross margin", "74.99", "Gross profit ÷ Revenue × 100", [GP25, REV25])
GROWTH25 = _derived("REVENUE_GROWTH_PCT", "Revenue growth (YoY)", "114.20",
                    "(FY2025 − FY2024) ÷ FY2024 × 100", [REV25, REV24])
VOL = {
    "observation_id": "OBS-NVDA-REALIZED_VOL_ANN", "instrument_id": NVDA, "metric_code": "REALIZED_VOL_ANN",
    "metric_label": "90-day realised volatility (ann.)", "value": "45.312", "currency": None, "scale": "PERCENT",
    "fiscal_period": "2025-08-29 (90D)", "period_start": "2015-01-02", "period_end": "2025-08-29",
    "published_at": "2025-08-29", "as_of": "2025-08-29", "provider": "LOCAL_OHLCV",
    "source_id": "SRC-OHLCV-NVDA", "basis": "DETERMINISTIC_CALC", "status": "DERIVED",
    "formula": "stdev(ln returns, last 90 bars, ddof=1) × √252 × 100",
    "inputs": json.dumps({"bars": 2680, "first_bar": "2015-01-02", "last_bar": "2025-08-29"}),
}
AMD_REV = {
    "observation_id": "OBS-AMD-REVENUE-FY2024", "instrument_id": AMD, "metric_code": "REVENUE",
    "metric_label": "Revenue", "value": "25785", "currency": "USD", "scale": "MILLIONS", "fiscal_period": "FY2024",
    "period_start": None, "period_end": "2024-12-28", "published_at": "2025-02-05", "as_of": "2025-02-05",
    "provider": "FIXTURE_FILING", "source_id": "SRC-AMD-10K", "basis": "GAAP", "status": "REPORTED",
    "formula": None, "inputs": None,
}
OBSERVATIONS = [REV25, REV24, GP25, GM25, GROWTH25, VOL, AMD_REV]


def _claim(cid: str, text: str, epi: str, refs: list[str], obs: list[dict[str, Any]] | None) -> dict[str, Any]:
    c = {"claim_id": cid, "text": text, "epistemic": epi, "refs": refs}
    if obs is not None:
        c["observation_ids"] = [o["observation_id"] for o in obs]
    return c


def _calc_entry(label: str, o: dict[str, Any]) -> dict[str, Any]:
    raw = json.loads(o["inputs"])
    return {"label": label, "label_text": o["metric_label"], "formula": o["formula"], "inputs": raw,
            "result": o["value"], "unit": "%", "observation_id": o["observation_id"],
            "source_label": "S1" if o["provider"] == "SEC_EDGAR" else "S3", "instrument_id": NVDA,
            "as_of": o["as_of"]}


def make_artifact(*, with_obs_ids: bool = True) -> dict[str, Any]:
    def o(*rows: dict[str, Any]) -> list[dict[str, Any]] | None:
        return list(rows) if with_obs_ids else None

    cites = {"S1": SOURCES[0], "S2": SOURCES[1], "S3": SOURCES[2], "S4": SOURCES[3]}
    return {
        "session_id": "rs_ledgertest", "query": "NVDA margins and growth", "created_at": "2026-12-14T00:00:00+00:00",
        "status": "COMPLETE", "intent": "COMPANY_PROFILE", "title": "NVDA", "data_mode": "HYBRID",
        "summary": {
            "headline": "Evidence-backed profile of NVDA: reported fundamentals and what would invalidate the view.",
            "claims": [
                _claim("c1", "NVDA reported revenue of $130.5B for FY2025 [S1].", "REPORTED", ["S1"], o(REV25)),
                _claim("c2", "Annual revenue growth was 114.2% in FY2025 [CALC-1].", "CALCULATED", ["CALC-1"],
                       o(GROWTH25)),
                _claim("c3", "Most recent gross margin: 75.0% (FY2025) [CALC-2].", "CALCULATED", ["CALC-2"],
                       o(GM25)),
                _claim("c4", "90-day realised volatility is 45.3% annualised — an elevated-volatility regime as of "
                             "2025-08-29 [CALC-3].", "CALCULATED", ["CALC-3"], o(VOL)),
                _claim("c5", "AMD reported revenue of $25.8B for FY2024 [S2].", "REPORTED", ["S2"], o(AMD_REV)),
                _claim("c6", "NVDA's moat is durable.", "INTERPRETATION", [], o()),
                _claim("c7", "A shock at NVDA propagates to 4 documented or inferred relationships across order(s) "
                             "1, 2; highest exposure: SMCI [S4].", "HYPOTHESIS", ["S4"], o()),
            ],
            "llm_rewrite": None,
        },
        "bull": [],
        "bear": [_claim("c8", "Management disclosure (10-K): AMD relies on TSMC for wafer manufacturing [S2].",
                        "MANAGEMENT", ["S2"], o())],
        "uncertainty": [{"kind": "INFERRED_EDGES",
                         "text": "Some propagation edges are curated estimates (INFERRED), not extracted from filings."}],
        "data_table": [
            {"observation_id": REV25["observation_id"], "ref": "S1", "source_label": "S1", "display": "$130.5B"},
            {"observation_id": AMD_REV["observation_id"], "ref": "S2", "source_label": "S2", "display": "$25.8B"},
        ],
        "citations": {k: {**v, "label": k, "is_fixture": bool(v["is_fixture"])} for k, v in cites.items()},
        "calculations": {"CALC-1": _calc_entry("CALC-1", GROWTH25), "CALC-2": _calc_entry("CALC-2", GM25),
                         "CALC-3": _calc_entry("CALC-3", VOL)},
        "claim_links": [],
    }


def companyfacts() -> dict[str, Any]:
    def f(val: int, span: tuple[str, str]) -> dict[str, Any]:
        return {"start": span[0], "end": span[1], "val": val, "accn": K25, "fy": 2025, "fp": "FY",
                "form": "10-K", "filed": "2025-02-26"}

    return {"cik": 1045810, "entityName": "NVIDIA CORP", "facts": {"us-gaap": {
        "Revenues": {"units": {"USD": [f(130497000000, FY25), f(60922000000, FY24)]}},
        "GrossProfit": {"units": {"USD": [f(97858000000, FY25)]}},
    }}}


@pytest.fixture
def store(tmp_path: Path) -> ResearchStore:
    s = ResearchStore(tmp_path / "research.db")
    s.insert_many("instruments", [
        {"instrument_id": NVDA, "symbol": "NVDA", "local_symbol": "NVDA", "name": "NVIDIA", "exchange": "NASDAQ",
         "currency": "USD", "country": "US", "sector": None, "industry": None, "cik": "1045810",
         "data_tier": "LIVE_EDGAR_AND_LOCAL_OHLCV", "first_bar": None, "last_bar": None},
        {"instrument_id": AMD, "symbol": "AMD", "local_symbol": "AMD", "name": "AMD", "exchange": "NASDAQ",
         "currency": "USD", "country": "US", "sector": None, "industry": None, "cik": "2488",
         "data_tier": "LIVE_EDGAR_AND_LOCAL_OHLCV", "first_bar": None, "last_bar": None},
    ])
    s.insert_many("source_documents", SOURCES)
    s.insert_many("financial_observations", OBSERVATIONS)
    return s


def by_claim(ledger: dict[str, Any], claim_id: str) -> dict[str, Any]:
    return next(e for e in ledger["entries"] if e["claim_id"] == claim_id)


def facts_of(payload: dict[str, Any] | None = None) -> CompanyFacts:
    data = payload or companyfacts()
    return CompanyFacts(fetch=lambda cik: data if cik == "1045810" else (_ for _ in ()).throw(
        VerifyUnavailable(f"no canned facts for {cik}")))


# ── ledger construction ──────────────────────────────────────────────
def test_one_entry_per_sentence_with_kinds(store: ResearchStore) -> None:
    ledger = build_ledger(make_artifact(), store)
    claims = [e for e in ledger["entries"] if e["role"] == "claim"]
    assert [e["claim_id"] for e in claims] == [f"c{i}" for i in range(1, 9)]
    assert [e["kind"] for e in claims] == ["RPT", "CALC", "CALC", "CALC", "RPT", "INTERP", "HYP", "MGMT"]
    assert [e["section"] for e in ledger["entries"]][0] == "headline"
    assert ledger["entries"][-1]["section"] == "uncertainty"
    assert [e["ordinal"] for e in ledger["entries"]] == list(range(1, len(ledger["entries"]) + 1))
    assert ledger["summary"]["by_kind"] == {"RPT": 2, "CALC": 3, "MGMT": 1, "INTERP": 3, "HYP": 1}


def test_rpt_entry_carries_full_xbrl_provenance(store: ResearchStore) -> None:
    entry = by_claim(build_ledger(make_artifact(), store), "c1")
    (fact,) = entry["evidence"]["facts"]
    assert fact["concept"] == "us-gaap:Revenues"
    assert (fact["value"], fact["unit"], fact["scale"], fact["raw_value"]) == ("130497", "USD", "MILLIONS",
                                                                               "130497000000")
    assert fact["period"] == {"fiscal_period": "FY2025", "start": FY25[0], "end": FY25[1]}
    assert (fact["form"], fact["accession"], fact["filed"]) == ("10-K", K25, "2025-02-26")
    assert fact["filing_url"] == ARCHIVE and fact["cik"] == "1045810" and fact["source"] == "xbrl"
    assert entry["support"] == "supported" and entry["verifiable"] and not entry["fixture_backed"]


def test_calc_entry_has_formula_inputs_and_result(store: ResearchStore) -> None:
    entry = by_claim(build_ledger(make_artifact(), store), "c3")
    (calc,) = entry["evidence"]["calculations"]
    assert calc["formula"] == "Gross profit ÷ Revenue × 100" and calc["operation"] == "ratio_pct"
    assert calc["result"] == "74.99"
    assert [(i["concept"], i["accession"], i["value"]) for i in calc["inputs"]] == [
        ("us-gaap:GrossProfit", K25, "97858"), ("us-gaap:Revenues", K25, "130497")]
    growth = by_claim(build_ledger(make_artifact(), store), "c2")["evidence"]["calculations"][0]
    assert growth["operation"] == "growth_pct"


def test_fixture_fact_is_marked_and_never_verifiable(store: ResearchStore) -> None:
    entry = by_claim(build_ledger(make_artifact(), store), "c5")
    (fact,) = entry["evidence"]["facts"]
    assert fact["source"] == "fixture" and fact["accession"] is None and fact["cik"] is None
    assert entry["fixture_backed"] and not entry["verifiable"]


def test_sentences_without_evidence_are_flagged_unsupported(store: ResearchStore) -> None:
    ledger = build_ledger(make_artifact(), store)
    moat = by_claim(ledger, "c6")
    assert moat["support"] == "unsupported" and "no citation" in moat["unsupported_reason"]
    assert "no_supporting_facts" in moat["flags"]
    framing = [e for e in ledger["entries"] if e["role"] == "framing"]
    assert framing and all(e["support"] == "unsupported" for e in framing)
    assert ledger["summary"]["unsupported_claims"] == 1
    assert ledger["summary"]["unsupported_sentences"] == 1 + len(framing)


def test_hypothesis_rests_on_sources_but_flags_no_facts(store: ResearchStore) -> None:
    hyp = by_claim(build_ledger(make_artifact(), store), "c7")
    assert hyp["support"] == "supported" and "no_supporting_facts" in hyp["flags"]
    assert hyp["evidence"]["sources"][0]["source"] == "fixture"


def test_mgmt_entry_quotes_excerpt_found_in_source(store: ResearchStore) -> None:
    mgmt = by_claim(build_ledger(make_artifact(), store), "c8")
    (x,) = mgmt["evidence"]["excerpts"]
    assert x["excerpt"] == "AMD relies on TSMC for wafer manufacturing"
    assert x["found_in_source_excerpt"] and x["source"]["source"] == "fixture"


def test_unknown_citation_label_is_unsupported(store: ResearchStore) -> None:
    art = make_artifact()
    art["summary"]["claims"][0]["refs"] = ["S99"]
    entry = by_claim(build_ledger(art, store), "c1")
    assert entry["support"] == "unsupported" and any(f.startswith("unresolved_refs") for f in entry["flags"])


def test_older_artifacts_without_observation_ids_are_inferred(store: ResearchStore) -> None:
    ledger = build_ledger(make_artifact(with_obs_ids=False), store)
    rpt = by_claim(ledger, "c1")
    assert [f["observation_id"] for f in rpt["evidence"]["facts"]] == [REV25["observation_id"]]
    assert "observations_inferred" in rpt["flags"]
    assert by_claim(ledger, "c3")["evidence"]["calculations"][0]["result"] == "74.99"


def test_without_store_calc_evidence_falls_back_to_artifact() -> None:
    entry = by_claim(build_ledger(make_artifact()), "c3")
    calc = entry["evidence"]["calculations"][0]
    assert calc["unresolved"] and calc["result"] == "74.99"
    assert all(i["source"] == "xbrl" and i["concept"] is None for i in calc["inputs"])


# ── hashing ──────────────────────────────────────────────────────────
def test_content_hash_is_stable_and_content_sensitive(store: ResearchStore) -> None:
    a = build_ledger(make_artifact(), store)
    b = build_ledger(make_artifact(), store)
    assert [e["content_hash"] for e in a["entries"]] == [e["content_hash"] for e in b["entries"]]
    assert a["ledger_hash"] == b["ledger_hash"]
    entry = by_claim(a, "c1")
    relabelled = {**entry, "sentence": entry["sentence"].replace("[S1]", "[S7]"), "claim_id": "other"}
    assert entry_hash(relabelled) == entry["content_hash"]
    changed = copy.deepcopy(entry)
    changed["evidence"]["facts"][0]["value"] = "130498"
    assert entry_hash(changed) != entry["content_hash"]
    assert entry_hash({**entry, "sentence": "NVDA reported revenue of $131.5B for FY2025 [S1]."}) != entry[
        "content_hash"]


# ── persistence ──────────────────────────────────────────────────────
def test_record_and_load_roundtrip(store: ResearchStore) -> None:
    ledger = record_ledger(store, "ws_local", make_artifact())
    loaded = load_ledger(store, "rs_ledgertest")
    assert loaded is not None and loaded["workspace_id"] == "ws_local"
    assert loaded["ledger_hash"] == ledger["ledger_hash"] and loaded["entries"] == ledger["entries"]
    assert load_ledger(store, "rs_missing") is None


def test_schema_is_additive_on_an_existing_database(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    ResearchStore(path)  # a database created before the ledger existed
    before = {r[0] for r in sqlite3.connect(path).execute("SELECT version FROM schema_migrations")}
    store = ResearchStore(path)
    assert load_ledger(store, "rs_any") is None  # creates the table on demand
    con = sqlite3.connect(path)
    assert {r[0] for r in con.execute("SELECT version FROM schema_migrations")} == before
    assert con.execute("SELECT name FROM sqlite_master WHERE name = 'claim_ledgers'").fetchone()


# ── verifier ─────────────────────────────────────────────────────────
def statuses(result: dict[str, Any]) -> dict[int, str]:
    return {r["ordinal"]: r["status"] for r in result["entries"]}


def test_matching_xbrl_facts_and_calcs_verify(store: ResearchStore) -> None:
    ledger = build_ledger(make_artifact(), store)
    result = verify_ledger(ledger, facts_of())
    st = {by_claim(ledger, c)["ordinal"]: c for c in ("c1", "c2", "c3", "c4", "c5", "c6", "c7", "c8")}
    got = {st[o]: s for o, s in statuses(result).items() if o in st}
    assert got == {"c1": "verified", "c2": "verified", "c3": "verified", "c4": "unverifiable",
                   "c5": "unverifiable", "c6": "not_checked", "c7": "not_checked", "c8": "not_checked"}
    s = result["summary"]
    assert (s["checked"], s["verified"], s["mismatch"], s["unverifiable"]) == (5, 3, 0, 2)
    assert s["verified_pct"] == 60.0


def test_changed_filer_value_is_a_mismatch(store: ResearchStore) -> None:
    payload = companyfacts()
    payload["facts"]["us-gaap"]["Revenues"]["units"]["USD"][0]["val"] = 130496000000
    ledger = build_ledger(make_artifact(), store)
    result = verify_ledger(ledger, facts_of(payload))
    rpt = next(r for r in result["entries"] if r["ordinal"] == by_claim(ledger, "c1")["ordinal"])
    assert rpt["status"] == "mismatch" and any("≠ EDGAR" in r for r in rpt["reasons"])
    gm = next(r for r in result["entries"] if r["ordinal"] == by_claim(ledger, "c3")["ordinal"])
    assert gm["status"] == "mismatch"  # its revenue input no longer matches the filing


def test_wrong_accession_or_concept_is_a_mismatch(store: ResearchStore) -> None:
    payload = companyfacts()
    payload["facts"]["us-gaap"]["Revenues"]["units"]["USD"][0]["accn"] = "0001045810-25-000099"
    del payload["facts"]["us-gaap"]["GrossProfit"]
    ledger = build_ledger(make_artifact(), store)
    result = verify_ledger(ledger, facts_of(payload))
    by_ord = {r["ordinal"]: r for r in result["entries"]}
    assert "no us-gaap:Revenues fact" in by_ord[by_claim(ledger, "c1")["ordinal"]]["reasons"][0]
    assert by_ord[by_claim(ledger, "c3")["ordinal"]]["status"] == "mismatch"


def test_number_in_sentence_must_match_evidence(store: ResearchStore) -> None:
    art = make_artifact()
    art["summary"]["claims"][0]["text"] = "NVDA reported revenue of $131.5B for FY2025 [S1]."
    art["summary"]["claims"][1]["text"] = "Annual revenue growth was 114.3% in FY2025 [CALC-1]."
    ledger = build_ledger(art, store)
    result = verify_ledger(ledger, facts_of())
    by_ord = {r["ordinal"]: r for r in result["entries"]}
    for cid, shown in (("c1", "$131.5B"), ("c2", "114.3%")):
        r = by_ord[by_claim(ledger, cid)["ordinal"]]
        assert r["status"] == "mismatch" and f"'{shown}'" in r["reasons"][0]


def test_tampered_calculation_result_is_a_mismatch(store: ResearchStore) -> None:
    ledger = build_ledger(make_artifact(), store)
    entry = by_claim(ledger, "c3")
    entry["evidence"]["calculations"][0]["result"] = "74.98"
    entry["sentence"] = "Most recent gross margin: 75.0% (FY2025) [CALC-2]."
    result = verify_ledger(ledger, facts_of())
    r = next(x for x in result["entries"] if x["ordinal"] == entry["ordinal"])
    assert r["status"] == "mismatch" and "recomputed 74.99 ≠ stated 74.98" in r["reasons"]


def test_edgar_outage_is_unverifiable_not_verified(store: ResearchStore) -> None:
    def down(cik: str) -> dict[str, Any]:
        raise OSError("network unreachable")

    ledger = build_ledger(make_artifact(), store)
    s = verify_ledger(ledger, CompanyFacts(fetch=down))["summary"]
    assert s["verified"] == 0 and s["mismatch"] == 0 and s["unverifiable"] == s["checked"]


def test_recompute_and_number_parsing() -> None:
    a = {"value": "97858"}
    b = {"value": "130497"}
    assert recompute("ratio_pct", [a, b]) == Decimal("74.99")
    assert recompute("growth_pct", [{"value": "130497"}, {"value": "60922"}]) == Decimal("114.20")
    assert recompute("difference", [{"value": "64089"}, {"value": "3236"}]) == Decimal("60853.00")
    toks = sentence_numbers("NVDA revenue $130.5B in FY2025 [S1], margin 74.9% and −3.2% over 90-day to "
                            "2025-08-29 [CALC-2]; NT$2,894.3B; 12 relationships.")
    assert [(t["text"], str(t["value"]), t["dimension"]) for t in toks] == [
        ("$130.5B", "130.5", "money"), ("74.9%", "74.9", "percent"), ("−3.2%", "-3.2", "percent"),
        ("NT$2,894.3B", "2894.3", "money")]


# ── route (needs FastAPI; runs in CI) ────────────────────────────────
@pytest.fixture
def client(store: ResearchStore):
    pytest.importorskip("fastapi")
    pytest.importorskip("pydantic_settings")
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.api.v1.endpoints import claim_ledger_routes, research_routes

    app = FastAPI()
    app.include_router(claim_ledger_routes.router, prefix="/api/v1")
    app.dependency_overrides[research_routes.get_store] = lambda: store
    return TestClient(app)


def _save_run(store: ResearchStore, workspace: str = "ws_local", *, record: bool = True) -> str:
    art = make_artifact()
    store.save_session(Actor(workspace_id=workspace), {
        "session_id": art["session_id"], "query": art["query"], "intent": art["intent"], "status": art["status"],
        "data_mode": art["data_mode"], "title": art["title"]}, art)
    if record:
        record_ledger(store, workspace, art)
    return art["session_id"]


def test_route_returns_recorded_ledger(client, store: ResearchStore) -> None:
    run_id = _save_run(store)
    r = client.get(f"/api/v1/research/runs/{run_id}/ledger")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["recorded"] is True and body["run_id"] == run_id and "workspace_id" not in body
    assert {"entries", "summary", "ledger_hash", "ledger_version"} <= set(body)
    first = body["entries"][1]
    assert {"sentence", "kind", "evidence", "support", "content_hash", "flags"} <= set(first)
    assert set(first["evidence"]) == {"facts", "calculations", "excerpts", "sources"}


def test_route_rebuilds_ledger_for_runs_recorded_before_it_existed(client, store: ResearchStore) -> None:
    run_id = _save_run(store, record=False)
    body = client.get(f"/api/v1/research/runs/{run_id}/ledger").json()
    assert body["recorded"] is False and body["summary"]["claims"] == 8


def test_route_enforces_workspace_and_404(client, store: ResearchStore) -> None:
    run_id = _save_run(store, workspace="ws_other")
    assert client.get(f"/api/v1/research/runs/{run_id}/ledger").status_code == 403
    assert client.get(f"/api/v1/research/runs/{run_id}/ledger", headers={"X-Workspace-ID": "ws_other"}).status_code == 200
    assert client.get("/api/v1/research/runs/rs_nope/ledger").status_code == 404


def test_ledger_route_is_registered_on_the_app() -> None:
    pytest.importorskip("fastapi")
    pytest.importorskip("pydantic_settings")
    from backend.core.main import app

    paths = {getattr(r, "path", None) for r in app.routes}
    assert "/api/v1/research/runs/{run_id}/ledger" in paths


# ── end to end through the orchestrator (full deps; runs in CI) ──────
def test_orchestrator_records_a_ledger_for_every_claim(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for mod in ("pydantic_settings", "httpx", "numpy"):
        pytest.importorskip(mod)
    import asyncio

    from backend.services.research_orchestrator import ResearchOrchestrator
    from backend.services.research_seed import seed_research_db
    from shared.config import settings

    monkeypatch.setattr(settings, "RESEARCH_LIVE_EDGAR", False)
    monkeypatch.setattr(settings, "RESEARCH_LLM_SYNTHESIS", False)
    monkeypatch.setattr(settings, "RESEARCH_LIVE_PRICES", False)
    store = ResearchStore(tmp_path / "e2e.db")
    seed_research_db(store, force=True)
    art = asyncio.run(ResearchOrchestrator(store).run(
        Actor(), "What is NVDA's supply-chain exposure to TSMC and how do its recent margins, volatility "
                 "regime, and China restrictions affect a long-term thesis?"))
    ledger = load_ledger(store, art["session_id"])
    assert ledger is not None
    claims = art["summary"]["claims"] + art["bull"] + art["bear"]
    entries = [e for e in ledger["entries"] if e["role"] == "claim"]
    assert [e["sentence"] for e in entries] == [c["text"] for c in claims]
    assert all(c["observation_ids"] is not None for c in claims)
    for e in entries:
        for f in e["evidence"]["facts"]:
            if f["source"] == "fixture":
                assert f["accession"] is None and e["fixture_backed"] and not e["verifiable"]
    numeric = [e for e in entries if e["kind"] in ("RPT", "CALC")]
    assert numeric and all(e["support"] == "supported" for e in numeric)
    result = verify_ledger(ledger, CompanyFacts(fetch=lambda cik: (_ for _ in ()).throw(OSError("offline"))))
    assert result["summary"]["verified"] == 0  # offline + fixture data: nothing may count as verified


def test_xbrl_answer_verifies_end_to_end_against_the_same_filing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Real data path: companyfacts → research_xbrl ingest → orchestrator → ledger → verifier."""
    for mod in ("pydantic_settings", "httpx", "numpy"):
        pytest.importorskip(mod)
    import asyncio

    from backend.services.research_orchestrator import ResearchOrchestrator
    from backend.services.research_seed import seed_research_db
    from backend.services.research_xbrl import ingest_instrument
    from shared.config import settings

    q26 = "0001045810-25-000209"
    payload = companyfacts()
    payload["facts"]["us-gaap"]["Revenues"]["units"]["USD"].append(
        {"start": "2025-04-28", "end": "2025-07-27", "val": 46743000000, "accn": q26, "fy": 2026, "fp": "Q2",
         "form": "10-Q", "filed": "2025-08-27"})
    monkeypatch.setattr(settings, "RESEARCH_LIVE_EDGAR", False)
    monkeypatch.setattr(settings, "RESEARCH_LLM_SYNTHESIS", False)
    monkeypatch.setattr(settings, "RESEARCH_LIVE_PRICES", False)
    store = ResearchStore(tmp_path / "xbrl.db")
    seed_research_db(store, force=True)
    ingest_instrument(store, store.get_instrument(NVDA), json.loads(json.dumps(payload)))
    art = asyncio.run(ResearchOrchestrator(store).run(Actor(), "What is NVDA's gross margin and revenue growth?"))
    ledger = load_ledger(store, art["session_id"])
    assert ledger is not None
    xbrl = [e for e in ledger["entries"] if e["verifiable"]]
    assert len(xbrl) >= 3  # latest revenue (10-Q), revenue growth, gross margin
    result = verify_ledger(ledger, facts_of(payload))
    by_ord = {r["ordinal"]: r for r in result["entries"]}
    assert all(by_ord[e["ordinal"]]["status"] == "verified" for e in xbrl), [
        (by_ord[e["ordinal"]]["sentence"], by_ord[e["ordinal"]]["reasons"]) for e in xbrl]
    assert result["summary"]["mismatch"] == 0
