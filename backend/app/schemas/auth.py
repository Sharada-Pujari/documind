from __future__ import annotations

import re
import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

_DEPARTMENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 &/_\-]{0,59}$")


def clean_department(value: str | None) -> str | None:
    """Trim and validate a department label. Empty means "no department"."""
    if value is None:
        return None
    value = re.sub(r"\s+", " ", value).strip()
    if not value:
        return None
    if not _DEPARTMENT_RE.match(value):
        raise ValueError("Department may contain letters, numbers, spaces and & / _ - (max 60 characters).")
    return value


def _clean_name(value: str) -> str:
    value = re.sub(r"\s+", " ", value).strip()
    if not value:
        raise ValueError("Name is required.")
    if any(ord(ch) < 32 for ch in value):
        raise ValueError("Name contains invalid characters.")
    return value


class RegisterRequest(BaseModel):
    """Public sign-up. It can only ever create an *employee*: there is no role field, and unknown fields are
    rejected, so a request that tries to send one fails instead of being silently ignored."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    email: EmailStr
    # Length limits: >=8 for basic strength, <=128 to bound hashing cost (DoS guard).
    password: str = Field(min_length=8, max_length=128)

    _name = field_validator("name")(_clean_name)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    email: EmailStr
    role: str
    department: str | None
    is_active: bool
    created_at: datetime


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    role: str  # convenience for the client's redirect; every request re-checks the role on the server


class AuthConfig(BaseModel):
    registration_enabled: bool


class ChangePasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)
