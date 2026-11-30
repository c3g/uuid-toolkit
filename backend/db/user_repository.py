"""
Repository functions for the app's local mirror of who has access.

Access is decided by OPA on every request (``app/core/authorization.py``),
from the COmanage groups oauth2-proxy forwards. This table never grants
access -- it's a local, queryable record of who has used the app and at what
role, kept in sync by ``GET /api/auth/me``. The read-only Users
page displays exactly this table.

How this file connects to the project
-------------------------------------
- ``db/models.py`` defines ``User``.
- ``app/api/auth.py`` calls ``get_user_by_email()`` to find the mirror row,
  ``create_user()`` for someone new, ``sync_role_from_comanage()`` to
  correct a role that no longer matches OPA's answer, and
  ``touch_last_login()``.
- ``get_user_by_sub()`` and ``bind_cilogon_sub()`` were used by the earlier
  in-app CILogon login and are kept for a rollback to it.
- ``app/api/users.py`` lists the rows for the admin-only Users page.
- ``db/database.py`` provides the SQLAlchemy session.

Adding a new role
------------------
There are currently exactly two roles, ``"admin"`` and ``"member"``, listed in
``ALLOWED_ROLES`` below. A new role only needs a change here (and in the
frontend's role-based UI checks) since ``role`` is stored as a plain string,
not a database enum.
"""

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from db.models import User


ALLOWED_ROLES = {"admin", "member"}


def get_user_by_sub(
    session: Session,
    *,
    cilogon_sub: str,
) -> User | None:
    """
    Find an enrolled user by their CILogon ``sub`` claim.

    This is the authoritative lookup used on every login once a person has
    logged in at least once before.
    """
    statement = select(User).where(
        User.cilogon_sub == cilogon_sub
    )

    return session.execute(
        statement
    ).scalar_one_or_none()


def get_user_by_email(
    session: Session,
    *,
    email: str,
) -> User | None:
    """
    Find an enrolled user by email.

    Used for admin enrollment lookups and for matching a pre-enrolled row
    (``cilogon_sub`` still empty) on someone's first successful login.
    """
    cleaned_email = email.strip().lower()

    statement = select(User).where(
        func.lower(User.email) == cleaned_email
    )

    return session.execute(
        statement
    ).scalar_one_or_none()


def list_users(
    session: Session,
) -> list[User]:
    """
    Return every enrolled user ordered by database row ID.
    """
    statement = select(User).order_by(User.id)

    return list(
        session.execute(statement).scalars().all()
    )


def create_user(
    session: Session,
    *,
    email: str,
    role: str,
    name: str | None = None,
    cilogon_sub: str | None = None,
) -> User:
    """
    Enroll a new user by email.

    Parameters
    ----------
    email:
        The email address the person will log in with. Enrollment is
        matched by email until their first successful login, after which
        ``cilogon_sub`` becomes the authoritative identity key.

    role:
        Either ``"admin"`` or ``"member"``.

    Raises
    ------
    ValueError
        Raised when the role is not recognized, the email is empty, or the
        email already belongs to an enrolled user.
    """
    cleaned_email = email.strip().lower()

    if not cleaned_email:
        raise ValueError("Email cannot be empty.")

    if role not in ALLOWED_ROLES:
        raise ValueError(
            f"Role '{role}' is not recognized. "
            f"Allowed roles: {sorted(ALLOWED_ROLES)}."
        )

    user = User(
        email=cleaned_email,
        role=role,
        name=name.strip() if name else None,
        cilogon_sub=cilogon_sub,
    )

    try:
        session.add(user)
        session.commit()
        session.refresh(user)

    except IntegrityError as error:
        session.rollback()

        raise ValueError(
            f"A user with email '{cleaned_email}' "
            "is already enrolled."
        ) from error

    return user


def bind_cilogon_sub(
    session: Session,
    *,
    user_id: int,
    cilogon_sub: str,
) -> User:
    """
    Attach a CILogon ``sub`` claim to a pre-enrolled user row.

    Called once, the first time a person who was enrolled by email logs in
    successfully. Every later login is looked up by ``cilogon_sub`` instead.
    """
    user = session.get(User, user_id)

    if user is None:
        raise ValueError(f"User {user_id} was not found.")

    user.cilogon_sub = cilogon_sub

    session.commit()
    session.refresh(user)

    return user


def sync_role_from_comanage(
    session: Session,
    *,
    user_id: int,
    role: str,
) -> User:
    """
    Overwrite a user's recorded role with the one OPA just gave them.

    COmanage groups are the only source of roles, so this always takes
    effect. A no-op when the role already matches.
    """
    user = session.get(User, user_id)

    if user is None:
        raise ValueError(f"User {user_id} was not found.")

    if user.role != role:
        user.role = role
        session.commit()
        session.refresh(user)

    return user


def touch_last_login(
    session: Session,
    *,
    user_id: int,
    name: str | None = None,
) -> None:
    """
    Record that a user just logged in successfully, and refresh their
    display name when one is given (it comes from the ID token).
    """
    user = session.get(User, user_id)

    if user is None:
        return

    user.last_login_at = func.now()

    if name:
        user.name = name

    session.commit()
