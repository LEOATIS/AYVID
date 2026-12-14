# Shock Desk (Claude plugin)

Shock Desk connects Claude to AYVID's read-only research tools. Give it an event
(an outage, a CEO change, an export rule) and it maps which companies are exposed
through suppliers, customers and competitors, pulls their figures from SEC filings
with the accession number for each, lists similar past shocks, and ends with what
would prove the exposure thesis wrong.

It is research support only. It does not recommend trades, set price targets or
size positions, and none of its tools can change data or place orders.

## What's inside

| Path | What it is |
| --- | --- |
| `.claude-plugin/plugin.json` | Manifest, with two settings: server URL and bearer token |
| `.mcp.json` | Points Claude at the AYVID MCP server over streamable HTTP |
| `commands/shock.md` | `/shock <event>`: exposure, cited figures, analogs, falsifiers |
| `commands/exposure.md` | `/exposure <ticker>`: ranked exposure with the source of each link |
| `skills/shock-desk/SKILL.md` | The method and citation rules Claude follows |

## Tools it uses

None of them changes your data. `trace_exposure` and `find_analog_shocks` are read-only;
`get_metric` may refresh AYVID's cached company figures first. All three come from the AYVID MCP server
in `integrations/mcp_server/`:

- `trace_exposure(ticker, shock?, max_hops=2)`
- `get_metric(ticker, metric, period?)`
- `find_analog_shocks(description, limit=5)`

## Set up

1. Run the AYVID backend (it serves `/api/v1/connector/*`).
2. Install the MCP extra and start the server from the repo root:

   ```bash
   pip install -e ".[mcp]"
   export AYVID_API_BASE=http://127.0.0.1:8000   # the backend
   export AYVID_API_KEY=...                       # if the backend requires X-API-Key
   python -m integrations.mcp_server --transport http --port 8080
   ```

   On any host other than 127.0.0.1, also set `MCP_BEARER_TOKEN` (32+ characters);
   the server refuses to start without it.
3. Add the plugin in Claude Code, from a marketplace that lists it or locally:

   ```bash
   claude --plugin-dir integrations/claude-plugin/shock-desk
   ```

   When asked, enter the server URL (default `http://127.0.0.1:8080/mcp`) and, if
   you set one, the bearer token. The token is stored in Claude Code's credential
   store, not in `settings.json`.
4. Try `/shock-desk:shock TSMC fab outage in Taiwan` or `/shock-desk:exposure NVDA`.

For local stdio use without HTTP, register the server directly instead:
`claude mcp add ayvid -- python -m integrations.mcp_server` (run from the repo root).

## Data and privacy

The tools send only what you ask about (a ticker, a metric name, a short event
description) to your AYVID backend. The MCP server stores nothing; the backend's
HTTP access log records each request path and query, which includes those values.
Figures come from SEC EDGAR XBRL filings and AYVID's curated supply-chain graph;
bundled fixture filings are flagged with `is_fixture: true`.
