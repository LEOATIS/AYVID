"""Signed research-workspace identity.

The browser never chooses its workspace. The Next.js middleware
(``frontend/src/middleware.ts``) issues each browser an HttpOnly cookie
holding a random workspace id and an HMAC-SHA256 signature made with the
server-only secret ``AYVID_WORKSPACE_SECRET``. It strips any
client-sent workspace / user headers and forwards the id and signature
as ``X-Workspace-ID`` and ``X-Workspace-Signature``. This module checks
the signature with the same secret.

Rules (``resolve_actor``):

* Secret set: a workspace header must carry a valid signature, or the
  request is refused. With ``AYVID_REQUIRE_AUTH=true`` a missing header
  is refused too; otherwise it falls back to the local workspace.
* Secret unset and ``AYVID_REQUIRE_AUTH=true``: refused. A production
  deploy must not trust unsigned ids.
* Secret unset and ``AYVID_REQUIRE_AUTH=false``: dev fallback. The raw
  headers are trusted as before, and an error is logged once per
  process so it is not mistaken for a safe setup.

The user id is derived from the signed workspace id (one cookie = one
browser), so ``X-User-ID`` is ignored whenever a signature is checked.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
from dataclasses import dataclass

SIGNATURE_LABEL = "ayvid-workspace-v1:"
_ID_RE = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")
_SIG_RE = re.compile(r"^[0-9a-f]{64}$")

log = logging.getLogger("backend.workspace_auth")
_warned_dev_fallback = False


class WorkspaceAuthError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


@dataclass(frozen=True)
class ResolvedIdentity:
    workspace_id: str
    user_id: str
    verified: bool


def sign_workspace(workspace_id: str, secret: str) -> str:
    """Hex HMAC-SHA256(secret, label + workspace_id). Mirrors the middleware."""
    msg = (SIGNATURE_LABEL + workspace_id).encode()
    return hmac.new(secret.encode(), msg, hashlib.sha256).hexdigest()


def verify_workspace(workspace_id: str, signature: str, secret: str) -> bool:
    if not secret or not _ID_RE.match(workspace_id or ""):
        return False
    sig = (signature or "").strip().lower()
    if not _SIG_RE.match(sig):
        return False
    return hmac.compare_digest(sign_workspace(workspace_id, secret), sig)


def user_for_workspace(workspace_id: str) -> str:
    base = workspace_id[3:] if workspace_id.startswith("ws_") else workspace_id
    return f"user_{base}"[:64]


def _dev_fallback_warning() -> None:
    global _warned_dev_fallback
    if not _warned_dev_fallback:
        _warned_dev_fallback = True
        log.error(
            "AYVID_WORKSPACE_SECRET is not set: research workspaces trust the raw "
            "X-Workspace-ID / X-User-ID headers (dev fallback). Any API-key holder can "
            "read or write any workspace. Set AYVID_WORKSPACE_SECRET in the backend "
            "and the frontend before exposing this deploy."
        )


def resolve_actor(
    workspace_header: str | None,
    user_header: str | None,
    signature_header: str | None,
    *,
    secret: str | None,
    require_auth: bool,
    default_workspace: str,
    default_user: str,
) -> ResolvedIdentity:
    secret = (secret or "").strip()
    ws = (workspace_header or "").strip()

    if secret:
        if not ws:
            if require_auth:
                raise WorkspaceAuthError(401, "signed workspace identity required")
            return ResolvedIdentity(default_workspace, default_user, verified=False)
        if not verify_workspace(ws, signature_header or "", secret):
            raise WorkspaceAuthError(401, "invalid workspace signature")
        return ResolvedIdentity(ws, user_for_workspace(ws), verified=True)

    if require_auth:
        raise WorkspaceAuthError(503, "workspace identity is not configured on this deploy")

    _dev_fallback_warning()
    ws = ws or default_workspace
    user = (user_header or "").strip() or default_user
    if not _ID_RE.match(ws) or not _ID_RE.match(user):
        raise WorkspaceAuthError(400, "X-Workspace-ID / X-User-ID must be 1-64 chars of [A-Za-z0-9_-]")
    return ResolvedIdentity(ws, user, verified=False)


__all__ = [
    "SIGNATURE_LABEL",
    "ResolvedIdentity",
    "WorkspaceAuthError",
    "resolve_actor",
    "sign_workspace",
    "user_for_workspace",
    "verify_workspace",
]
