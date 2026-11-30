"""
Admin-only API route listing who has signed in to the application.

This is a record, not user management: access comes only from COmanage
groups, checked by OPA on every request. Rows are written by
``GET /api/auth/me`` (``api/auth.py``) on each sign-in, and ``role`` is the
role OPA gave that person at their last sign-in.

How this file connects to the project
--------------------------------------
- ``db/user_repository.py`` supplies ``list_users()``.
- Access is decided by OPA (``core/authorization.py``); the policy allows
  this route to admins only.
- ``frontend-vite/src/pages/UsersPage.jsx`` displays the list.
"""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from db.database import get_db_session
from db.models import User
from db.user_repository import list_users


router = APIRouter(
    prefix="/users",
    tags=["users"],
)


def _serialize_user(user: User) -> dict:
    return {
        "id": user.id,
        "email": user.email,
        "name": user.name,
        "role": user.role,
        "created_at": user.created_at,
        "last_login_at": user.last_login_at,
    }


@router.get("")
def get_users(
    session: Session = Depends(get_db_session),
) -> list[dict]:
    """
    List everyone who has signed in.

    ``cilogon_sub`` is intentionally left out of the response since it is an
    internal identity token, not something the admin UI needs to display.
    """
    return [
        _serialize_user(user)
        for user in list_users(session)
    ]
