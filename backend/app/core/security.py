"""Password hashing and JWT access tokens."""

from __future__ import annotations

from datetime import timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from app.core.config import Settings
from app.utils.time import utcnow

# Argon2id with library defaults (the current OWASP-recommended password hash).
_hasher = PasswordHasher()
# Verified against when the e-mail is unknown so login takes the same time either way,
# which stops attackers from discovering which e-mails are registered via timing.
_DUMMY_HASH = _hasher.hash("timing-equalisation-placeholder")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def burn_password_check(password: str) -> None:
    verify_password(password, _DUMMY_HASH)


def create_access_token(
    subject: str, settings: Settings, expires_delta: timedelta | None = None, token_version: int = 0
) -> str:
    """Sign a short-lived access token. It carries only the user id and the account's token version: the
    role is deliberately NOT in the token, it is read from the database on every request, so a demotion or a
    deactivation takes effect immediately and a forged or stale claim can never grant privileges."""
    now = utcnow()
    expires = now + (expires_delta or timedelta(minutes=settings.access_token_expire_minutes))
    payload = {"sub": subject, "iat": now, "exp": expires, "tv": token_version}
    return jwt.encode(payload, settings.app_secret_key.get_secret_value(), algorithm=settings.jwt_algorithm)


def decode_claims(token: str, settings: Settings) -> tuple[str, int] | None:
    """Return ``(subject, token_version)``, or ``None`` for any invalid/expired/tampered token."""
    try:
        payload = jwt.decode(
            token,
            settings.app_secret_key.get_secret_value(),
            algorithms=[settings.jwt_algorithm],  # pinned: prevents the "alg: none" downgrade attack
            options={"require": ["exp", "sub"]},
        )
    except jwt.PyJWTError:
        return None
    subject = payload.get("sub")
    version = payload.get("tv", 0)
    if not isinstance(subject, str) or not isinstance(version, int) or isinstance(version, bool):
        return None
    return subject, version


def decode_access_token(token: str, settings: Settings) -> str | None:
    """Return the token subject, or ``None`` for any invalid/expired/tampered token."""
    claims = decode_claims(token, settings)
    return claims[0] if claims else None