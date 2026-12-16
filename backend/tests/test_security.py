from __future__ import annotations

from datetime import timedelta

import jwt

from app.core.config import Settings
from app.core.security import (
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)


def test_password_hash_round_trip_and_uniqueness():
    first = hash_password("s3cret-passphrase")
    second = hash_password("s3cret-passphrase")
    assert first != second  # random salt per hash
    assert first.startswith("$argon2id$")
    assert verify_password("s3cret-passphrase", first)
    assert not verify_password("wrong", first)


def test_verify_password_handles_garbage_hash():
    assert verify_password("anything", "not-a-hash") is False


def test_token_round_trip(settings):
    token = create_access_token("user-123", settings)
    assert decode_access_token(token, settings) == "user-123"


def test_expired_token_is_rejected(settings):
    token = create_access_token("user-123", settings, expires_delta=timedelta(seconds=-5))
    assert decode_access_token(token, settings) is None


def test_tampered_token_is_rejected(settings):
    token = create_access_token("user-123", settings)
    header, payload, signature = token.split(".")
    forged = ".".join([header, payload[:-2] + ("AA" if not payload.endswith("AA") else "BB"), signature])
    assert decode_access_token(forged, settings) is None


def test_token_signed_with_another_secret_is_rejected(settings):
    other = Settings(_env_file=None, app_env="test", app_secret_key="a-completely-different-secret-key-0123456789")
    assert decode_access_token(create_access_token("user-123", other), settings) is None


def test_unsigned_alg_none_token_is_rejected(settings):
    forged = jwt.encode({"sub": "user-123", "exp": 9999999999}, key="", algorithm="none")
    assert decode_access_token(forged, settings) is None


def test_token_without_expiry_is_rejected(settings):
    token = jwt.encode({"sub": "user-123"}, settings.app_secret_key.get_secret_value(), algorithm="HS256")
    assert decode_access_token(token, settings) is None
