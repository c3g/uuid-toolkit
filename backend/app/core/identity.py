"""
Who is making this request, as told by oauth2-proxy.

The app does no login of its own. oauth2-proxy sits in front of it, in the
same podman pod, logs people in against COmanage, and forwards every request
it lets through with these headers (``OAUTH2_PROXY_PASS_USER_HEADERS=true``):

- ``X-Forwarded-Email``
- ``X-Forwarded-User`` (the COmanage ``sub``)
- ``X-Forwarded-Preferred-Username``
- ``X-Forwarded-Groups`` (comma separated)
- ``Authorization: Bearer <ID token>`` (``OAUTH2_PROXY_PASS_AUTHORIZATION_HEADER=true``),
  read only for the display ``name`` claim, which oauth2-proxy has no header
  for. oauth2-proxy has already verified the token; the app decodes it
  without checking the signature, the same trust it gives the headers above.
  **Nothing about access may ever be read from the token**: groups come from
  ``X-Forwarded-Groups`` and OPA decides.

These headers are trusted only because nothing can reach the app except
through oauth2-proxy: the pod publishes oauth2-proxy's port and nothing
else, and the app listens on ``127.0.0.1`` inside the pod. If the app's own
port is ever published, anyone can forge them. See "Deployment requirements"
in ``README.md``.

How this file connects to the project
--------------------------------------
- ``core/authorization.py`` reads the identity on every request and sends
  the groups to OPA.
- ``app/api/auth.py`` returns it from ``GET /api/auth/me``.
- ``frontend-vite/vite.config.js`` injects the same headers in local
  development, standing in for oauth2-proxy.
"""

import base64
import binascii
import json
from dataclasses import dataclass

from fastapi import Request


@dataclass(frozen=True)
class Identity:
    email: str
    sub: str | None
    name: str | None
    groups_header: str


def identity_from_headers(
    request: Request,
) -> Identity | None:
    """
    Return the identity oauth2-proxy forwarded, or ``None`` when the request
    carries no email header (it did not come through oauth2-proxy).
    """
    email = request.headers.get("X-Forwarded-Email", "").strip().lower()

    if not email:
        return None

    return Identity(
        email=email,
        sub=request.headers.get("X-Forwarded-User") or None,
        name=(
            _name_from_id_token(request.headers.get("Authorization", ""))
            or request.headers.get("X-Forwarded-Preferred-Username")
            or None
        ),
        groups_header=request.headers.get("X-Forwarded-Groups", ""),
    )


def _name_from_id_token(
    authorization: str,
) -> str | None:
    """
    Return the ``name`` claim of the ID token oauth2-proxy forwards, or
    ``None`` when there is no token or it can't be read. Display only.
    """
    scheme, _, token = authorization.partition(" ")

    if scheme.lower() != "bearer" or token.count(".") != 2:
        return None

    payload = token.split(".")[1]

    try:
        claims = json.loads(
            base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))
        )
    except (binascii.Error, ValueError):
        return None

    name = claims.get("name") if isinstance(claims, dict) else None

    if not isinstance(name, str) or not name.strip():
        return None

    return name.strip()[:200]
