"""Minimal HTTP client for the AYVID backend's read-only connector routes.

Standard library only (``urllib``), so the MCP server needs nothing beyond the
``mcp`` package. Every call is a GET with a timeout; failures become
``AyvidApiError`` with a message a person can act on.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

DEFAULT_BASE = "http://127.0.0.1:8000"
DEFAULT_TIMEOUT = 20.0
API_KEY_HEADER = "X-API-Key"  # backend.core.security.verify_api_key
USER_AGENT = "ayvid-mcp/0.1"
MAX_BODY_BYTES = 2_000_000

# (url, headers, timeout) -> (status, body bytes). Swapped out in tests.
Transport = Callable[[str, Mapping[str, str], float], tuple[int, bytes]]


class AyvidApiError(RuntimeError):
    """A backend call failed. ``str(exc)`` is safe to show to the user."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


def urllib_transport(url: str, headers: Mapping[str, str], timeout: float) -> tuple[int, bytes]:
    req = urllib.request.Request(url, headers=dict(headers), method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (scheme checked)
            return resp.status, resp.read(MAX_BODY_BYTES + 1)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(MAX_BODY_BYTES + 1)


@dataclass
class AyvidClient:
    base_url: str = DEFAULT_BASE
    api_key: str | None = None
    timeout: float = DEFAULT_TIMEOUT
    transport: Transport = field(default=urllib_transport, repr=False)

    def __post_init__(self) -> None:
        self.base_url = self.base_url.rstrip("/")
        if urllib.parse.urlsplit(self.base_url).scheme not in ("http", "https"):
            raise ValueError("AYVID_API_BASE must start with http:// or https://")

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> AyvidClient:
        env = os.environ if env is None else env
        timeout = env.get("AYVID_API_TIMEOUT")
        return cls(
            base_url=env.get("AYVID_API_BASE") or DEFAULT_BASE,
            api_key=env.get("AYVID_API_KEY") or None,
            timeout=float(timeout) if timeout else DEFAULT_TIMEOUT,
        )

    def get(self, path: str, params: Mapping[str, Any]) -> dict[str, Any]:
        query = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
        url = f"{self.base_url}/api/v1/connector/{path.lstrip('/')}" + (f"?{query}" if query else "")
        headers = {"Accept": "application/json", "User-Agent": USER_AGENT}
        if self.api_key:
            headers[API_KEY_HEADER] = self.api_key
        try:
            status, body = self.transport(url, headers, self.timeout)
        except TimeoutError as exc:
            raise AyvidApiError(
                f"AYVID backend at {self.base_url} did not answer within {self.timeout:g}s"
            ) from exc
        except OSError as exc:  # URLError, connection refused, DNS
            reason = getattr(exc, "reason", exc)
            raise AyvidApiError(f"Could not reach the AYVID backend at {self.base_url}: {reason}") from exc
        if len(body) > MAX_BODY_BYTES:
            raise AyvidApiError("AYVID backend response was too large", status)
        if status >= 400:
            raise AyvidApiError(_error_message(status, body, self.base_url), status)
        try:
            data = json.loads(body)
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise AyvidApiError("AYVID backend returned a response that is not JSON", status) from exc
        if not isinstance(data, dict):
            raise AyvidApiError("AYVID backend returned an unexpected response shape", status)
        return data


def _detail(body: bytes) -> str | None:
    try:
        data = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
    detail = data.get("detail") if isinstance(data, dict) else None
    if isinstance(detail, list):  # FastAPI validation errors
        parts = []
        for err in detail[:5]:
            loc = ".".join(str(p) for p in err.get("loc", [])[1:]) if isinstance(err, dict) else ""
            msg = err.get("msg", "") if isinstance(err, dict) else str(err)
            parts.append(f"{loc}: {msg}" if loc else msg)
        return "; ".join(parts)
    return str(detail)[:500] if detail else None


def _error_message(status: int, body: bytes, base: str) -> str:
    detail = _detail(body)
    if status in (401, 403):
        return "AYVID backend rejected the API key. Set AYVID_API_KEY to a key the backend accepts."
    if status == 404:
        return detail or "Not found in AYVID's data."
    if status == 422:
        return f"Invalid request: {detail}" if detail else "Invalid request."
    if status == 429:
        return "AYVID backend rate limit reached; try again in a minute."
    if status >= 500:
        return f"AYVID backend error (HTTP {status}) at {base}."
    return detail or f"AYVID backend returned HTTP {status}."
