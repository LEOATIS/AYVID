"""Bearer-token gate for the streamable HTTP transport.

This is an interim control for self-hosted and private use: every HTTP
request must carry ``Authorization: Bearer <MCP_BEARER_TOKEN>``.

Directory note (see docs/claude-directory-submission.md): Claude's connector
directory takes OAuth 2.0 for servers that act on a user's account, or no
authentication for public data. A shared static token is only offered to some
organizations, in beta, so it is not a directory path. The OAuth plan, not
built here on purpose:

* Put an existing authorization server in front (Auth0, Cognito, Keycloak, or
  Supabase/Clerk if AYVID's site already uses one) rather than hand-rolling one.
* Serve RFC 9728 protected-resource metadata at
  ``/.well-known/oauth-protected-resource`` with ``resource`` equal to the public
  MCP URL and the issuer first in ``authorization_servers``.
* Answer unauthenticated requests with ``401`` and
  ``WWW-Authenticate: Bearer resource_metadata="<that URL>"``.
* Validate access tokens (signature, ``iss``, ``aud`` == resource, expiry) in
  place of ``BearerTokenMiddleware``; the MCP SDK's ``TokenVerifier`` hook fits.
* Allow redirect URIs ``https://claude.ai/api/mcp/auth_callback`` and loopback
  ``http://localhost/callback`` / ``http://127.0.0.1/callback`` on any port, with
  S256 PKCE, and support CIMD or DCR.
"""

from __future__ import annotations

import hmac
import json
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

MIN_TOKEN_LENGTH = 32
OPEN_PATHS = frozenset({"/healthz"})


class BearerTokenMiddleware:
    """Pure-ASGI middleware: reject HTTP requests without the expected bearer token."""

    def __init__(self, app: ASGIApp, token: str) -> None:
        if len(token) < MIN_TOKEN_LENGTH:
            raise ValueError(f"MCP_BEARER_TOKEN must be at least {MIN_TOKEN_LENGTH} characters")
        self.app = app
        self._token = token.encode()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":  # lifespan / websocket pass through
            await self.app(scope, receive, send)
            return
        if scope.get("path") in OPEN_PATHS:
            await _json(send, 200, {"status": "ok"})
            return
        if self._authorized(scope):
            await self.app(scope, receive, send)
            return
        await _json(
            send, 401, {"error": "unauthorized", "error_description": "Missing or invalid bearer token"},
            [(b"www-authenticate", b'Bearer realm="ayvid-mcp"')],
        )

    def _authorized(self, scope: Scope) -> bool:
        for name, value in scope.get("headers") or []:
            if name.lower() == b"authorization":
                scheme, _, presented = value.partition(b" ")
                if scheme.lower() == b"bearer" and presented:
                    return hmac.compare_digest(presented.strip(), self._token)
        return False


async def _json(
    send: Send, status: int, body: dict[str, Any], extra: list[tuple[bytes, bytes]] | None = None
) -> None:
    payload = json.dumps(body).encode()
    headers = [(b"content-type", b"application/json"), (b"content-length", str(len(payload)).encode())]
    await send({"type": "http.response.start", "status": status, "headers": headers + (extra or [])})
    await send({"type": "http.response.body", "body": payload})
