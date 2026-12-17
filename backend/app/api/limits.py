"""Rate-limit dependencies. A limit of 0 in the settings disables the check."""

from __future__ import annotations

from fastapi import Depends, HTTPException, Request, status

from app.api.deps import get_current_user, provide_rate_limits
from app.core.config import Settings, get_settings
from app.core.ratelimit import RateLimits, retry_after_header
from app.models.user import User


def client_address(request: Request, settings: Settings) -> str:
    """The caller's address. ``X-Forwarded-For`` is honoured only when ``TRUST_PROXY_HEADERS`` is on, because
    otherwise any client could choose its own address and walk around the limit."""
    if settings.trust_proxy_headers:
        forwarded = request.headers.get("x-forwarded-for", "")
        first = forwarded.split(",")[0].strip()
        if first:
            return first
    return request.client.host if request.client else "unknown"


def enforce(limits: RateLimits, name: str, key: str, limit: int) -> None:
    retry = limits.check(name, key, limit)
    if retry is not None:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Too many requests. Please wait a moment and try again.",
            headers={"Retry-After": retry_after_header(retry)},
        )


def limit_login(
    request: Request, settings: Settings = Depends(get_settings), limits: RateLimits = Depends(provide_rate_limits)
) -> None:
    enforce(limits, "login", client_address(request, settings), settings.rate_limit_login_per_minute)


def limit_register(
    request: Request, settings: Settings = Depends(get_settings), limits: RateLimits = Depends(provide_rate_limits)
) -> None:
    enforce(limits, "register", client_address(request, settings), settings.rate_limit_register_per_minute)


def limit_llm(
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
    limits: RateLimits = Depends(provide_rate_limits),
) -> None:
    """For endpoints that can spend model calls: one budget per user, shared across those endpoints."""
    enforce(limits, "llm", str(user.id), settings.rate_limit_llm_per_minute)
