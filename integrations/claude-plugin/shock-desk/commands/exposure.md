---
description: Show who a shock at one company would reach, with the cited source of every link
argument-hint: <ticker, e.g. TSM>
---

Show the supply-chain exposure for ticker `$ARGUMENTS`, following the Shock Desk
method skill.

1. Call `trace_exposure` with ticker `$ARGUMENTS` and `max_hops` 2 (no shock text).
   If the tool reports an invalid or unknown ticker, say so and stop.
2. Present the ranked companies in a table: rank, ticker, path, relation, hops,
   score and evidence status. Under the table, list each link's source once:
   accession number and filing URL when present, otherwise the source title or
   locator, flagged as a curated estimate when the edge is INFERRED or HYPOTHESIS.
3. List the companies `$ARGUMENTS` itself depends on (`depends_on`), with sources.
4. Repeat the tool's scoring note in one sentence, and say that scores rank links
   by dependency × criticality and are not forecasts.

Research only: no buy/sell/hold language, no price targets.
