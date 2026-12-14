"""Hermetic tests for the point-in-time supply-chain graph and its extractor.

Filing snippets below are synthetic sentences written in the style of 10-K
disclosures; they are not quotes from real filings.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from graph_intelligence import pit_graph
from graph_intelligence.pit_extract import (
    EdgarClient,
    NameResolver,
    competition_sections,
    extract_competitors,
    extract_customers,
    extract_from_text,
    extract_suppliers,
    html_to_text,
    make_excerpt,
    run,
    split_sentences,
)
from graph_intelligence.pit_graph import (
    HOP_DECAY,
    UNWEIGHTED_PRIOR,
    Edge,
    edges_as_of,
    exposed_as_of,
    load_edges,
)


def E(src, dst, rel="supplier", weight=None, filed="2018-02-01", acc=None):
    return Edge(
        src=src, dst=dst, relation=rel, weight=weight, filed_at=date.fromisoformat(filed),
        source_url=f"https://www.sec.gov/Archives/edgar/data/1/{acc or 'x'}/doc.htm",
        accession=acc, excerpt="...", form="10-K",
    )


def by_ticker(exps):
    return {x.ticker: x for x in exps}


# ── pit_graph ──────────────────────────────────────────────────────────────


def test_point_in_time_cutoff_is_strict():
    edges = [E("TSM", "NVDA", filed="2019-02-21")]
    assert exposed_as_of("NVDA", date(2019, 2, 21), edges) == []  # filed on day 0: not knowable
    got = exposed_as_of("NVDA", date(2019, 2, 22), edges)
    assert [x.ticker for x in got] == ["TSM"]


def test_both_directions_are_exposed():
    edges = [
        E("TSM", "NVDA", "supplier"),             # TSM supplies NVDA
        E("NVDA", "DELL", "customer", 0.12),      # NVDA sells to DELL (12% of NVDA revenue)
        E("SPR", "NVDA", "customer", 0.30),       # SPR sells to NVDA (30% of SPR revenue)
        E("NVDA", "AMD", "competitor"),
        E("INTC", "NVDA", "competitor"),
    ]
    got = by_ticker(exposed_as_of("NVDA", date(2019, 1, 1), edges, max_hops=1))
    assert got["TSM"].relation == "supplier"
    assert got["SPR"].relation == "supplier" and got["SPR"].score == pytest.approx(0.30)
    assert got["DELL"].relation == "customer" and got["DELL"].score == pytest.approx(0.12)
    assert got["AMD"].relation == "competitor" and got["INTC"].relation == "competitor"
    assert got["TSM"].score == pytest.approx(UNWEIGHTED_PRIOR["supplier"])
    assert all(x.hops == 1 for x in got.values())


def test_hop_decay_and_relation_composition():
    edges = [
        E("BA", "AAL", "customer", 0.40),     # BA sells to AAL -> AAL is BA's customer
        E("SPR", "BA", "customer", 0.80),     # SPR sells to BA -> SPR is BA's supplier
        E("HXL", "SPR", "customer", 0.20),    # HXL supplies SPR -> supplier's supplier
        E("SPR", "AIR.PA", "customer", 0.10), # SPR's other customer -> rival for SPR
        E("BA", "AIR.PA", "competitor"),
        E("AIR.PA", "SAF.PA", "competitor"),  # competitor of competitor: not followed
    ]
    got = by_ticker(exposed_as_of("BA", date(2019, 3, 10), edges, max_hops=2))
    assert got["SPR"].hops == 1 and got["SPR"].score == pytest.approx(0.80)
    hxl = got["HXL"]
    assert hxl.hops == 2 and hxl.relation == "supplier"
    assert hxl.score == pytest.approx(0.80 * 0.20 * HOP_DECAY)
    assert [e.src for e in hxl.via] == ["SPR", "HXL"]
    # Airbus: direct competitor prior 0.05 beats 0.8*0.1*0.5 = 0.04 via SPR.
    assert got["AIR.PA"].relation == "competitor" and got["AIR.PA"].hops == 1
    assert "SAF.PA" not in got
    assert "BA" not in got
    assert exposed_as_of("BA", date(2019, 3, 10), edges, max_hops=1, min_score=0.2)
    assert {x.ticker for x in exposed_as_of("BA", date(2019, 3, 10), edges, min_score=0.2)} == {
        "SPR", "AAL"
    }


def test_mixed_path_labelled_competitor_and_sorted():
    edges = [E("TSM", "NVDA", "supplier"), E("TSM", "AAPL", "customer", 0.25)]
    got = exposed_as_of("NVDA", date(2020, 1, 1), edges)
    assert [x.ticker for x in got] == ["TSM", "AAPL"]
    assert got[1].relation == "competitor" and got[1].hops == 2
    assert got[1].score == pytest.approx(UNWEIGHTED_PRIOR["supplier"] * 0.25 * HOP_DECAY)


def test_latest_filing_wins_per_pair():
    edges = [
        E("CRUS", "AAPL", "customer", 0.80, filed="2018-05-01", acc="a1"),
        E("CRUS", "AAPL", "customer", 0.60, filed="2019-05-01", acc="a2"),
        E("CRUS", "AAPL", "customer", 0.90, filed="2020-05-01", acc="a3"),
    ]
    assert exposed_as_of("AAPL", date(2019, 6, 1), edges)[0].score == pytest.approx(0.60)
    assert exposed_as_of("AAPL", date(2019, 4, 1), edges)[0].score == pytest.approx(0.80)
    via = exposed_as_of("AAPL", date(2021, 1, 1), edges)[0].via
    assert via[0].accession == "a3"
    # A later unweighted mention replaces an earlier weighted one.
    edges.append(E("CRUS", "AAPL", "customer", None, filed="2020-06-01", acc="a4"))
    assert exposed_as_of("AAPL", date(2021, 1, 1), edges)[0].score == pytest.approx(
        UNWEIGHTED_PRIOR["customer"]
    )


def test_stale_pairs_dropped():
    edges = [E("TSM", "NVDA", filed="2015-03-01")]
    assert exposed_as_of("NVDA", date(2016, 3, 1), edges)
    assert exposed_as_of("NVDA", date(2019, 3, 2), edges) == []
    assert len(edges_as_of(edges, date(2016, 1, 1))) == 1


def test_multiple_centers_and_empty_center():
    edges = [E("TSM", "NVDA"), E("TSM", "AMD"), E("NVDA", "AMD", "competitor")]
    got = by_ticker(exposed_as_of(["NVDA", "AMD"], date(2019, 1, 1), edges))
    assert set(got) == {"TSM"}
    assert exposed_as_of([], date(2019, 1, 1), edges) == []


def test_load_edges_roundtrip_and_relative_path(tmp_path, monkeypatch):
    p = tmp_path / "edges.jsonl"
    rows = [pit_graph.edge_to_dict(E("TSM", "NVDA", acc="0001045810-19-000023"))]
    rows[0]["rule"] = "supplier_cue"  # extra keys are ignored
    p.write_text("\n".join(json.dumps(r) for r in rows) + "\n\n")
    got = load_edges(p)
    assert got == [E("TSM", "NVDA", acc="0001045810-19-000023")]
    monkeypatch.setattr(pit_graph, "REPO_ROOT", tmp_path)
    assert load_edges(Path("edges.jsonl")) == got
    p.write_text(json.dumps({**rows[0], "relation": "partner"}) + "\n")
    with pytest.raises(ValueError):
        load_edges(p)


def test_committed_edge_file_loads():
    edges = load_edges()
    for e in edges:
        assert e.relation in pit_graph.RELATIONS
        assert e.weight is None or 0 < e.weight <= 1
        assert len(e.excerpt) <= 300 and e.source_url.startswith("https://www.sec.gov/")


# ── extractor ──────────────────────────────────────────────────────────────


@pytest.fixture(scope="module")
def resolver():
    return NameResolver.from_file()


def rel(cands):
    return sorted((c.relation, c.src, c.dst, c.weight) for c in cands)


def test_customer_pct_forms(resolver):
    s = [
        "Sales to Apple Inc. represented 22%, 20% and 18% of our net revenue in fiscal 2020, 2019 and 2018, respectively.",
        "Approximately 30% of our net revenue was derived from sales to Dell Technologies.",
        "Boeing accounted for approximately 79% of our net revenues for the year.",
    ]
    cands, _ = extract_customers(s, "XYZ", resolver)
    assert rel(cands) == [
        ("customer", "XYZ", "AAPL", 0.22),
        ("customer", "XYZ", "BA", 0.79),
        ("customer", "XYZ", "DELL", 0.30),
    ]


def test_customer_respectively_keeps_alignment_with_unlisted(resolver):
    s = ["In fiscal 2019, Huawei and Samsung accounted for 12% and 11% of total revenue, respectively."]
    cands, _ = extract_customers(s, "QCOM", resolver)
    assert rel(cands) == [("customer", "QCOM", "005930.KS", 0.11)]


def test_customer_rejects_receivables_negation_and_unnamed(resolver):
    s = [
        "Apple accounted for 35% of our accounts receivable as of year end.",
        "No customer, including Amazon, accounted for more than 10% of net sales.",
        "Customer A accounted for 15% of our revenue.",
    ]
    cands, unnamed = extract_customers(s, "XYZ", resolver)
    assert cands == [] and unnamed == 1


def test_customer_named_dependence_unweighted(resolver):
    cands, _ = extract_customers(
        ["We depend on Boeing for a substantial portion of our revenues."], "SPR", resolver
    )
    assert rel(cands) == [("customer", "SPR", "BA", None)]


def test_supplier_cues(resolver):
    s = [
        "We rely on TSMC to manufacture all of our wafers, and we purchase memory from Micron and SK Hynix.",
        "Intel is currently our sole source of CPUs.",
        "Our products are assembled by Foxconn (Hon Hai Precision Industry Co., Ltd.).",
        "We sell our products to customers such as Apple and Amazon, and we rely on third parties.",
        "We depend on Boeing for a substantial portion of our revenues.",
    ]
    assert rel(extract_suppliers(s, "NVDA", resolver)) == [
        ("supplier", "000660.KS", "NVDA", None),
        ("supplier", "2317.TW", "NVDA", None),
        ("supplier", "INTC", "NVDA", None),
        ("supplier", "MU", "NVDA", None),
        ("supplier", "TSM", "NVDA", None),
    ]



def test_supplier_direction_not_reversed(resolver):
    """Two edges a spot-check of the 2018-2025 refresh found backwards."""
    mu = [
        "IMFT: IMFT is a VIE because all of its costs are passed to us and its other member, "
        "Intel, through product purchase agreements and because IMFT is dependent upon us or "
        "Intel for additional cash requirements."
    ]
    assert extract_suppliers(mu, "MU", resolver) == []
    rtx = [
        "Pratt & Whitney is under contract with the U.S. Government's F-35 Joint Program Office "
        "to produce and sustain the F135 engine to power the single-engine F-35 Lightning II "
        "aircraft (commonly known as the Joint Strike Fighter) being produced by Lockheed Martin."
    ]
    assert extract_suppliers(rtx, "RTX", resolver) == []
    # The filer naming itself still counts as speaking for the filer.
    own = ["Lockheed Martin relies on Honeywell International as a sole source of navigation units."]
    assert rel(extract_suppliers(own, "LMT", resolver)) == [("supplier", "HON", "LMT", None)]

def test_competition_section_and_cues(resolver):
    text = html_to_text(
        "<p>Competition</p><p>The markets we serve are highly competitive. Our competitors "
        "include Intel, Qualcomm and Broadcom. Some of our customers, such as Microsoft, also "
        "compete with us.</p><p>Properties</p><p>We lease space near Intel offices.</p>"
        "<p>We compete with Advanced Micro Devices in data center products.</p>"
    )
    assert len(competition_sections(text)) == 1
    assert rel(extract_competitors(text, "NVDA", resolver)) == [
        ("competitor", "NVDA", "AMD", None),
        ("competitor", "NVDA", "AVGO", None),
        ("competitor", "NVDA", "INTC", None),
        ("competitor", "NVDA", "MSFT", None),
        ("competitor", "NVDA", "QCOM", None),
    ]


def test_resolver_word_bounds_and_abbreviations(resolver):
    names = [m.ticker for m in resolver.find(
        "Intelligence and Applesauce are not companies; United Parcel Service (UPS) is one, "
        "Lam Research too, and Merck KGaA differs from Merck."
    )]
    assert names == ["UPS", "LRCX", "MRK.DE", "MRK"]


def test_html_and_sentences():
    raw = ("<html><head><style>x{}</style></head><body><ix:header>hidden</ix:header>"
           "<div>Sales to Apple Inc. were 5% of revenue.&nbsp;We rely on TSMC.</div>"
           "<table><tr><td>a</td><td>b</td></tr></table></body></html>")
    text = html_to_text(raw)
    assert "hidden" not in text and "x{}" not in text
    assert split_sentences(text) == [
        "Sales to Apple Inc. were 5% of revenue.", "We rely on TSMC.", "a b"
    ]


def test_excerpt_limit():
    s = "word " * 200 + "Apple accounted for 22% of revenue. " + "tail " * 200
    ex = make_excerpt(s, s.index("Apple"))
    assert len(ex) <= 300 and "Apple accounted" in ex


def test_dedup_prefers_weighted(resolver):
    text = ("We depend on Boeing for a substantial portion of our revenues. "
            "Boeing accounted for 79% of our net revenues.")
    cands, _ = extract_from_text(text, "SPR", resolver)
    assert rel(cands) == [("customer", "SPR", "BA", 0.79)]


def test_run_offline_from_cache(tmp_path, resolver):
    cache = tmp_path / "cache"
    client = EdgarClient(cache, offline=True)

    def put(url, body):
        p = client.cache_path(url)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body if isinstance(body, str) else json.dumps(body))

    put("https://www.sec.gov/files/company_tickers.json",
        {"0": {"cik_str": 1234, "ticker": "SPR", "title": "Example Aero"}})
    put("https://data.sec.gov/submissions/CIK0000001234.json", {"filings": {"recent": {
        "form": ["10-K", "10-K", "8-K", "10-K"],
        "filingDate": ["2019-02-08", "2018-02-09", "2019-03-01", "2014-02-10"],
        "accessionNumber": ["0001234-19-000001", "0001234-18-000001", "0001234-19-000002",
                            "0001234-14-000001"],
        "primaryDocument": ["spr2018.htm", "spr2017.htm", "8k.htm", "spr2013.htm"],
    }, "files": []}})
    put("https://www.sec.gov/Archives/edgar/data/1234/000123419000001/spr2018.htm",
        "<p>Boeing accounted for 79% of our net revenues.</p>")
    put("https://www.sec.gov/Archives/edgar/data/1234/000123418000001/spr2017.htm",
        "<p>Boeing accounted for 84% of our net revenues.</p>")
    rows, report = run([{"ticker": "SPR", "cik": None}, {"ticker": "NOPE", "cik": None}],
                       client, resolver, log=lambda m: None)
    assert report["unresolved_cik"] == ["NOPE"] and client.network_calls == 0
    assert [(r["filed_at"], r["weight"], r["accession"]) for r in rows] == [
        ("2018-02-09", 0.84, "0001234-18-000001"),
        ("2019-02-08", 0.79, "0001234-19-000001"),
    ]
    edges = [pit_graph.edge_from_dict(r) for r in rows]
    got = exposed_as_of("BA", date(2019, 3, 10), edges)
    assert got[0].ticker == "SPR" and got[0].score == pytest.approx(0.79)
    assert got[0].via[0].source_url.endswith("/000123419000001/spr2018.htm")
