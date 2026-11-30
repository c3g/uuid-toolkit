"""
Tests for the app's side of authorization.

Who may call what is decided by the Rego policy in
``c3g-opa-policies/uuid_toolkit/`` and tested there with ``opa test``. These
tests use ``FakeOPA`` from ``conftest.py`` and check what the app does
around it: reading oauth2-proxy's headers, sending OPA the right input,
enforcing its answer, and keeping the ``users`` mirror in sync.
"""

from fastapi.routing import APIRoute

from core.authorization import PUBLIC_ENDPOINTS


# ---------------------------------------------------------------------
# Identity headers
# ---------------------------------------------------------------------

def test_request_without_identity_headers_is_rejected(anonymous_client):
    assert anonymous_client.get("/api/projects").status_code == 401
    assert anonymous_client.get("/api/auth/me").status_code == 401
    assert anonymous_client.get("/").status_code == 401
    assert anonymous_client.get("/assets/index.js").status_code == 401

    # Rejected before OPA was asked anything.
    assert anonymous_client.fake_opa.calls == []


def test_health_and_ready_skip_authorization(anonymous_client):
    assert anonymous_client.get("/api/health").status_code == 200
    assert anonymous_client.get("/api/ready").status_code == 200
    assert anonymous_client.fake_opa.calls == []


# ---------------------------------------------------------------------
# What the app sends OPA, and what it does with the answer
# ---------------------------------------------------------------------

def test_opa_input_carries_route_name_and_groups(member_client):
    member_client.fake_opa.allowed_endpoints = {"get_projects"}

    response = member_client.get("/api/projects")

    assert response.status_code == 200
    assert member_client.fake_opa.calls == [
        {
            "method": "GET",
            "path": "/api/projects",
            "endpoint": "get_projects",
            "groups_header": "test-members",
        }
    ]


def test_opa_deny_is_403(member_client):
    member_client.fake_opa.allowed_endpoints = {"get_projects"}

    assert member_client.get("/api/users").status_code == 403
    assert member_client.get("/api/identifier_database").status_code == 403
    assert member_client.get("/").status_code == 403
    assert member_client.get("/assets/index.js").status_code == 403


def test_every_route_but_health_goes_through_opa(member_client):
    """
    Deny by default: with an OPA that allows nothing, every route except the
    public ones is refused, including any route added later.
    """
    from main import app

    for route in app.routes:
        if not isinstance(route, APIRoute) or route.name in PUBLIC_ENDPOINTS:
            continue

        method = sorted(route.methods)[0]
        path = route.path_format.replace("{", "").replace("}", "")

        response = member_client.request(method, path)

        assert response.status_code == 403, (route.name, response.status_code)


def test_route_names_are_unique():
    from main import app

    names = [
        route.name
        for route in app.routes
        if isinstance(route, APIRoute)
    ]

    assert len(names) == len(set(names))


def test_api_docs_are_off_by_default(admin_client):
    # FastAPI's own docs routes would skip authorize(); with them off, these
    # paths fall through to the (authorized) frontend routes instead.
    assert '"openapi"' not in admin_client.get("/openapi.json").text
    assert "swagger" not in admin_client.get("/docs").text.lower()


# ---------------------------------------------------------------------
# GET /api/auth/me and the users mirror
# ---------------------------------------------------------------------

def test_auth_me_returns_identity_and_creates_mirror_row(member_client, test_engine):
    from sqlalchemy.orm import sessionmaker

    from db.user_repository import get_user_by_email

    member_client.fake_opa.allowed_endpoints = {"get_current_user"}

    response = member_client.get("/api/auth/me")

    assert response.status_code == 200
    body = response.json()
    assert body["email"] == "member@test.example"
    assert body["name"] == "Test Member"
    assert body["role"] == "member"

    with sessionmaker(bind=test_engine)() as session:
        user = get_user_by_email(session, email="member@test.example")
        assert user.role == "member"
        assert user.cilogon_sub is None


def test_auth_me_syncs_role_and_keeps_old_sub(admin_client, test_engine):
    """
    An existing row is matched by email, its role follows OPA, and its
    ``cilogon_sub`` is left as it was so a rollback to the old login still
    finds it.
    """
    from sqlalchemy.orm import sessionmaker

    from db.user_repository import create_user, get_user_by_email

    Session = sessionmaker(bind=test_engine)

    with Session() as session:
        create_user(
            session,
            email="admin@test.example",
            role="member",
            cilogon_sub="http://cilogon.org/serverA/users/1",
        )

    response = admin_client.get("/api/auth/me")

    assert response.status_code == 200
    assert response.json()["role"] == "admin"

    with Session() as session:
        user = get_user_by_email(session, email="admin@test.example")
        assert user.role == "admin"
        assert user.cilogon_sub == "http://cilogon.org/serverA/users/1"
        assert user.last_login_at is not None


def _fake_id_token(claims):
    import base64
    import json

    payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return f"Bearer header.{payload}.signature"


def test_auth_me_takes_name_from_id_token_and_updates_it(admin_client, test_engine):
    """
    The display name comes from the ID token's ``name`` claim, and an
    existing row picks up a changed name at the next sign-in. Groups in the
    token are ignored: access follows ``X-Forwarded-Groups`` only.
    """
    from sqlalchemy.orm import sessionmaker

    from db.user_repository import get_user_by_email

    response = admin_client.get(
        "/api/auth/me",
        headers={
            "Authorization": _fake_id_token(
                {"name": "Ada Lovelace", "groups": ["not-used"]}
            ),
        },
    )

    assert response.json()["name"] == "Ada Lovelace"
    assert admin_client.fake_opa.calls[-1]["groups_header"] == "test-admins"

    response = admin_client.get(
        "/api/auth/me",
        headers={"Authorization": _fake_id_token({"name": "Ada King"})},
    )

    assert response.json()["name"] == "Ada King"

    with sessionmaker(bind=test_engine)() as session:
        assert get_user_by_email(session, email="admin@test.example").name == "Ada King"


def test_unreadable_id_token_falls_back_to_preferred_username(admin_client):
    for authorization in (
        "Bearer not-a-jwt",
        "Bearer a.%%%.c",
        "Bearer a.bm90IGpzb24.c",
        _fake_id_token({"name": 42}),
        _fake_id_token({"name": "   "}),
        "Basic dXNlcjpwYXNz",
    ):
        response = admin_client.get(
            "/api/auth/me",
            headers={"Authorization": authorization},
        )

        assert response.status_code == 200
        assert response.json()["name"] == "Test Admin", authorization


def test_auth_me_without_role_is_403(member_client):
    member_client.fake_opa.allowed_endpoints = {"get_current_user"}
    member_client.fake_opa.role_answer = None

    assert member_client.get("/api/auth/me").status_code == 403
