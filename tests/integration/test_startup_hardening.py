"""App setup hardening: orphaned usage purge, session key, no OpenAPI in prod."""

from __future__ import annotations

import logging

import pytest
from fastapi.testclient import TestClient
from flyfun_common.db import get_engine, reset_engine
from flyfun_common.db.models import Base, UserRow
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session
from starlette.middleware.sessions import SessionMiddleware

from flightforms.api import keys
from flightforms.db.maintenance import purge_orphaned_usage
from flightforms.db.models import AppBase, Usage

SECRET = "test-secret-key-for-startup-hardening"


def _user(uid: str) -> UserRow:
    return UserRow(
        id=uid, provider="google", provider_sub=f"sub-{uid}",
        email=f"{uid}@example.invalid", display_name=uid,
    )


def _usage(uid: str) -> Usage:
    return Usage(user_id=uid, endpoint="generate", airport_icao="ZZZZ", form_id="gar")


@pytest.fixture
def db():
    eng = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(eng)
    AppBase.metadata.create_all(eng)
    with Session(eng) as session:
        yield session


# ── Orphaned usage purge ─────────────────────────────────────────────────────

def test_purge_deletes_only_rows_of_missing_users(db):
    db.add(_user("user-kept"))
    db.add_all([_usage("user-kept"), _usage("user-kept"), _usage("user-gone"), _usage("user-gone")])
    db.commit()

    assert purge_orphaned_usage(db) == 2
    db.commit()
    assert db.scalars(select(Usage.user_id)).all() == ["user-kept", "user-kept"]


def test_purge_refuses_when_users_table_is_empty(db):
    db.add_all([_usage("user-a"), _usage("user-b")])
    db.commit()

    assert purge_orphaned_usage(db) == 0
    assert db.scalar(select(func.count()).select_from(Usage)) == 2


def test_purge_runs_at_startup_and_logs_only_a_count(monkeypatch, tmp_path, caplog):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("JWT_SECRET", SECRET)
    reset_engine()
    eng = get_engine(f"sqlite:///{tmp_path / 'startup.db'}")
    Base.metadata.create_all(eng)
    AppBase.metadata.create_all(eng)
    with Session(eng) as s:
        s.add(_user("user-kept"))
        s.add_all([_usage("user-kept"), _usage("user-deleted-elsewhere")])
        s.commit()
    try:
        from flightforms.api.app import create_app

        caplog.set_level(logging.INFO)
        with TestClient(create_app()):  # runs the lifespan
            pass
        with Session(eng) as s:
            assert s.scalars(select(Usage.user_id)).all() == ["user-kept"]
        assert "Purged 1 usage rows" in caplog.text
        assert "user-deleted-elsewhere" not in caplog.text
    finally:
        reset_engine()


# ── Session middleware key ───────────────────────────────────────────────────

def test_session_key_is_derived_not_the_jwt_secret(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", SECRET)
    key = keys.session_middleware_secret()
    assert key != SECRET and SECRET not in key
    assert len(key) == 64  # 32 bytes, hex
    assert key == keys.session_middleware_secret()  # deterministic across processes
    assert key != keys.derive_secret("another-purpose")
    monkeypatch.setenv("JWT_SECRET", SECRET + "-rotated")
    assert keys.session_middleware_secret() != key  # rotates with JWT_SECRET


def test_hkdf_matches_rfc5869_test_case_1():
    okm = keys._hkdf_sha256(
        bytes.fromhex("0b" * 22),
        salt=bytes.fromhex("000102030405060708090a0b0c"),
        info=bytes.fromhex("f0f1f2f3f4f5f6f7f8f9"),
        length=42,
    )
    assert okm.hex() == (
        "3cb25f25faacd57a90434f64d0362f2a2d2d0a90cf1a5a4c5db02d56ecc4c5bf"
        "34007208d5b887185865"
    )


def test_app_signs_sessions_with_the_derived_key(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("JWT_SECRET", SECRET)
    from flightforms.api.app import create_app

    app = create_app()
    [mw] = [m for m in app.user_middleware if m.cls is SessionMiddleware]
    assert mw.kwargs["secret_key"] == keys.session_middleware_secret()
    assert mw.kwargs["secret_key"] != SECRET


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
