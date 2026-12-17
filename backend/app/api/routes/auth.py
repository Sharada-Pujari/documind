from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, provide_rate_limits
from app.api.limits import enforce, limit_login, limit_register
from app.core.ratelimit import RateLimits
from app.core.config import Settings, get_settings
from app.core.security import create_access_token
from app.database.postgres import get_db
from app.models.user import User
from app.schemas.auth import RegisterRequest, TokenResponse, UserOut
from app.services import user_service

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/register", response_model=UserOut, status_code=status.HTTP_201_CREATED, dependencies=[Depends(limit_register)])
def register(
    body: RegisterRequest,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> User:
    if not settings.allow_registration:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Registration is disabled.")
    try:
        return user_service.create_user(db, body.email, body.password)
    except user_service.EmailAlreadyRegistered:
        raise HTTPException(status.HTTP_409_CONFLICT, "An account with this e-mail already exists.") from None


@router.post("/login", response_model=TokenResponse, dependencies=[Depends(limit_login)])
def login(
    form: OAuth2PasswordRequestForm = Depends(),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    limits: RateLimits = Depends(provide_rate_limits),
) -> TokenResponse:
    """OAuth2 password flow (form fields ``username`` = e-mail, ``password``)."""
    # Per client address (the dependency above) AND per e-mail: guessing one account's password from many
    # addresses is still capped. The cost: someone can make a victim wait up to a minute before logging in.
    enforce(limits, "login-email", form.username.strip().lower(), settings.rate_limit_login_per_minute)
    user = user_service.authenticate(db, form.username, form.password)
    if user is None:
        # One message for "unknown e-mail" and "wrong password": no account enumeration.
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Incorrect e-mail or password.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return TokenResponse(access_token=create_access_token(str(user.id), settings))


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)) -> User:
    return user
