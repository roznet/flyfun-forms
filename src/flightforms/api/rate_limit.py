"""Per-user sliding-window rate limits (SECURITY_AUDIT.md §17).

Two kinds:

* **Form fills** (below): counted over the ``usage`` table.
* **Lookups** (``/validate``, ``/email-text``, ``/airports*``): cheap, never
  logged, so counted in memory (``LookupRateLimiter``).

Form fills:

Caps how much a stolen token or a runaway client can do: ``/generate`` and
``/prefill`` together allow ``FILL_LIMIT`` requests per user per rolling
``FILL_WINDOW``. A multi-leg trip from the CLI is a few dozen requests, so the
limit only bites on abuse.

Same strategy as ``flyfun_common.auth.rate_limit``: the ``usage`` table is
already a log of every fill, so the count runs over it — no counter rows.
Skipped in dev mode, like the shared limits.
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone

from fastapi import Depends, HTTPException
from flyfun_common.auth import is_dev_mode
from flyfun_common.db import current_user_id
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..db.models import Usage

FILL_LIMIT = 100
FILL_WINDOW = timedelta(hours=1)
FILL_ENDPOINTS = ("generate", "prefill")


def check_fill_rate(
    db: Session,
    user_id: str,
    *,
    limit: int = FILL_LIMIT,
    window: timedelta = FILL_WINDOW,
) -> bool:
    """Return True if another form fill is allowed for this user."""
    if is_dev_mode():
        return True
    since = datetime.now(timezone.utc) - window
    count = (
        db.query(func.count(Usage.id))
        .filter(
            Usage.user_id == user_id,
            Usage.endpoint.in_(FILL_ENDPOINTS),
            Usage.timestamp >= since,
        )
        .scalar()
        or 0
    )
    return count < limit


def enforce_fill_rate(db: Session, user_id: str) -> None:
    """Raise 429 when the user is over the fill limit."""
    if not check_fill_rate(db, user_id):
        raise HTTPException(
            status_code=429,
            detail="Too many forms generated in the last hour; try again later",
            headers={"Retry-After": str(int(FILL_WINDOW.total_seconds()))},
        )


# ── Lookups ──────────────────────────────────────────────────────────────────
# Generous: the app calls these while a pilot edits a flight (validation,
# airport details, email text), a few per screen. The limit is there for a
# stolen token or a client stuck in a loop, not for normal use.
LOOKUP_LIMIT = 600
LOOKUP_WINDOW = timedelta(minutes=10)


class LookupRateLimiter:
    """In-memory sliding window per user.

    Per process: the server runs a single uvicorn worker, and the endpoints it
    guards write nothing to the database, so there is no log to count over.
    A restart resets the windows, which is acceptable for a limit this loose.
    """

    def __init__(self, limit: int = LOOKUP_LIMIT, window: timedelta = LOOKUP_WINDOW):
        self.limit = limit
        self.window = window.total_seconds()
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def hit(self, user_id: str, now: float | None = None) -> float | None:
        """Record a request. None if allowed, else seconds until one is."""
        now = time.monotonic() if now is None else now
        cutoff = now - self.window
        with self._lock:
            hits = self._hits.setdefault(user_id, deque())
            while hits and hits[0] <= cutoff:
                hits.popleft()
            if len(hits) >= self.limit:
                return hits[0] - cutoff
            hits.append(now)
            # Keep the dict from growing with every user ever seen.
            if len(self._hits) > 10_000:
                for uid in [u for u, h in self._hits.items() if not h or h[-1] <= cutoff]:
                    del self._hits[uid]
            return None

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


lookup_limiter = LookupRateLimiter()


def enforce_lookup_rate(user_id: str = Depends(current_user_id)) -> None:
    """Route dependency: 429 when the user is over the lookup limit."""
    if is_dev_mode():
        return
    retry = lookup_limiter.hit(user_id)
    if retry is not None:
        raise HTTPException(
            status_code=429,
            detail="Too many requests; try again shortly",
            headers={"Retry-After": str(max(1, math.ceil(retry)))},
        )
