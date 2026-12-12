"""Per-purpose keys derived from ``JWT_SECRET`` (HKDF-SHA256, RFC 5869).

``JWT_SECRET`` signs the session JWTs shared by every FlyFun app. Starlette's
``SessionMiddleware`` (OAuth state during sign-in) gets its own key derived
from it, so a cookie signed for one purpose can't be presented as the other.

TODO: replace with flyfun-common's ``flyfun_common.auth.session_middleware_secret``
(``derive_secret``) once forms requires the release that ships it. The
derivation here is the same (salt, info, length), so switching produces the
same key and doesn't invalidate sessions a second time.
"""

from __future__ import annotations

import hashlib
import hmac

from flyfun_common.auth import get_jwt_secret

_HKDF_SALT = b"flyfun-common/derive_secret/v1"
STARLETTE_SESSION_PURPOSE = "starlette-session"


def _hkdf_sha256(ikm: bytes, *, salt: bytes, info: bytes, length: int = 32) -> bytes:
    prk = hmac.new(salt, ikm, hashlib.sha256).digest()
    okm, block, counter = b"", b"", 1
    while len(okm) < length:
        block = hmac.new(prk, block + info + bytes([counter]), hashlib.sha256).digest()
        okm += block
        counter += 1
    return okm[:length]


def derive_secret(purpose: str) -> str:
    """A hex key for ``purpose``, derived from ``JWT_SECRET``."""
    if not purpose.strip():
        raise ValueError("derive_secret needs a non-empty purpose")
    return _hkdf_sha256(
        get_jwt_secret().encode("utf-8"), salt=_HKDF_SALT, info=purpose.encode("utf-8")
    ).hex()


def session_middleware_secret() -> str:
    """``secret_key`` for Starlette's ``SessionMiddleware``."""
    return derive_secret(STARLETTE_SESSION_PURPOSE)
