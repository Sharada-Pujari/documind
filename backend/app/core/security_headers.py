"""Security headers for every response, as a pure ASGI middleware.

It is written against the raw ASGI interface (not ``BaseHTTPMiddleware``) on purpose: the chat endpoint streams
server-sent events, and wrapping a streaming response in ``BaseHTTPMiddleware`` can interfere with streaming and
cancellation. This version only edits the response headers and passes every body chunk straight through.

What each header does:
* ``X-Content-Type-Options: nosniff``: the browser must trust our Content-Type (no guessing HTML out of JSON).
* ``X-Frame-Options: DENY`` and ``frame-ancestors 'none'``: nobody can embed the app in a frame (clickjacking).
* ``Referrer-Policy: no-referrer``: URLs (which can contain ids) are not leaked to other sites.
* ``Permissions-Policy``: camera, microphone and geolocation are off.
* ``Cross-Origin-Resource-Policy: same-origin``: other sites cannot load our responses as sub-resources.
* On ``/api``: ``Cache-Control: no-store`` (answers and document excerpts must not sit in shared or browser caches)
  and a CSP of ``default-src 'none'`` (an API response is data, so if one is ever rendered it may load nothing).
* ``Strict-Transport-Security`` only in production and only when the request arrived over HTTPS (sending it over
  plain HTTP is meaningless and, once cached, harmful for local development).

Existing headers are never overwritten, so a route can opt out.
"""

from __future__ import annotations

from starlette.types import ASGIApp, Message, Receive, Scope, Send

BASE_HEADERS: dict[bytes, bytes] = {
    b"x-content-type-options": b"nosniff",
    b"x-frame-options": b"DENY",
    b"referrer-policy": b"no-referrer",
    b"permissions-policy": b"camera=(), microphone=(), geolocation=()",
    b"cross-origin-resource-policy": b"same-origin",
}
API_HEADERS: dict[bytes, bytes] = {
    b"cache-control": b"no-store",
    b"content-security-policy": b"default-src 'none'; frame-ancestors 'none'",
}
HSTS = b"max-age=31536000; includeSubDomains"


class SecurityHeadersMiddleware:
    def __init__(self, app: ASGIApp, *, production: bool = False, trust_proxy_headers: bool = False) -> None:
        self.app = app
        self.production = production
        self.trust_proxy_headers = trust_proxy_headers

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path: str = scope.get("path", "")
        https = scope.get("scheme") == "https"
        if self.trust_proxy_headers:
            forwarded = dict(scope.get("headers", [])).get(b"x-forwarded-proto", b"")
            https = https or forwarded.split(b",")[0].strip() == b"https"

        extra = dict(BASE_HEADERS)
        if path == "/api" or path.startswith("/api/"):
            extra.update(API_HEADERS)
        if self.production and https:
            extra[b"strict-transport-security"] = HSTS

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                present = {name.lower() for name, _ in headers}
                headers.extend((k, v) for k, v in extra.items() if k not in present)
                message["headers"] = headers
            await send(message)

        await self.app(scope, receive, send_with_headers)
