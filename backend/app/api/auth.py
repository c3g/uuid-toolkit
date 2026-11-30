"""
API route telling the frontend who is signed in.

Login and logout belong to oauth2-proxy, in front of the app
(``/oauth2/start``, ``/oauth2/sign_out``); the app has no login routes of
its own. ``GET /auth/me`` returns the identity oauth2-proxy forwarded and the
role OPA gives it, and keeps the local ``users`` mirror in sync.

The ``users`` table is a mirror, not a gate: what it holds never decides
access (OPA does, on every request). It is matched by email only. The
``cilogon_sub`` column is left as the old CILogon login wrote it, so rolling
back to that login still finds every row.

How this file connects to the project
--------------------------------------
- ``core/authorization.py`` has already authorized the request (the policy
  allows ``get_current_user`` to members and admins) and supplies
  ``require_identity``.
- ``core/opa.py`` answers the ``role`` query.
- ``db/user_repository.py`` supplies the mirror reads/writes.
- ``frontend-vite/src/context/AuthContext.jsx`` calls ``GET /auth/me`` on
  load.
"""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from core.authorization import require_identity
from core.identity import Identity
from core.opa import OPAClient, get_opa_client
from db.database import get_db_session
from db.models import User
from db.user_repository import (
    create_user,
    get_user_by_email,
    sync_role_from_comanage,
    touch_last_login,
)


router = APIRouter(
    prefix="/auth",
    tags=["auth"],
)


def _sync_user_mirror(
    session: Session,
    identity: Identity,
    role: str,
) -> User:
    """
    Create or update the mirror row for this email.
    """
    user = get_user_by_email(
        session,
        email=identity.email,
    )

    if user is None:
        user = create_user(
            session,
            email=identity.email,
            role=role,
            name=identity.name,
        )

    else:
        user = sync_role_from_comanage(
            session,
            user_id=user.id,
            role=role,
        )

    touch_last_login(
        session,
        user_id=user.id,
        name=identity.name,
    )

    return user


@router.get("/me")
def get_current_user(
    identity: Identity = Depends(require_identity),
    opa: OPAClient = Depends(get_opa_client),
    session: Session = Depends(get_db_session),
) -> dict:
    """
    Return the signed-in user's identity and role.

    The role only drives what the frontend shows; every request is still
    decided by OPA's ``allow`` rule.
    """
    role = opa.role(
        {
            "groups_header": identity.groups_header,
        }
    )

    if role is None:
        raise HTTPException(
            status_code=403,
            detail="You do not have access to this application.",
        )

    user = _sync_user_mirror(session, identity, role)

    return {
        "id": user.id,
        "email": user.email,
        "name": user.name,
        "role": role,
    }
