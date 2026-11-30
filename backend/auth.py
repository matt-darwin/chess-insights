"""Request authentication.

AUTH_MODE=none (default, local Docker Compose): no sign-in; admin actions may optionally
require ADMIN_TOKEN (X-Admin-Token header).

AUTH_MODE=iap (Cloud Run behind Identity-Aware Proxy): IAP signs every request it lets
through with an ES256 JWT in X-Goog-IAP-JWT-Assertion. We verify that signature, issuer
and audience on every request (so a request that bypassed IAP is rejected) and take the
user's email from it. Admin actions require the email to be in ADMIN_EMAILS.
"""

from __future__ import annotations

import json
import os
import threading
import time
import urllib.request
from typing import Optional

AUTH_MODE = os.getenv("AUTH_MODE", "none").strip().lower() or "none"
IAP_AUDIENCE = os.getenv("IAP_AUDIENCE", "").strip()
ADMIN_EMAILS = {e.strip().lower() for e in os.getenv("ADMIN_EMAILS", "").split(",") if e.strip()}

IAP_ISSUER = "https://cloud.google.com/iap"
IAP_CERTS_URL = "https://www.gstatic.com/iap/verify/public_key"
IAP_JWT_HEADER = "x-goog-iap-jwt-assertion"

# Reachable without IAP identity: Cloud Run's startup probe calls this directly.
PUBLIC_PATHS = frozenset({"/api/health"})

_CERTS_TTL_SECONDS = 3600
_certs: dict[str, str] = {}
_certs_fetched_at = 0.0
_certs_lock = threading.Lock()


class AuthError(Exception):
    pass


def iap_enabled() -> bool:
    return AUTH_MODE == "iap"


def _iap_certs(force: bool = False) -> dict[str, str]:
    """IAP's public keys ({kid: PEM}), cached for an hour."""
    global _certs, _certs_fetched_at
    with _certs_lock:
        if force or not _certs or time.monotonic() - _certs_fetched_at > _CERTS_TTL_SECONDS:
            with urllib.request.urlopen(IAP_CERTS_URL, timeout=10) as resp:
                _certs = json.load(resp)
            _certs_fetched_at = time.monotonic()
        return _certs


def verify_iap_jwt(token: Optional[str]) -> str:
    """Verify an IAP JWT and return the signed-in user's email (lowercased)."""
    if not token:
        raise AuthError("Missing IAP assertion")
    if not IAP_AUDIENCE:
        raise AuthError("Server misconfigured: IAP_AUDIENCE is not set")

    from google.auth import jwt  # google-auth; ES256 needs `cryptography`

    try:
        kid = jwt.decode_header(token).get("kid")
    except Exception as exc:
        raise AuthError(f"Malformed IAP assertion: {exc}") from exc
    certs = _iap_certs()
    if kid not in certs:
        certs = _iap_certs(force=True)  # key rotation
    try:
        claims = jwt.decode(token, certs=certs, audience=IAP_AUDIENCE)
    except Exception as exc:
        raise AuthError(f"Invalid IAP assertion: {exc}") from exc
    if claims.get("iss") != IAP_ISSUER:
        raise AuthError("Invalid IAP assertion issuer")
    email = (claims.get("email") or "").strip().lower()
    if not email:
        raise AuthError("IAP assertion has no email")
    return email


def is_admin(email: Optional[str]) -> bool:
    return bool(email) and email.lower() in ADMIN_EMAILS
