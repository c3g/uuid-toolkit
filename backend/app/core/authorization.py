"""
The one authorization check, run before every route.

``authorize()`` is installed as an app-wide dependency in ``app/main.py``
(``FastAPI(dependencies=[Depends(authorize)])``), so every route registered
on the app or any included router goes through it, including routes added
later. Nothing is reachable unless OPA says so: deny by default.

For each request it sends OPA::

    {
        "method": "POST",
        "path": "/api/validate",
        "endpoint": "validate_identifiers",
        "groups_header": "group-a,group-b",
    }

``endpoint`` is the FastAPI route name (the endpoint function's name), and
the policy in ``c3g-opa-policies/uuid_toolkit/authz.rego`` keys its rules on
it, never on the path. ``app/main.py`` refuses to start if two routes share a
name, so a name always identifies exactly one route.

Only ``PUBLIC_ENDPOINTS`` skip OPA: the health and readiness checks, which
the container healthcheck calls from inside the pod and which must keep
working when OPA is down.

Responses: no identity headers -> 401; OPA denies or cannot be reached ->
403.
"""

import logging

from fastapi import Depends, HTTPException, Request

from core.identity import Identity, identity_from_headers
from core.opa import OPAClient, get_opa_client


logger = logging.getLogger(__name__)

PUBLIC_ENDPOINTS = frozenset(
    {
        "health_check",
        "readiness_check",
    }
)


def authorize(
    request: Request,
    opa: OPAClient = Depends(get_opa_client),
) -> None:
    """
    Allow the request, or raise 401/403.
    """
    route = request.scope.get("route")
    endpoint = getattr(route, "name", None)

    if endpoint in PUBLIC_ENDPOINTS:
        return

    identity = identity_from_headers(request)

    if identity is None:
        raise HTTPException(
            status_code=401,
            detail="Authentication required.",
        )

    allowed = opa.allow(
        {
            "method": request.method,
            "path": request.url.path,
            "endpoint": endpoint,
            "groups_header": identity.groups_header,
        }
    )

    if not allowed:
        logger.info(
            "Denied %s %s (endpoint %s) for %s.",
            request.method,
            request.url.path,
            endpoint,
            identity.email,
        )

        raise HTTPException(
            status_code=403,
            detail="You do not have access to this resource.",
        )

    request.state.identity = identity


def require_identity(
    request: Request,
) -> Identity:
    """
    Return the identity ``authorize()`` already checked for this request.
    """
    identity = getattr(request.state, "identity", None)

    if identity is None:
        raise HTTPException(
            status_code=401,
            detail="Authentication required.",
        )

    return identity
