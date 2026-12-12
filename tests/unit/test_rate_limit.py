"""Per-user form-fill rate limit, counted over the usage log."""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from flightforms.api import rate_limit
from flightforms.db.models import AppBase, Usage


@pytest.fixture
def db(monkeypatch):
    # The limit is skipped in dev mode, which is how the rest of the suite runs
    monkeypatch.setattr(rate_limit, "is_dev_mode", lambda: False)
    engine = create_engine("sqlite:///:memory:")
    AppBase.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


def _log(db, user_id, n, endpoint="generate", age=timedelta(0)):
    when = datetime.now(timezone.utc) - age
    for _ in range(n):
        db.add(Usage(user_id=user_id, endpoint=endpoint, airport_icao="ZZZZ", form_id="gar", timestamp=when))
    db.flush()


def test_allows_under_limit(db):
    _log(db, "user-a", 2)
    assert rate_limit.check_fill_rate(db, "user-a", limit=3)


def test_blocks_at_limit(db):
    _log(db, "user-a", 3)
    assert not rate_limit.check_fill_rate(db, "user-a", limit=3)


def test_prefill_counts_towards_the_same_limit(db):
    _log(db, "user-a", 2)
    _log(db, "user-a", 1, endpoint="prefill")
    assert not rate_limit.check_fill_rate(db, "user-a", limit=3)


def test_other_endpoints_do_not_count(db):
    _log(db, "user-a", 3, endpoint="validate")
    assert rate_limit.check_fill_rate(db, "user-a", limit=3)


def test_rows_outside_window_do_not_count(db):
    _log(db, "user-a", 3, age=timedelta(hours=2))
    assert rate_limit.check_fill_rate(db, "user-a", limit=3, window=timedelta(hours=1))


def test_limit_is_per_user(db):
    _log(db, "user-a", 3)
    assert rate_limit.check_fill_rate(db, "user-b", limit=3)


def test_enforce_raises_429_with_retry_after(db):
    _log(db, "user-a", rate_limit.FILL_LIMIT)
    with pytest.raises(HTTPException) as exc:
        rate_limit.enforce_fill_rate(db, "user-a")
    assert exc.value.status_code == 429
    assert exc.value.headers["Retry-After"] == "3600"


def test_dev_mode_skips_limit(db, monkeypatch):
    monkeypatch.setattr(rate_limit, "is_dev_mode", lambda: True)
    _log(db, "user-a", 5)
    assert rate_limit.check_fill_rate(db, "user-a", limit=1)


# ── Lookups (/validate, /email-text, /airports*): in memory ──────────────────

def test_lookup_allows_up_to_limit_then_blocks():
    limiter = rate_limit.LookupRateLimiter(limit=3, window=timedelta(seconds=60))
    assert [limiter.hit("user-a", now=t) for t in (0, 1, 2)] == [None, None, None]
    retry = limiter.hit("user-a", now=3)
    assert retry == pytest.approx(57)  # the first hit leaves the window at t=60


def test_lookup_window_slides():
    limiter = rate_limit.LookupRateLimiter(limit=2, window=timedelta(seconds=60))
    limiter.hit("user-a", now=0)
    limiter.hit("user-a", now=30)
    assert limiter.hit("user-a", now=59) is not None
    assert limiter.hit("user-a", now=61) is None


def test_lookup_limit_is_per_user():
    limiter = rate_limit.LookupRateLimiter(limit=1, window=timedelta(seconds=60))
    assert limiter.hit("user-a", now=0) is None
    assert limiter.hit("user-b", now=0) is None
    assert limiter.hit("user-a", now=1) is not None


def test_lookup_routes_return_429_with_retry_after(monkeypatch):
    import os

    os.environ.setdefault("ENVIRONMENT", "development")
    os.environ.setdefault("JWT_SECRET", "test-secret-key-for-pytest")
    from fastapi.testclient import TestClient
    from flyfun_common.db import current_user_id

    from flightforms.api.app import create_app

    monkeypatch.setattr(rate_limit, "is_dev_mode", lambda: False)
    monkeypatch.setattr(rate_limit, "lookup_limiter", rate_limit.LookupRateLimiter(limit=2))
    app = create_app()
    app.dependency_overrides[current_user_id] = lambda: "test-user-limit"
    client = TestClient(app)

    calls = [
        lambda: client.get("/airports"),
        lambda: client.get("/airports/LSGS"),
        lambda: client.post("/validate", json={}),
        lambda: client.post("/email-text", json={}),
    ]
    assert client.get("/airports").status_code == 200
    assert client.get("/airports/LSGS").status_code == 200
    for call in calls:
        resp = call()
        assert resp.status_code == 429
        assert int(resp.headers["retry-after"]) >= 1
