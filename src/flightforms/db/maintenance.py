"""Startup housekeeping on the app's own tables."""

from __future__ import annotations

import logging

from flyfun_common.db.models import UserRow
from sqlalchemy import delete, exists, select
from sqlalchemy.orm import Session

from .models import Usage

logger = logging.getLogger(__name__)


def purge_orphaned_usage(db: Session) -> int:
    """Delete ``usage`` rows whose user no longer exists; return how many.

    The account database is shared by the FlyFun apps, and deleting the account
    from another app runs only that app's cleanup: forms' ``usage`` rows for it
    stay behind. One ``DELETE … WHERE NOT EXISTS`` catches up at startup.

    Refuses (returns 0) when ``users`` is empty: pointed at a fresh or wrong
    database, every row would look orphaned. The caller commits.

    TODO: flyfun-common's ``purge_orphans`` does this generically; switch when
    forms requires the release that ships it.
    """
    if db.execute(select(UserRow.id).limit(1)).first() is None:
        logger.warning("usage purge skipped: users table is empty")
        return 0
    result = db.execute(
        delete(Usage)
        .where(~exists().where(UserRow.id == Usage.user_id))
        .execution_options(synchronize_session=False)
    )
    return result.rowcount or 0
