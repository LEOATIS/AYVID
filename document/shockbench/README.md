# ShockBench (draft v0.1.0, not published)

ShockBench asks one question about a past market shock: **given only what was
public on day 0, which companies were exposed to it, and how did they move
afterwards?** Each event pairs

1. a **shock**: date, the company or companies it landed on (the *center*), and
   its labelled direction;
2. the **exposed companies** as knowable on day 0: suppliers, customers and
   competitors of the center found in SEC filings filed *strictly before* the
   event date, each link carrying its filing (form, filing date, accession,
   URL, excerpt);
3. **realized returns** of the center and each exposed company over fixed
   windows, from split/dividend-adjusted prices (filled by a separate job).

It replaces the earlier backtest set-up, where the "beneficiaries" and
"victims" of each shock were hand-picked with hindsight.

## Files

| Path | What |
|---|---|
| `schema.json` | JSON Schema for one event row |
| `scripts/build_shockbench.py` | builds `data/shockbench_v0_draft.jsonl` + `data/manifest.json` from `backtesting/engine.py` SHOCK_SCENARIOS and `data_store/supply_edges_pit.jsonl`; no network, no prices |
| `data/shockbench_v0_draft.jsonl` | one JSON object per event, return columns null |
| `data/manifest.json` | counts, edge-file SHA-256, build parameters |

The edge graph comes from `graph_intelligence/pit_extract.py` (10-K / 20-F
text, deterministic regexes, name map in
`data_store/pit_graph/company_name_map.json`), and exposure lists from
`graph_intelligence/pit_graph.exposed_as_of` (scoring rule documented in that
module).

## Events

The 20 events are the scenarios in `backtesting/engine.py`. Only their start
date, name and `expected_direction` (as `sign`) are used. `event_date` is the
scenario's `start_date`; for some scenarios that is a window start rather than
the exact first trading day of the news, which is a known limitation of v0.

Centers are set in `CENTERS` in the build script, from what the day-0 news
named, never from the scenarios' beneficiary/victim lists:

- `company` (3): the shock is about one listed company (BA, SIVB, NVDA earnings).
- `sector_proxy` (8): the shock hit a group; the center is the listed firms
  named first. Drop these for a strict benchmark.
- `macro` (9): rates, FX, politics; no company center, `exposures` is empty.
  These rows are kept so returns of market-wide shocks sit alongside.

## Point-in-time rules

- Edge cut-off: `filed_at < event_date` (a filing made on day 0 is excluded).
- For each (src, dst, relation) pair only the latest filing before day 0
  counts; pairs last disclosed more than three years earlier are dropped.
- Exposure is 1 or 2 hops from the center, both directions (the center's
  suppliers and its customers), competitors as first hop only.

## Returns (filled by `scripts/fill_returns.py` in the refresh workflow)

For every ticker in `center_returns` and `exposures`:

- reference price `P0` = adjusted close of the last trading day **strictly
  before** `event_date` on the ticker's own exchange;
- `ret_{k}d = P_k / P0 - 1` for k in 1, 5, 20, 60 trading days;
- `abn_ret_{k}d = ret_{k}d - benchmark ret_{k}d` (SPY for US listings, the
  home-market index otherwise);
- missing history (not yet listed, delisted, halted) stays null, never 0.

## Licensing and citation

- **Filings.** EDGAR filings are public records made available by the SEC.
  The SEC does not claim copyright in them, but each filing is the filer's own
  text; ShockBench stores only short excerpts (at most 300 characters) as
  evidence for a link, with the full citation. Access must follow the SEC's
  fair-access policy (declared User-Agent, under 10 requests/second; the
  extractor stays under 5).
- **Derived data** (edges, scores, exposure lists, return columns) belong to
  the repository owner and fall under the repository licence until the owner
  picks a release licence. Nothing here is published to Hugging Face, Kaggle
  or elsewhere. If it is released, CC BY 4.0 for the derived tables is the
  suggested default; the excerpts remain attributable to the filers.
- **Prices.** Return columns depend on the price vendor's terms; publish
  returns only if those terms allow redistribution of derived returns, and
  never raw prices.
- **How to cite a filing.** Use the `via` edge fields:
  `<Company>, Form <form>, filed <filed_at>, SEC accession <accession>, <source_url>`.
  Layout: `NVIDIA Corp., Form 10-K, filed YYYY-MM-DD, SEC accession
  ##########-YY-######, https://www.sec.gov/Archives/edgar/data/<cik>/<accession>/<document>`.

## Status of this draft

- The edge file holds 2,325 links (1,625 competitor, 495 supplier, 205
  customer) from 64 filers' 10-K and 20-F filings, pulled from EDGAR by the
  research-data-refresh workflow. 9 of the 20 events have exposures (124 rows).
- A spot-check of 10 supplier and customer links found 2 pointing the wrong
  way (Lockheed Martin to RTX, Intel to Micron). The extractor now drops
  supplier cues that point back at the filer ("dependent upon us") and passive
  cues with no first-person subject ("aircraft produced by Lockheed Martin");
  that removed 51 supplier links. A later fix stopped growth rates ("revenue
  increased 45%") being read as a customer's share of revenue, which removed 9
  customer links.
- Returns are filled from split- and dividend-adjusted closes (1,065 cells).
  ERJ (2019, 2020), GFS (2018, before its listing) and SIVB (2023) have no
  prices and stay null.
- Not published anywhere. The repository owner decides if and when it is.

## Rebuild

```bash
python -m graph_intelligence.pit_extract --cache /path/outside/repo/edgar_cache
python document/shockbench/scripts/build_shockbench.py
python document/shockbench/scripts/fill_returns.py
```
