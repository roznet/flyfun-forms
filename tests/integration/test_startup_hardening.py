"""App setup hardening: orphaned usage purge, session key, no OpenAPI in prod."""

from __future__ import annotations

import logging

from fastapi.testclient import TestClient
from flyfun_common.auth import derive_secret, session_middleware_secret
from flyfun_common.db import get_engine, reset_engine
from flyfun_common.db.models import Base, UserRow
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.middleware.sessions import SessionMiddleware

from flightforms.db.models import AppBase, Usage

SECRET = "test-secret-key-for-startup-hardening"


def _user(uid: str) -> UserRow:
    return UserRow(
        id=uid, provider="google", provider_sub=f"sub-{uid}",
        email=f"{uid}@example.invalid", display_name=uid,
    )


def _usage(uid: str) -> Usage:
    return Usage(user_id=uid, endpoint="generate", airport_icao="ZZZZ", form_id="gar")


# ── Orphaned usage purge (flyfun-common purge_orphans) ───────────────────────

def _start(monkeypatch, tmp_path, seed):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("JWT_SECRET", SECRET)
    reset_engine()
    eng = get_engine(f"sqlite:///{tmp_path / 'startup.db'}")
    Base.metadata.create_all(eng)
    AppBase.metadata.create_all(eng)
    with Session(eng) as s:
        seed(s)
        s.commit()
    from flightforms.api.app import create_app

    with TestClient(create_app()):  # runs the lifespan
        pass
    return eng


def test_purge_runs_at_startup_and_logs_only_a_count(monkeypatch, tmp_path, caplog):
    caplog.set_level(logging.INFO)

    def seed(s):
        s.add(_user("user-kept"))
        s.add_all([_usage("user-kept"), _usage("user-deleted-elsewhere"), _usage("user-deleted-elsewhere")])

    try:
        eng = _start(monkeypatch, tmp_path, seed)
        with Session(eng) as s:
            assert s.scalars(select(Usage.user_id)).all() == ["user-kept"]
        assert "deleted 2 rows of 1 deleted users" in caplog.text
        assert "user-deleted-elsewhere" not in caplog.text
    finally:
        reset_engine()


def test_purge_refuses_when_users_table_is_empty(monkeypatch, tmp_path):
    try:
        eng = _start(monkeypatch, tmp_path, lambda s: s.add_all([_usage("user-a"), _usage("user-b")]))
        with Session(eng) as s:
            assert len(s.scalars(select(Usage.user_id)).all()) == 2
    finally:
        reset_engine()


# ── Session middleware key ───────────────────────────────────────────────────

def test_session_key_is_derived_not_the_jwt_secret(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", SECRET)
    key = session_middleware_secret()
    assert key != SECRET and SECRET not in key
    assert key == derive_secret("starlette-session")


def test_session_key_unchanged_from_the_interim_local_helper(monkeypatch):
    """The previous release derived this key locally (HKDF-SHA256, same salt and
    purpose). Moving to the library must not invalidate sessions again."""
    monkeypatch.setenv("JWT_SECRET", "abc")
    assert session_middleware_secret() == (
        "59ab10483b2c39877d6c28e5ad3968a314ffb326ec97f4d64aa0c21c07fa0e0d"
    )


def test_app_signs_sessions_with_the_derived_key(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("JWT_SECRET", SECRET)
    from flightforms.api.app import create_app

    app = create_app()
    [mw] = [m for m in app.user_middleware if m.cls is SessionMiddleware]
    assert mw.kwargs["secret_key"] == session_middleware_secret()


# ── OpenAPI schema ───────────────────────────────────────────────────────────

def test_openapi_hidden_in_production(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("JWT_SECRET", SECRET)
    from flightforms.api.app import create_app

    client = TestClient(create_app())
    assert client.get("/openapi.json").status_code == 404
    assert client.get("/docs").status_code == 404


def test_openapi_served_in_dev(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "development")
    from flightforms.api.app import create_app

    assert TestClient(create_app()).get("/openapi.json").status_code == 200
