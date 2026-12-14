"""AYVID MCP server: three read-only research tools over the AYVID backend.

Works with the official ``mcp`` Python SDK 1.x (``FastMCP``) and 2.x
(``MCPServer``). Transports: stdio for local clients, streamable HTTP for
remote ones (behind ``BearerTokenMiddleware``; see ``auth.py`` for the OAuth
plan the connector directory needs).
"""

from __future__ import annotations

import functools
from typing import Annotated, Any

import anyio
from pydantic import Field

from integrations.mcp_server import tools
from integrations.mcp_server.auth import BearerTokenMiddleware
from integrations.mcp_server.client import AyvidApiError, AyvidClient

SERVER_NAME = "ayvid"
INSTRUCTIONS = (
    "AYVID traces a market shock (outage, CEO change, export rule) to the companies "
    "exposed to it through a supplier/customer/competitor graph, and computes financial "
    "figures from SEC EDGAR XBRL in code, citing each number. All tools are read-only "
    "research lookups; none places trades or changes data."
)


def _server_class() -> tuple[type, int]:
    try:
        from mcp.server.mcpserver import MCPServer

        return MCPServer, 2
    except ImportError:
        from mcp.server.fastmcp import FastMCP

        return FastMCP, 1


def _annotations(title: str, *, open_world: bool, read_only: bool = True) -> Any:
    from mcp.types import ToolAnnotations

    # idempotentHint stays True: a repeat call with the same arguments
    # changes nothing further (a cache top-up converges on the same data).
    return ToolAnnotations(
        title=title, readOnlyHint=read_only, destructiveHint=False, idempotentHint=True,
        openWorldHint=open_world,
    )


def _tool_error() -> type[Exception]:
    try:
        from mcp.server.mcpserver.exceptions import ToolError
    except ImportError:
        from mcp.server.fastmcp.exceptions import ToolError
    return ToolError


async def _run(fn: Any, *args: Any) -> dict[str, Any]:
    """Run a blocking handler (urllib) off the event loop.

    Expected failures are re-raised as the SDK's ``ToolError`` so their message
    reaches the client; anything else stays a crash with a generic message.
    """
    try:
        return await anyio.to_thread.run_sync(functools.partial(fn, *args))
    except (AyvidApiError, tools.ToolInputError) as exc:
        raise _tool_error()(str(exc)) from exc


def build_server(client: AyvidClient | None = None) -> Any:
    """Create the MCP server with its three tools bound to ``client``."""
    client = client or AyvidClient.from_env()
    cls, _major = _server_class()
    server = cls(SERVER_NAME, instructions=INSTRUCTIONS)

    @server.tool(
        name="trace_exposure",
        title="Trace shock exposure",
        description=tools.TRACE_EXPOSURE_DESC,
        annotations=_annotations("Trace shock exposure", open_world=False),
    )
    async def trace_exposure(
        ticker: Annotated[str, Field(description="Ticker at the center of the shock, e.g. NVDA")],
        shock: Annotated[str | None, Field(description="Short description of the shock (context only)")] = None,
        max_hops: Annotated[int, Field(ge=1, le=tools.MAX_HOPS, description="Graph hops to follow, 1-3")] = 2,
    ) -> dict[str, Any]:
        return await _run(tools.trace_exposure, client, ticker, shock, max_hops)

    @server.tool(
        name="get_metric",
        title="Get cited financial metric",
        description=tools.GET_METRIC_DESC,
        # May top up AYVID's SEC EDGAR cache, so it can reach an outside system
        # and the backend route rewrites stored observations: not read-only.
        annotations=_annotations("Get cited financial metric", open_world=True, read_only=False),
    )
    async def get_metric(
        ticker: Annotated[str, Field(description="Company ticker, e.g. TSM")],
        metric: Annotated[str, Field(description="Metric code or name, e.g. REVENUE or 'gross margin'")],
        period: Annotated[str | None, Field(description="Fiscal period such as FY2025; omit for latest")] = None,
    ) -> dict[str, Any]:
        return await _run(tools.get_metric, client, ticker, metric, period)

    @server.tool(
        name="find_analog_shocks",
        title="Find analog shocks",
        description=tools.FIND_ANALOGS_DESC,
        annotations=_annotations("Find analog shocks", open_world=False),
    )
    async def find_analog_shocks(
        description: Annotated[str, Field(description="What happened, in plain words")],
        limit: Annotated[int, Field(ge=1, le=20, description="Maximum analogs to return")] = 5,
    ) -> dict[str, Any]:
        return await _run(tools.find_analog_shocks, client, description, limit)

    return server


LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")


def _transport_security(host: str, allowed_hosts: list[str] | None) -> Any:
    """DNS-rebinding settings: explicit allow-list, SDK default on loopback, else off.

    Off for a public bind because the reverse proxy's Host header is not known
    here; the bearer token (later OAuth) is the gate. Set MCP_ALLOWED_HOSTS to
    turn host checking back on.
    """
    from mcp.server.transport_security import TransportSecuritySettings

    if allowed_hosts:
        return TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=allowed_hosts,
            allowed_origins=[f"https://{h.split(':')[0]}" for h in allowed_hosts],
        )
    if host in LOOPBACK_HOSTS:
        return None  # SDK enables loopback-only protection itself
    return TransportSecuritySettings(enable_dns_rebinding_protection=False)


def http_app(
    server: Any,
    *,
    token: str | None,
    host: str = "127.0.0.1",
    path: str = "/mcp",
    allowed_hosts: list[str] | None = None,
) -> Any:
    """Streamable HTTP ASGI app (stateless, JSON responses), gated by a bearer token if given."""
    _cls, major = _server_class()
    security = _transport_security(host, allowed_hosts)
    if major >= 2:
        app = server.streamable_http_app(
            streamable_http_path=path, stateless_http=True, json_response=True, host=host,
            transport_security=security,
        )
    else:  # FastMCP 1.x reads these from its settings object
        server.settings.streamable_http_path = path
        server.settings.stateless_http = True
        server.settings.json_response = True
        server.settings.host = host
        if security is not None and hasattr(server.settings, "transport_security"):
            server.settings.transport_security = security
        app = server.streamable_http_app()
    return BearerTokenMiddleware(app, token) if token else app
