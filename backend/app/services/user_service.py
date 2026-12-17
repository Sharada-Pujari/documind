from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.security import burn_password_check, hash_password, verify_password
from app.models.user import Role, User
from app.utils.time import utcnow


class EmailAlreadyRegistered(Exception):
    pass


def normalise_email(email: str) -> str:
    return email.strip().lower()


def create_user(
    db: Session,
    email: str,
    password: str,
    *,
    name: str = "",
    role: Role = Role.EMPLOYEE,
    department: str | None = None,
) -> User:
    """Create an account. ``role`` is a server-side argument only: public registration never passes it."""
    user = User(
        name=name.strip() or normalise_email(email).split("@")[0],
        email=normalise_email(email),
        password_hash=hash_password(password),
        role=role.value,
        department=department,
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError as exc:  # unique index on email also covers concurrent registrations
        db.rollback()
        raise EmailAlreadyRegistered from exc
    db.refresh(user)
    return user


def authenticate(db: Session, email: str, password: str) -> User | None:
    user = db.scalar(select(User).where(User.email == normalise_email(email)))
    if user is None:
        burn_password_check(password)  # keep response time independent of whether the e-mail exists
        return None
    if not verify_password(password, user.password_hash) or not user.is_active:
        return None
    return user


def record_login(db: Session, user: User) -> None:
    user.last_login_at = utcnow()
    db.commit()


def get_user(db: Session, user_id: uuid.UUID) -> User | None:
    return db.get(User, user_id)


def revoke_sessions(db: Session, user: User) -> None:
    """Invalidate every access token issued so far for this account (logout, password change, deactivation)."""
    user.token_version = (user.token_version or 0) + 1
    db.commit()


def change_password(db: Session, user: User, current: str, new: str) -> bool:
    if not verify_password(current, user.password_hash):
        return False
    set_password(db, user, new)
    return True


def set_password(db: Session, user: User, new: str) -> None:
    user.password_hash = hash_password(new)
    user.token_version = (user.token_version or 0) + 1
    db.commit()


def count_admins(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(User).where(User.role == Role.ADMIN.value)) or 0
