# Listing AYVID in Claude's directory

This note covers two separate listings and what each still needs:

1. **The AYVID connector**: the remote MCP server in `integrations/mcp_server/`.
2. **The Shock Desk plugin**: `integrations/claude-plugin/shock-desk/`, which points
   Claude Code at that server and adds `/shock` and `/exposure`.

Nothing has been submitted. Submission is done by a person on a paid Claude plan,
in the developer portal at claude.ai/directory/manage ("Submit new", then
"MCP connector" or "Plugin"). Anthropic's own checklist pages are the source of
truth: "Connector pre-submission checklist", "Submit a connector to the directory"
and "Authentication for connectors" under claude.com/docs/connectors/building/.

## What the directory asks for (connector)

| Requirement | What it means for AYVID |
| --- | --- |
| Remote server over HTTPS | A public `https://` URL for the MCP endpoint, e.g. `https://mcp.ayvid.ai/mcp`. Local servers can't be listed on their own. |
| Authentication | OAuth 2.0 if tools act on a user's account, or no auth for public data. A shared static token is a limited beta, not a directory path. |
| Tool annotations | Every tool needs a `title` and `readOnlyHint` or `destructiveHint`. |
| Narrow, accurate descriptions | Say what the tool does; no instructions to Claude, no promotion. |
| Useful errors | No bare "Internal Server Error"; validate input and explain. |
| Listing materials | Name, one-liner (200 chars), description (2,000 chars), 1-5 categories, documentation URL, privacy policy URL, support contact, icon. |
| Test account | Credentials for a fully populated account, seen only by reviewers. |
| Data handling answers | Whose API it is (ours), whether it handles health data or sponsored content (no). |
| Compliance acknowledgments | Seven, including: no money movement, no AI media generation, no prompt injection, no conversation-data collection, public docs by launch. |
| Testing | Run every tool in MCP Inspector and as a custom connector in Claude first. |

## What's ready

- **Three read-only tools**, each with `title`, `readOnlyHint: true`,
  `destructiveHint: false`, `idempotentHint: true`, and `openWorldHint` (true only for
  `get_metric`, which can top up the SEC EDGAR cache). Names are under 64 characters.
- **Descriptions** state what each tool returns and nothing else.
- **Clear errors**: bad input is rejected before any backend call with a specific
  message; backend errors (unknown ticker, missing period, rate limit, unreachable)
  reach Claude as readable tool errors.
- **Small responses**: at most 25 companies, 20 analogs, one metric per call.
- **No financial transactions**: the backend routes are GET-only and the route
  module does not touch the trade engine. Analogs return no outcomes or P&L.
- **Transports**: stdio and stateless streamable HTTP
  (`python -m integrations.mcp_server --transport http --port 8080`), with an
  interim bearer-token gate (`MCP_BEARER_TOKEN`) for private deployments.
- **Plugin** passes `claude plugin validate --strict`; its tests check that the
  manifests parse and every referenced file exists.

## What's missing (do these before submitting)

1. **Decide the auth model.** Two honest options:
   - **No auth (simplest):** the tools serve public SEC data and AYVID's curated
     graph, so an authless server is allowed. It still needs protection against
     abuse: rate limits at the edge and a backend key the MCP server holds
     server-side (it already sends `AYVID_API_KEY`; users never see it).
   - **OAuth 2.0 (needed if tools ever read a user's workspace, theses or
     watchlists):** follow the design note at the top of
     `integrations/mcp_server/auth.py`. In short: use an existing authorization
     server, publish RFC 9728 protected-resource metadata, answer `401` with
     `WWW-Authenticate: Bearer resource_metadata="..."`, support S256 PKCE and
     CIMD or DCR, and allow redirects to `https://claude.ai/api/mcp/auth_callback`
     plus loopback `http://localhost/callback` and `http://127.0.0.1/callback` on any
     port (Claude Code). Replace `BearerTokenMiddleware` with token validation.
   The bearer token alone will not pass directory review.
2. **Deploy the server** behind HTTPS on an AYVID domain (the server domain should
   match the service). Set `AYVID_API_BASE`, `AYVID_API_KEY`, and
   `MCP_ALLOWED_HOSTS=mcp.ayvid.ai` (turns DNS-rebinding checks back on). Allow
   Anthropic's egress range `160.79.104.0/21` through any firewall or WAF.
3. **Publish a privacy policy** (https URL) covering what is collected (tickers,
   metric names, event text in request logs), how long logs are kept, third
   parties (SEC EDGAR is queried; nothing is shared onward), and a contact address.
   Then add it as `privacyPolicyUrl` in `plugin.json`.
4. **Publish public docs**: a short page explaining the three tools, example
   prompts, and that output is research, not investment advice.
5. **Icon**: a square PNG, 512-2048 px, under 2 MB. For the plugin, place it at
   `.claude-plugin/icon.png` or set `icon` in `plugin.json`. The first upload
   becomes the listing icon permanently.
6. **Reviewer test access**: if authless, the URL is enough; if OAuth, a test
   account with populated data (several tickers with live XBRL fundamentals).
7. **Load real data**: turn on live EDGAR for the deployed backend so `get_metric`
   returns XBRL facts with accession numbers, not the bundled fixture filings
   (those are flagged `is_fixture: true` and carry no accession).
8. **Test end to end**: MCP Inspector against the HTTPS URL, then add it in Claude
   as a custom connector and call each tool from a conversation.
9. **Plugin marketplace**: create a `marketplace.json` that lists
   `shock-desk` (the plugin can't be installed by name until one exists), and add
   the install line to the plugin README.
10. **License check**: the repository is marked proprietary and confidential. A
    directory plugin's files become public, so confirm the plugin folder can be
    published, or publish it from a separate public repository.

## Suggested listing text (draft)

- **Name:** AYVID
- **One-liner:** Trace a market shock to the companies exposed to it, with every
  figure cited to its SEC filing.
- **Description:** AYVID maps how an event at one company (an outage, a leadership
  change, an export rule) can reach its suppliers, customers and competitors,
  ranking each link by revenue dependency and criticality and citing where the link
  comes from. It returns company figures computed in code from SEC EDGAR XBRL, with
  the concept, period, accession number and filing URL for every input, and lists
  past shocks that resemble a new one. Read-only research data; not investment
  advice.
- **Categories:** Finance, Research, Data.
- **Use cases:** event exposure mapping, cited fundamentals lookup, historical
  analog search. Reads data only; no account needed if authless.
