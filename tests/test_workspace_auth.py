"""Signed research-workspace identity: forged or unsigned workspace ids are refused."""

from __future__ import annotations

import hashlib
import hmac

import pytest

from backend.core.workspace_auth import (
    WorkspaceAuthError,
    resolve_actor,
    sign_workspace,
    user_for_workspace,
    verify_workspace,
)

SECRET = "test-workspace-secret-not-real"
WS = "ws_0123456789abcdef0123456789abcdef"
DEFAULTS = {"default_workspace": "ws_local", "default_user": "user_local"}


def _resolve(ws, user, sig, *, secret=SECRET, require_auth=True):
    return resolve_actor(ws, user, sig, secret=secret, require_auth=require_auth, **DEFAULTS)


def test_signature_matches_the_middleware_formula():
    # frontend/src/lib/workspace.ts: HMAC-SHA256(secret, "ayvid-workspace-v1:" + id), hex
    expected = hmac.new(SECRET.encode(), f"ayvid-workspace-v1:{WS}".encode(), hashlib.sha256).hexdigest()
    assert sign_workspace(WS, SECRET) == expected


def test_valid_signature_resolves_and_binds_user():
    ident = _resolve(WS, "user_someone_else", sign_workspace(WS, SECRET))
    assert ident.workspace_id == WS
    assert ident.user_id == user_for_workspace(WS)  # client X-User-ID ignored
    assert ident.verified


@pytest.mark.parametrize(
    "sig",
    [
        None,
        "",
        "0" * 64,
        sign_workspace(WS, "another-secret"),
        sign_workspace("ws_partner_fund", SECRET),  # signature for a different workspace
        sign_workspace(WS, SECRET)[:-1],
        "not-hex" * 9,
    ],
)
def test_bad_or_missing_signature_is_refused(sig):
    with pytest.raises(WorkspaceAuthError) as exc:
        _resolve(WS, None, sig)
    assert exc.value.status == 401


def test_forged_id_for_another_workspace_is_refused_even_without_require_auth():
    with pytest.raises(WorkspaceAuthError):
        _resolve("ws_partner_fund", "user_partner", None, require_auth=False)


def test_missing_identity_refused_when_auth_required():
    with pytest.raises(WorkspaceAuthError) as exc:
        _resolve(None, None, None)
    assert exc.value.status == 401


def test_missing_identity_falls_back_to_local_when_auth_not_required():
    ident = _resolve(None, None, None, require_auth=False)
    assert (ident.workspace_id, ident.user_id, ident.verified) == ("ws_local", "user_local", False)


def test_no_secret_with_auth_required_fails_closed():
    with pytest.raises(WorkspaceAuthError) as exc:
        _resolve(WS, None, None, secret=None)
    assert exc.value.status == 503


def test_no_secret_dev_fallback_trusts_headers_and_logs(caplog):
    import backend.core.workspace_auth as wa

    wa._warned_dev_fallback = False
    with caplog.at_level("ERROR", logger="backend.workspace_auth"):
        ident = _resolve("ws_partner_fund", "user_partner", None, secret="", require_auth=False)
    assert (ident.workspace_id, ident.user_id) == ("ws_partner_fund", "user_partner")
    assert any("AYVID_WORKSPACE_SECRET" in r.message for r in caplog.records)


def test_dev_fallback_still_validates_header_shape():
    with pytest.raises(WorkspaceAuthError) as exc:
        _resolve("../etc", None, None, secret=None, require_auth=False)
    assert exc.value.status == 400


def test_verify_rejects_malformed_ids():
    assert not verify_workspace("../etc", sign_workspace("../etc", SECRET), SECRET)
    assert not verify_workspace(WS, sign_workspace(WS, SECRET), "")


# ── through the research routes ──────────────────────────────────────


@pytest.fixture
def signed_client(tmp_path, monkeypatch):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from backend.api.v1.endpoints import research_routes
    from backend.core.main import app
    from backend.core.security import verify_api_key
    from backend.services.research_seed import seed_research_db
    from backend.services.research_store import ResearchStore
    from shared.config import settings

    store = ResearchStore(tmp_path / "research.db")
    seed_research_db(store, force=True)
    monkeypatch.setattr(settings, "AYVID_WORKSPACE_SECRET", SECRET, raising=False)
    monkeypatch.setattr(settings, "AYVID_REQUIRE_AUTH", True)
    monkeypatch.setattr(settings, "RESEARCH_LIVE_EDGAR", False)
    monkeypatch.setattr(settings, "RESEARCH_LLM_SYNTHESIS", False)
    monkeypatch.setattr(settings, "RESEARCH_LIVE_PRICES", False)
    app.dependency_overrides[research_routes.get_store] = lambda: store
    app.dependency_overrides[verify_api_key] = lambda: "test-key"
    yield TestClient(app)
    app.dependency_overrides.clear()


def _signed(ws):
    return {"X-Workspace-ID": ws, "X-Workspace-Signature": sign_workspace(ws, SECRET)}


def test_route_refuses_unsigned_and_forged_workspace(signed_client):
    from backend.services.research_seed import PRIVATE_DEMO_THESIS_ID

    assert signed_client.get("/api/v1/theses").status_code == 401
    forged = {"X-Workspace-ID": "ws_partner_fund", "X-User-ID": "user_partner"}
    assert signed_client.get(f"/api/v1/theses/{PRIVATE_DEMO_THESIS_ID}", headers=forged).status_code == 401
    bad = {"X-Workspace-ID": "ws_partner_fund", "X-Workspace-Signature": "0" * 64}
    assert signed_client.get(f"/api/v1/theses/{PRIVATE_DEMO_THESIS_ID}", headers=bad).status_code == 401


def test_route_scopes_writes_to_the_signed_workspace(signed_client):
    from backend.services.research_seed import PRIVATE_DEMO_THESIS_ID

    mine = _signed(WS)
    assert signed_client.get("/api/v1/theses", headers=mine).status_code == 200
    # the partner fund's private thesis stays private to a signed stranger
    assert signed_client.get(f"/api/v1/theses/{PRIVATE_DEMO_THESIS_ID}", headers=mine).status_code == 403
    # its genuine owner, with a valid signature, still reads it
    owner = _signed("ws_partner_fund")
    assert signed_client.get(f"/api/v1/theses/{PRIVATE_DEMO_THESIS_ID}", headers=owner).status_code == 200
