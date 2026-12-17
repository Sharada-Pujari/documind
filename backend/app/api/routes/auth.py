from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, provide_rate_limits
from app.api.limits import enforce, limit_login, limit_register
from app.core.config import Settings, get_settings
from app.core.ratelimit import RateLimits
from app.core.security import create_access_token
from app.database.postgres import get_db
from app.models.user import Role, User
from app.schemas.auth import AuthConfig, ChangePasswordRequest, RegisterRequest, TokenResponse, UserOut
from app.services import audit_service, user_service

router = APIRouter(prefix="/auth", tags=["auth"])


@router.get("/config", response_model=AuthConfig)
def auth_config(settings: Settings = Depends(get_settings)) -> AuthConfig:
    """Lets the sign-in page know whether to offer "Create account"."""
    return AuthConfig(registration_enabled=settings.allow_registration)


@router.post("/register", response_model=UserOut, status_code=status.HTTP_201_CREATED, dependencies=[Depends(limit_register)])
def register(
    body: RegisterRequest,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> User:
    """Public sign-up. Always creates an **employee** with no department: there is no way to ask for another role
    here (the body has no role field and unknown fields are rejected). Administrators are created only by the
    ``create_admin`` command or by another administrator."""
    if not settings.allow_registration:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Registration is disabled. Ask an administrator for an account.")
    try:
        user = user_service.create_user(db, body.email, body.password, name=body.name, role=Role.EMPLOYEE)
    except user_service.EmailAlreadyRegistered:
        raise HTTPException(status.HTTP_409_CONFLICT, "An account with this e-mail already exists.") from None
    audit_service.record(db, audit_service.REGISTER, user, target_type="user", target_id=user.id, target_label=user.email)
    return user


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
        # One message for "unknown e-mail", "wrong password" and "deactivated": no account enumeration.
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Incorrect e-mail or password.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    user_service.record_login(db, user)
    audit_service.record(db, audit_service.LOGIN, user)
    token = create_access_token(str(user.id), settings, token_version=user.token_version or 0)
    return TokenResponse(access_token=token, role=user.role)


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)) -> User:
    return user


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> Response:
    """Sign out for real: every token issued so far for this account stops working (not just in this browser)."""
    user_service.revoke_sessions(db, user)
    audit_service.record(db, audit_service.LOGOUT, user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/change-password", response_model=TokenResponse)
def change_password(
    body: ChangePasswordRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    limits: RateLimits = Depends(provide_rate_limits),
) -> TokenResponse:
    """Change your own password. Other sessions are signed out; the response carries a fresh token for this one."""
    enforce(limits, "change-password", str(user.id), settings.rate_limit_login_per_minute)
    if body.new_password == body.current_password:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Choose a password different from the current one.")
    if not user_service.change_password(db, user, body.current_password, body.new_password):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "The current password is incorrect.")
    audit_service.record(db, audit_service.PASSWORD_CHANGED, user)
    return TokenResponse(
        access_token=create_access_token(str(user.id), settings, token_version=user.token_version or 0), role=user.role
    )
