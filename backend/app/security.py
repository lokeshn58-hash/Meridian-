"""Access control for network-exposed deployments.

The app is a single-operator tool with no user accounts, which is fine while it
listens on localhost. The moment it is bound to 0.0.0.0 — a VPS, a LAN, a
container with a published port — anyone who finds it can start runs against
the operator's billable Google API key and read every audit.

So: set PROPERTYAUDIT_ACCESS_TOKEN and every request needs it. The browser
handles this natively via HTTP Basic (any username, the token as the password),
so the SPA needs no login screen and `curl -u :token` works for the API.

With no token set, the app refuses to start unless it can see it is bound to
loopback (see `assert_safe_binding`).
"""

from __future__ import annotations

import base64
import binascii
import logging
import secrets

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

log = logging.getLogger(__name__)

#: Unauthenticated so container/load-balancer health probes work without creds.
#: It reveals nothing beyond liveness.
EXEMPT_PATHS = {"/healthz"}

LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1", "127.0.0.0/8"}


class AccessTokenMiddleware(BaseHTTPMiddleware):
    """HTTP Basic gate. Username is ignored; the password is the access token."""

    def __init__(self, app, token: str) -> None:
        super().__init__(app)
        self.token = token

    def _authorized(self, header: str | None) -> bool:
        if not header:
            return False
        scheme, _, credentials = header.partition(" ")
        scheme = scheme.lower()
        if scheme == "bearer":
            return secrets.compare_digest(credentials.strip(), self.token)
        if scheme == "basic":
            try:
                decoded = base64.b64decode(credentials.strip(), validate=True).decode("utf-8")
            except (binascii.Error, UnicodeDecodeError, ValueError):
                return False
            _, _, password = decoded.partition(":")
            return secrets.compare_digest(password, self.token)
        return False

    async def dispatch(self, request: Request, call_next) -> Response:
        if request.url.path in EXEMPT_PATHS:
            return await call_next(request)
        supplied = request.headers.get("authorization") or (
            f"Bearer {request.headers['x-propertyaudit-token']}"
            if "x-propertyaudit-token" in request.headers
            else None
        )
        if not self._authorized(supplied):
            return JSONResponse(
                {"detail": "PropertyAudit access token required."},
                status_code=401,
                headers={"WWW-Authenticate": 'Basic realm="PropertyAudit", charset="UTF-8"'},
            )
        return await call_next(request)


def assert_safe_binding(host: str, token: str) -> None:
    """Refuse to serve an unauthenticated app on a non-loopback interface.

    Raising here is deliberate: silently exposing an app that can spend the
    operator's API budget is worse than failing to boot with an explanation.
    """
    if token:
        return
    if host in LOOPBACK_HOSTS:
        log.info("No access token set — serving on %s (loopback only).", host)
        return
    raise RuntimeError(
        f"Refusing to start: bound to {host} with no PROPERTYAUDIT_ACCESS_TOKEN.\n"
        "This app has no user accounts, and anyone who reached it could run audits "
        "against your billable Google API key and read every report.\n"
        "Either bind to 127.0.0.1 for local-only use, or set an access token:\n"
        "    PROPERTYAUDIT_ACCESS_TOKEN=$(python -c \"import secrets;print(secrets.token_urlsafe(32))\")\n"
        "Then sign in with any username and that token as the password."
    )
