"""
Tests for ``core.opa.OPAClient``: the request it sends, and that every
failure is a deny.

``test_real_opa_server`` runs the client against a real ``opa`` process
loaded with the real policy, when both are available: set
``OPA_POLICY_DIR`` to a ``c3g-opa-policies/uuid_toolkit`` checkout and have
``opa`` on ``PATH``. Skipped otherwise (the policy repo is private, so CI
does not have it).
"""

import json
import os
import shutil
import socket
import subprocess
import time

import httpx
import pytest

from core.opa import OPAClient


def _client(handler) -> OPAClient:
    return OPAClient(
        "http://opa.test:8181/",
        "/uuid_toolkit/authz/",
        transport=httpx.MockTransport(handler),
    )


def _answer(result):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"result": result})

    return handler


def test_sends_input_to_the_rule_url():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((str(request.url), json.loads(request.content)))
        return httpx.Response(200, json={"result": True})

    assert _client(handler).allow({"endpoint": "get_projects"}) is True
    assert seen == [
        (
            "http://opa.test:8181/v1/data/uuid_toolkit/authz/allow",
            {"input": {"endpoint": "get_projects"}},
        )
    ]


@pytest.mark.parametrize(
    "result",
    [False, None, "true", 1, {"allow": True}],
)
def test_anything_but_true_is_deny(result):
    assert _client(_answer(result)).allow({}) is False


def test_undefined_rule_is_deny():
    # OPA answers {} (no "result") for an undefined rule or missing package.
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={})

    assert _client(handler).allow({}) is False


def test_http_error_is_deny():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"result": True})

    assert _client(handler).allow({}) is False


def test_unreachable_opa_is_deny():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    assert _client(handler).allow({}) is False


def test_non_json_answer_is_deny():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="not json")

    assert _client(handler).allow({}) is False


@pytest.mark.parametrize(
    ("result", "expected"),
    [
        ("admin", "admin"),
        ("member", "member"),
        (None, None),
        ("owner", None),
        (True, None),
    ],
)
def test_role_accepts_only_known_roles(result, expected):
    assert _client(_answer(result)).role({}) == expected


# ---------------------------------------------------------------------
# Against a real OPA server and the real policy
# ---------------------------------------------------------------------

def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture(scope="module")
def real_opa():
    policy_dir = os.getenv("OPA_POLICY_DIR")
    opa_binary = shutil.which("opa")

    if not policy_dir or not opa_binary:
        pytest.skip("OPA_POLICY_DIR is not set or opa is not on PATH.")

    data = json.loads(
        open(os.path.join(policy_dir, "data.json")).read()
    )
    port = _free_port()
    process = subprocess.Popen(
        [
            opa_binary,
            "run",
            "--server",
            "--addr",
            f"127.0.0.1:{port}",
            policy_dir,
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    url = f"http://127.0.0.1:{port}"

    try:
        for _ in range(50):
            try:
                httpx.get(f"{url}/health", timeout=0.2).raise_for_status()
                break
            except httpx.HTTPError:
                time.sleep(0.1)
        else:
            pytest.fail("OPA did not start.")

        yield OPAClient(url, "uuid_toolkit/authz"), data

    finally:
        process.terminate()
        process.wait()


def test_real_opa_server(real_opa):
    client, data = real_opa
    admin = data["admins"][0]
    member = data["members"][0]

    def ask(endpoint, groups):
        return client.allow(
            {
                "method": "GET",
                "path": "/not/used",
                "endpoint": endpoint,
                "groups_header": groups,
            }
        )

    assert ask("get_users", admin) is True
    assert ask("get_users", member) is False
    assert ask("validate_identifiers", member) is True
    assert ask("validate_identifiers", "") is False

    assert client.role({"groups_header": admin}) == "admin"
    assert client.role({"groups_header": member}) == "member"
    assert client.role({"groups_header": ""}) is None
