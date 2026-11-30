"""
Client for this app's OPA sidecar.

OPA runs in the same podman pod as the app (see the web-app-template's
``for-maintainers.md``) and answers two questions from the policy in
``c3g-opa-policies/uuid_toolkit/``:

- ``allow``: may this request go through? Asked on every request by
  ``core/authorization.py``.
- ``role``: ``"admin"``, ``"member"``, or ``None``. Asked only by
  ``GET /api/auth/me``, so the frontend can show or hide admin pages. It is
  cosmetic; every request is still decided by ``allow``.

This follows the same recipe as ``c3g-flask-opa``'s ``OPAClient`` (which is
Flask-only), on ``httpx`` instead of ``requests``.

Fail closed: any network error, timeout, non-2xx response, or answer that is
not the expected shape is treated as deny (``allow`` returns ``False``,
``role`` returns ``None``). An OPA outage must block requests, never let them
through.

Environment variables
----------------------
``OPA_URL`` (default ``http://127.0.0.1:8181``) and ``OPA_POLICY_PACKAGE``
(default ``uuid_toolkit/authz``, the Rego package with dots replaced by
slashes).
"""

import logging
import os
from functools import lru_cache

import httpx


logger = logging.getLogger(__name__)

_ALLOWED_ROLES = {
    "admin",
    "member",
}


class OPAClient:
    """
    Query one Rego package on the app's local OPA sidecar.
    """

    def __init__(
        self,
        opa_url: str,
        policy_package: str,
        *,
        timeout: float = 2.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.opa_url = opa_url.rstrip("/")
        self.policy_package = policy_package.strip("/")
        self._client = httpx.Client(
            timeout=timeout,
            transport=transport,
        )

    def _query(
        self,
        rule: str,
        input_: dict,
    ):
        """
        Return the rule's ``result`` value, or ``None`` on any failure.
        """
        url = f"{self.opa_url}/v1/data/{self.policy_package}/{rule}"

        try:
            response = self._client.post(
                url,
                json={"input": input_},
            )
            response.raise_for_status()
            body = response.json()

        except (httpx.HTTPError, ValueError):
            logger.exception(
                "OPA query to %s failed; denying.",
                url,
            )
            return None

        if not isinstance(body, dict):
            return None

        return body.get("result")

    def allow(
        self,
        input_: dict,
    ) -> bool:
        """
        Return whether OPA allows this request. Anything but a literal
        ``true`` from OPA is a deny.
        """
        return self._query("allow", input_) is True

    def role(
        self,
        input_: dict,
    ) -> str | None:
        """
        Return ``"admin"``, ``"member"``, or ``None``.
        """
        result = self._query("role", input_)

        if result in _ALLOWED_ROLES:
            return result

        return None


@lru_cache
def get_opa_client() -> OPAClient:
    """
    Return the app's OPA client, built once from the environment.

    Used through ``Depends()``, so tests replace it with
    ``app.dependency_overrides[get_opa_client]``.
    """
    return OPAClient(
        os.getenv("OPA_URL", "http://127.0.0.1:8181"),
        os.getenv("OPA_POLICY_PACKAGE", "uuid_toolkit/authz"),
    )
