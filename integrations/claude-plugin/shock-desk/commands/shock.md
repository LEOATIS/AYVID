---
description: Map a market shock to exposed companies, their cited figures, past analogs and what would prove the thesis wrong
argument-hint: <event, e.g. "TSMC fab outage in Taiwan" or "NVDA CEO resigns">
---

Research this market shock with the AYVID tools, following the Shock Desk method
skill: $ARGUMENTS

1. **Center.** Identify the company at the center of the event and its ticker. If
   the event names no company or more than one could be the center, state your
   choice and why in one line. If you cannot tell, ask before calling tools.
2. **Exposure.** Call `trace_exposure` with that ticker, the event text as `shock`
   and `max_hops` 2. Present the top companies (up to 8) in a table: rank, ticker,
   relation, hops, score, evidence status, and the source for the link (accession
   number and filing URL when present, otherwise the source title or locator).
   Add one line on the companies the center depends on (`depends_on`) if any.
3. **Key figures.** For the center and the three highest-ranked exposed companies,
   call `get_metric` for REVENUE and GROSS_MARGIN_PCT (latest period). Show each
   value with its unit, period and citation: concept, accession number and filing
   URL for each input fact, and the formula for derived ratios. Skip a metric the
   tool reports as unavailable and say so; do not estimate it.
4. **Analogs.** Call `find_analog_shocks` with the event text and limit 5. List
   date, title, center, type and source for each. Do not add what happened to
   prices afterwards.
5. **What would prove this wrong.** End with 3 to 5 specific, checkable
   observations that would falsify the exposure thesis, each tied to a company or
   edge above (for example, a filing showing the dependency share is lower, or a
   customer confirming alternate supply).

Keep it to research: no buy/sell/hold language, no price targets, no position
sizing. Every number in the answer carries its source.
