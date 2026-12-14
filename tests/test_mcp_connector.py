"""AYVID MCP server: HTTP client, tool handlers, MCP wiring and bearer gate (hermetic).

No network: the backend is replaced by an in-memory transport.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse

import anyio
import pytest

from integrations.mcp_server import tools
from integrations.mcp_server.auth import BearerTokenMiddleware
from integrations.mcp_server.client import API_KEY_HEADER, AyvidApiError, AyvidClient


class FakeBackend:
    """Records requests; answers with canned (status, body) per endpoint."""

    def __init__(self, replies: dict[str, tuple[int, object]] | None = None, exc: Exception | None = None):
        self.replies = replies or {}
        self.exc = exc
        self.calls: list[tuple[str, dict[str, list[str]], dict[str, str], float]] = []

    def __call__(self, url, headers, timeout):
        parts = urllib.parse.urlsplit(url)
        self.calls.append((parts.path, urllib.parse.parse_qs(parts.query), dict(headers), timeout))
        if self.exc:
            raise self.exc
        status, body = self.replies.get(parts.path.rsplit("/", 1)[-1], (200, {"ok": True}))
        return status, body if isinstance(body, bytes) else json.dumps(body).encode()


def _client(backend: FakeBackend, **kw) -> AyvidClient:
    return AyvidClient(base_url="https://api.example.test/", api_key="k-123", timeout=3.0,
                       transport=backend, **kw)


# ── client ────────────────────────────────────────────────────────────
def test_client_sends_key_header_timeout_and_query():
    backend = FakeBackend({"exposure": (200, {"companies": []})})
    out = _client(backend).get("exposure", {"ticker": "NVDA", "shock": None, "max_hops": 2})
    path, query, headers, timeout = backend.calls[0]
    assert out == {"companies": []}
    assert path == "/api/v1/connector/exposure"
    assert query == {"ticker": ["NVDA"], "max_hops": ["2"]}  # None params dropped
    assert headers[API_KEY_HEADER] == "k-123" and timeout == 3.0


def test_client_from_env_and_rejects_bad_scheme():
    c = AyvidClient.from_env({"AYVID_API_BASE": "https://x.test", "AYVID_API_KEY": "abc",
                              "AYVID_API_TIMEOUT": "7"})
    assert (c.base_url, c.api_key, c.timeout) == ("https://x.test", "abc", 7.0)
    assert AyvidClient.from_env({}).api_key is None
    with pytest.raises(ValueError):
        AyvidClient(base_url="file:///etc/passwd")


@pytest.mark.parametrize(("status", "body", "expected"), [
    (403, {"detail": "Invalid or missing API key"}, "rejected the API key"),
    (404, {"detail": "ticker ZZZZ is not in AYVID's research universe"}, "ZZZZ"),
    (422, {"detail": [{"loc": ["query", "max_hops"], "msg": "less than or equal to 3"}]}, "max_hops: less"),
    (429, {"detail": "Rate limit"}, "rate limit"),
    (500, b"<html>boom</html>", "HTTP 500"),
])
def test_client_maps_http_errors_to_clear_messages(status, body, expected):
    with pytest.raises(AyvidApiError, match=expected) as info:
        _client(FakeBackend({"metric": (status, body)})).get("metric", {"ticker": "X"})
    assert info.value.status == status


def test_client_reports_unreachable_backend_and_timeouts():
    with pytest.raises(AyvidApiError, match="Could not reach"):
        _client(FakeBackend(exc=urllib.error.URLError("refused"))).get("analogs", {})
    with pytest.raises(AyvidApiError, match="did not answer within 3s"):
        _client(FakeBackend(exc=TimeoutError())).get("analogs", {})
    with pytest.raises(AyvidApiError, match="not JSON"):
        _client(FakeBackend({"analogs": (200, b"nope")})).get("analogs", {})


# ── tool handlers ─────────────────────────────────────────────────────
def test_handlers_validate_then_call_the_right_endpoint():
    backend = FakeBackend()
    client = _client(backend)
    out = tools.trace_exposure(client, " nvda ", "CEO resigns", 3)
    assert out["notice"].startswith("Research data, not investment advice")
    tools.get_metric(client, "tsm", "gross margin", "FY2025")
    tools.find_analog_shocks(client, "cloud outage", 4)
    assert [(c[0].rsplit("/", 1)[-1], c[1]) for c in backend.calls] == [
        ("exposure", {"ticker": ["NVDA"], "shock": ["CEO resigns"], "max_hops": ["3"]}),
        ("metric", {"ticker": ["TSM"], "metric": ["gross margin"], "period": ["FY2025"]}),
        ("analogs", {"q": ["cloud outage"], "limit": ["4"]}),
    ]


@pytest.mark.parametrize("call", [
    lambda c: tools.trace_exposure(c, "NVDA", max_hops=0),
    lambda c: tools.trace_exposure(c, "NV DA"),
    lambda c: tools.trace_exposure(c, "NVDA", shock="x" * 501),
    lambda c: tools.get_metric(c, "TSM", ""),
    lambda c: tools.get_metric(c, "TSM", "REVENUE", "FY 2025; drop"),
    lambda c: tools.find_analog_shocks(c, "ab"),
    lambda c: tools.find_analog_shocks(c, "cloud outage", 50),
])
def test_handlers_reject_bad_input_without_calling_backend(call):
    backend = FakeBackend()
    with pytest.raises(tools.ToolInputError):
        call(_client(backend))
    assert backend.calls == []


# ── MCP wiring (needs the `mcp` package: pip install -e ".[mcp]") ─────
def _tool_payload(result) -> dict:
    """Structured content from call_tool across SDK versions."""
    if isinstance(result, tuple):  # 1.x: (content, structured)
        return result[1]
    structured = getattr(result, "structured_content", None) or getattr(result, "structuredContent", None)
    if structured is not None:
        return structured
    return json.loads(result[0].text if isinstance(result, list) else result.content[0].text)


def test_server_registers_three_tools_with_honest_hints():
    pytest.importorskip("mcp")
    from integrations.mcp_server.server import build_server

    server = build_server(_client(FakeBackend()))
    listed = anyio.run(server.list_tools)
    assert {t.name for t in listed} == {"trace_exposure", "get_metric", "find_analog_shocks"}
    for t in listed:
        ann = t.annotations.model_dump(by_alias=True, exclude_none=True)
        # get_metric refreshes cached fundamentals on the backend, so it is not read-only.
        assert ann["readOnlyHint"] is (t.name != "get_metric")
        assert ann["destructiveHint"] is False and ann["title"]
        assert len(t.name) <= 64 and t.description


def test_server_tool_call_round_trips_through_backend():
    pytest.importorskip("mcp")
    from integrations.mcp_server.server import build_server

    backend = FakeBackend({"metric": (200, {"metric": "REVENUE", "value": "90000.0"})})
    server = build_server(_client(backend))

    async def call():
        return await server.call_tool("get_metric", {"ticker": "TSM", "metric": "revenue"})

    payload = _tool_payload(anyio.run(call))
    assert payload["metric"] == "REVENUE" and "notice" in payload
    assert backend.calls[0][1]["ticker"] == ["TSM"]


def test_server_tool_errors_reach_the_client_with_their_message():
    pytest.importorskip("mcp")
    from integrations.mcp_server.server import build_server

    backend = FakeBackend({"metric": (404, {"detail": "metric 'ebitda' not available; available: REVENUE"})})
    server = build_server(_client(backend))

    async def call():
        return await server.call_tool("get_metric", {"ticker": "TSM", "metric": "ebitda"})

    with pytest.raises(Exception, match="metric 'ebitda' not available") as info:
        anyio.run(call)
    assert type(info.value).__name__ == "ToolError"


# ── bearer gate ───────────────────────────────────────────────────────
TOKEN = "t" * 40


async def _request(app, headers=(), path="/mcp"):
    sent: list[dict] = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(msg):
        sent.append(msg)

    await app({"type": "http", "path": path, "headers": list(headers)}, receive, send)
    return sent


async def _inner(scope, receive, send):
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b"inner"})


@pytest.mark.parametrize(("headers", "status"), [
    ([], 401),
    ([(b"authorization", b"Bearer wrong")], 401),
    ([(b"authorization", b"Basic " + TOKEN.encode())], 401),
    ([(b"authorization", b"Bearer " + TOKEN.encode())], 200),
    ([(b"Authorization", b"bearer " + TOKEN.encode())], 200),
])
def test_bearer_gate(headers, status):
    sent = anyio.run(_request, BearerTokenMiddleware(_inner, TOKEN), headers)
    assert sent[0]["status"] == status
    if status == 401:
        assert (b"www-authenticate", b'Bearer realm="ayvid-mcp"') in sent[0]["headers"]
    else:
        assert sent[1]["body"] == b"inner"


def test_bearer_gate_health_and_lifespan_pass_and_short_tokens_refused():
    app = BearerTokenMiddleware(_inner, TOKEN)
    assert anyio.run(_request, app, (), "/healthz")[0]["status"] == 200
    seen = []

    async def lifespan_app(scope, receive, send):
        seen.append(scope["type"])

    anyio.run(BearerTokenMiddleware(lifespan_app, TOKEN), {"type": "lifespan"}, None, None)
    assert seen == ["lifespan"]
    with pytest.raises(ValueError):
        BearerTokenMiddleware(_inner, "short")


def test_cli_refuses_public_http_without_token(monkeypatch):
    pytest.importorskip("mcp")
    from integrations.mcp_server.__main__ import main

    monkeypatch.delenv("MCP_BEARER_TOKEN", raising=False)
    assert main(["--transport", "http", "--host", "0.0.0.0"]) == 2
