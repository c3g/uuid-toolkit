import os
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker


# ------------------------------------------------------------------
# Python import path
# ------------------------------------------------------------------

BACKEND_DIR = Path(__file__).resolve().parents[1]
APP_DIR = BACKEND_DIR / "app"

if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))


# ------------------------------------------------------------------
# Test database safety
# ------------------------------------------------------------------

_TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")

# If a dedicated test database is configured, make sure application
# imports use it instead of the normal development DATABASE_URL.
if _TEST_DATABASE_URL:
    os.environ["DATABASE_URL"] = _TEST_DATABASE_URL

# ------------------------------------------------------------------
# Identities and a stand-in for the OPA sidecar
# ------------------------------------------------------------------

# Headers oauth2-proxy forwards to the app; tests send them directly.
ADMIN_HEADERS = {
    "X-Forwarded-Email": "admin@test.example",
    "X-Forwarded-User": "admin-sub",
    "X-Forwarded-Preferred-Username": "Test Admin",
    "X-Forwarded-Groups": "test-admins",
}

MEMBER_HEADERS = {
    "X-Forwarded-Email": "member@test.example",
    "X-Forwarded-User": "member-sub",
    "X-Forwarded-Preferred-Username": "Test Member",
    "X-Forwarded-Groups": "test-members",
}


class FakeOPA:
    """
    Stands in for ``core.opa.OPAClient``.

    The real rules live in ``c3g-opa-policies/uuid_toolkit/`` and are tested
    there with ``opa test``. Here the fake only answers "allow everything"
    or "allow these endpoints", so the tests check the app's side: what it
    sends to OPA and what it does with the answer. Every query's input is
    recorded in ``calls``.
    """

    def __init__(
        self,
        *,
        allowed_endpoints: set[str] | None = None,
        role: str | None = "admin",
    ) -> None:
        self.allowed_endpoints = allowed_endpoints
        self.role_answer = role
        self.calls: list[dict] = []

    def allow(self, input_: dict) -> bool:
        self.calls.append(input_)

        if self.allowed_endpoints is None:
            return True

        return input_.get("endpoint") in self.allowed_endpoints

    def role(self, input_: dict) -> str | None:
        return self.role_answer


@pytest.fixture(scope="session")
def test_database_url():
    url = os.getenv("TEST_DATABASE_URL")

    if not url:
        pytest.skip(
            "TEST_DATABASE_URL is not set; "
            "database/API integration tests skipped."
        )

    # Safety check so tests cannot easily run against the real database.
    if "test" not in url.lower():
        pytest.fail(
            "TEST_DATABASE_URL must point to a dedicated test database "
            "whose URL contains the word 'test'."
        )

    return url


@pytest.fixture(scope="session")
def test_engine(test_database_url):
    from db.models import Base

    engine = create_engine(test_database_url)

    Base.metadata.drop_all(bind=engine)

    yield engine

    Base.metadata.drop_all(bind=engine)
    engine.dispose()


@pytest.fixture()
def db_session(test_engine):
    from db.models import Base

    Base.metadata.drop_all(bind=test_engine)
    Base.metadata.create_all(bind=test_engine)

    TestingSessionLocal = sessionmaker(
        bind=test_engine,
        autoflush=False,
        autocommit=False,
    )

    session = TestingSessionLocal()

    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(bind=test_engine)


@pytest.fixture()
def client(test_database_url, test_engine):
    from fastapi.testclient import TestClient

    from core.opa import get_opa_client
    from db.database import get_db_session
    from db.models import Base
    from main import app

    Base.metadata.drop_all(bind=test_engine)
    Base.metadata.create_all(bind=test_engine)

    TestingSessionLocal = sessionmaker(
        bind=test_engine,
        autoflush=False,
        autocommit=False,
    )

    def override_get_db_session():
        session = TestingSessionLocal()

        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db_session] = (
        override_get_db_session
    )

    # Every route goes through OPA. `client` defaults to an admin identity
    # and an OPA that allows everything, so tests not about authorization
    # need no setup. `opa` below exposes the fake to change its answers.
    fake_opa = FakeOPA()
    app.dependency_overrides[get_opa_client] = lambda: fake_opa

    try:
        with TestClient(app, headers=ADMIN_HEADERS) as test_client:
            test_client.fake_opa = fake_opa
            yield test_client
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(bind=test_engine)


@pytest.fixture()
def admin_client(client):
    """
    Alias for ``client`` for readability in auth-specific tests, since
    ``client`` already defaults to an admin identity.
    """
    yield client


@pytest.fixture()
def member_client(client):
    """
    Same client, with member headers, and an OPA that allows only the given
    endpoints (none until the test sets ``fake_opa.allowed_endpoints``).
    """
    client.headers.clear()
    client.headers.update(MEMBER_HEADERS)
    client.fake_opa.allowed_endpoints = set()
    client.fake_opa.role_answer = "member"

    yield client


@pytest.fixture()
def anonymous_client(client):
    """
    Same client, with no oauth2-proxy headers at all: a request that did not
    come through oauth2-proxy.
    """
    client.headers.clear()

    yield client
