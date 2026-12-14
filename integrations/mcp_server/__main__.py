"""Run the AYVID MCP server.

    python -m integrations.mcp_server                      # stdio (local clients)
    python -m integrations.mcp_server --transport http --port 8080

Environment:
    AYVID_API_BASE     AYVID backend base URL (default http://127.0.0.1:8000)
    AYVID_API_KEY      sent to the backend as X-API-Key
    AYVID_API_TIMEOUT  seconds per backend call (default 20)
    MCP_BEARER_TOKEN   required for --transport http unless bound to loopback
    MCP_ALLOWED_HOSTS  optional comma-separated Host values to accept (e.g. mcp.ayvid.ai)
"""

from __future__ import annotations

import argparse
import os
import sys

from integrations.mcp_server.server import LOOPBACK_HOSTS, build_server, http_app


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m integrations.mcp_server", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--transport", choices=("stdio", "http"), default="stdio")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--path", default="/mcp", help="HTTP path of the MCP endpoint")
    args = parser.parse_args(argv)

    server = build_server()
    if args.transport == "stdio":
        server.run("stdio")
        return 0

    token = os.environ.get("MCP_BEARER_TOKEN") or None
    if not token and args.host not in LOOPBACK_HOSTS:
        print("MCP_BEARER_TOKEN is required when serving HTTP on a non-loopback host.", file=sys.stderr)
        return 2
    if not token:
        print("warning: no MCP_BEARER_TOKEN set; serving without auth on loopback only.", file=sys.stderr)
    import uvicorn

    allowed = [h.strip() for h in os.environ.get("MCP_ALLOWED_HOSTS", "").split(",") if h.strip()]
    app = http_app(server, token=token, host=args.host, path=args.path, allowed_hosts=allowed or None)
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
