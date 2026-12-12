"""flyfun-common 0.6.18 adoption: scoped tokens, Origin check, trusted hosts.

Production auth mode against a real SQLite database with real credentials
(session JWTs, `ff_` tokens with and without a scope). Dummy data only.
"""

from __future__ import annotations

import hashlib

import pytest
from fastapi.testclient import TestClient
from flyfun_common.auth import create_token
from flyfun_common.db import get_engine, reset_engine
from flyfun_common.db.models import ApiTokenRow, Base, UserRow
from sqlalchemy.orm import Session

from flightforms.api import app as app_module
from flightforms.db.models import AppBase
from tests.conftest import make_aircraft, make_flight, make_pilot

SECRET = "test-secret-key-for-auth-hardening"
UID = "test-user-hardening"
CLI_TOKEN = "ff_dummy-unscoped-cli-token"
MCP_TOKEN = "ff_dummy-mcp-connector-token"


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("JWT_SECRET", SECRET)
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://forms.example.invalid")
    reset_engine()
    eng = get_engine(f"sqlite:///{tmp_path / 'hardening.db'}")
    Base.metadata.create_all(eng)
    AppBase.metadata.create_all(eng)
    with Session(eng) as db:
        db.add(UserRow(
            id=UID, provider="google", provider_sub="sub-hardening",
            email="hardening@example.invalid", display_name="Hardening Test",
        ))
        db.flush()
        for raw, scope in ((CLI_TOKEN, None), (MCP_TOKEN, "mcp")):
            db.add(ApiTokenRow(
                user_id=UID, token_hash=hashlib.sha256(raw.encode()).hexdigest(),
                name=f"token-{scope}", scope=scope,
            ))
        db.commit()
    yield TestClient(app_module.create_app())
    reset_engine()


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _session_jwt() -> str:
    return create_token(UID, "hardening@example.invalid", "Hardening Test", SECRET)


def _generate_body() -> dict:
    return {
        "airport": "LSGS",
        "form": "lsgs",
        "flight": make_flight(origin="ZZZZ", destination="LSGS").model_dump(),
        "aircraft": make_aircraft().model_dump(),
        "crew": [make_pilot().model_dump()],
        "passengers": [],
    }


# ── Tokens ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("token", [CLI_TOKEN, "session-jwt"])
def test_cli_token_and_app_session_reach_the_api(client, token):
    headers = _bearer(_session_jwt() if token == "session-jwt" else token)
    assert client.get("/airports", headers=headers).status_code == 200
    assert client.get("/airports/LSGS", headers=headers).status_code == 200
    assert client.post("/validate", json=_generate_body(), headers=headers).status_code == 200
    resp = client.post("/generate", json=_generate_body(), headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"] == "application/pdf"


@pytest.mark.parametrize("method, path", [
    ("GET", "/airports"),
    ("GET", "/airports/LSGS"),
    ("POST", "/validate"),
    ("POST", "/generate"),
    ("POST", "/prefill"),
    ("GET", "/account/export"),
    ("GET", "/auth/me"),
])
def test_mcp_token_reaches_nothing(client, method, path):
    """Forms has no MCP connector: weather's `mcp` tokens are default-deny here."""
    resp = client.request(method, path, json=_generate_body() if method == "POST" else None,
                          headers=_bearer(MCP_TOKEN))
    assert resp.status_code == 403, (path, resp.status_code)


def test_account_deletion_needs_a_session(client):
    assert client.delete("/auth/account", headers=_bearer(CLI_TOKEN)).status_code == 403


# ── Origin check on cookie-authenticated writes ─────────────────────────────

@pytest.fixture
def cookie_client(client):
    client.cookies.set("flyfun_auth", _session_jwt())
    yield client
    client.cookies.clear()


def test_cross_origin_cookie_post_refused(cookie_client):
    resp = cookie_client.post("/validate", json=_generate_body(),
                              headers={"Origin": "https://sibling.flyfun.aero"})
    assert resp.status_code == 403


def test_cross_origin_cookie_delete_refused(cookie_client):
    resp = cookie_client.delete("/auth/account", headers={"Origin": "https://sibling.flyfun.aero"})
    assert resp.status_code == 403


@pytest.mark.parametrize("origin", ["https://forms.example.invalid", "http://testserver"])
def test_same_origin_cookie_post_allowed(cookie_client, origin):
    resp = cookie_client.post("/validate", json=_generate_body(), headers={"Origin": origin})
    assert resp.status_code == 200


def test_bearer_post_with_foreign_origin_not_checked(client):
    resp = client.post("/validate", json=_generate_body(),
                       headers={**_bearer(_session_jwt()), "Origin": "https://sibling.flyfun.aero"})
    assert resp.status_code == 200


def test_apple_form_post_callback_is_exempt(cookie_client):
    # Apple's web sign-in POSTs the callback from appleid.apple.com. Whatever the
    # handler then says (no OAuth state here), it must not be the Origin 403.
    resp = cookie_client.post("/auth/callback/apple", data={"code": "x", "state": "y"},
                              headers={"Origin": "https://appleid.apple.com"},
                              follow_redirects=False)
    assert "Cross-origin request refused" not in resp.text
    # Control: the same request to a non-exempt path is refused.
    other = cookie_client.post("/validate", json=_generate_body(),
                               headers={"Origin": "https://appleid.apple.com"})
    assert other.status_code == 403


# ── Trusted hosts ────────────────────────────────────────────────────────────

def test_unknown_host_refused(client):
    resp = client.get("/health", headers={"Host": "evil.example.invalid"})
    assert resp.status_code == 400


def test_default_hosts_production(monkeypatch):
    monkeypatch.delenv("ALLOWED_HOSTS", raising=False)
    monkeypatch.setenv("ENVIRONMENT", "production")
    assert app_module.allowed_hosts() == ["forms.flyfun.aero", "localhost", "127.0.0.1"]


def test_default_hosts_dev(monkeypatch):
    monkeypatch.delenv("ALLOWED_HOSTS", raising=False)
    monkeypatch.setenv("ENVIRONMENT", "development")
    hosts = app_module.allowed_hosts()
    assert {"forms.flyfun.aero", "localhost", "127.0.0.1", "localhost.ro-z.me"} <= set(hosts)


def test_hosts_from_env(monkeypatch):
    monkeypatch.setenv("ALLOWED_HOSTS", " forms.flyfun.aero , staging.example.invalid ,")
    assert app_module.allowed_hosts() == ["forms.flyfun.aero", "staging.example.invalid"]


def test_health_check_host_served_in_production(monkeypatch, tmp_path):
    """The container's HEALTHCHECK calls http://localhost:8030/health."""
    monkeypatch.delenv("ALLOWED_HOSTS", raising=False)
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("JWT_SECRET", SECRET)
    client = TestClient(app_module.create_app(), base_url="http://localhost:8030")
    assert client.get("/health").status_code == 200
    assert client.get("/health", headers={"Host": "forms.flyfun.aero"}).status_code == 200
    assert client.get("/health", headers={"Host": "other.flyfun.aero"}).status_code == 400


def test_public_base_url_must_be_https_in_production(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("JWT_SECRET", SECRET)
    monkeypatch.setenv("PUBLIC_BASE_URL", "http://forms.example.invalid")
    with pytest.raises(ValueError):
        app_module.create_app()
