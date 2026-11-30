# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

UUID-Toolkit: a FastAPI + React app to validate and generate research identifiers (CPHI, PCGL, UUIDv4, CUSTOM) from uploaded CSV/XLSX/JSON files, checked against a PostgreSQL identifier registry. It is a Tier 3a app of the C3G web-app-template (`../web-app-template`): oauth2-proxy does the COmanage login in front of it, and an OPA sidecar authorizes every request. See `README.md` for the full feature and deployment description.

## Commands

Backend (run from `backend/`, Python 3.12):

```bash
python -m pip install -r requirements-dev.txt
python -m uvicorn main:app --app-dir app --host 0.0.0.0 --port 8000 --reload
python -m scripts.create_tables                    # idempotent; creates missing tables only
python -m scripts.reset_tables --confirm-reset     # drops everything — dev only

python -m pytest -v                                # full suite (what CI runs)
python -m pytest tests/test_pcgl_strategy.py -v    # one file
python -m pytest tests/test_api.py -k "save" -v    # one test by name

opa run --server --addr 127.0.0.1:8181 --watch ../../c3g-opa-policies/uuid_toolkit/   # local OPA for the dev server
```

DB/API tests need `TEST_DATABASE_URL` (e.g. `postgresql+psycopg://uuid_app:test_password@127.0.0.1:5432/uuid_toolkit_test`); without it they are skipped. The URL must contain the word `test` or the fixtures fail on purpose. Fixtures drop and recreate all tables around each test, so never point it at a real database. `tests/test_opa_client.py::test_real_opa_server` also runs the real policy when `OPA_POLICY_DIR` points at `c3g-opa-policies/uuid_toolkit` and `opa` is on PATH; otherwise it is skipped (the policy repo is private, so CI skips it).

Frontend (run from `frontend-vite/`, Node 24):

```bash
npm ci
npm run dev     # Vite on :5173, proxies /api to :8000 and adds DEV_FORWARDED_* from .env.local as X-Forwarded-* headers
npm run lint
npm run build   # output in frontend-vite/dist, served by FastAPI in production
```

Full stack: `podman compose -f compose.yml up -d` (Postgres, one-shot `db-init`, and oauth2-proxy + app + OPA sharing one network namespace like the production pod; only :4180 is published). It reads `.env.podman-test` (not committed; base it on `.env.example`) and needs a real COmanage client. Production (https://uuid-toolkit.c3g-app.sd4h.ca): `deploy/README.md`, with the deployed systemd units and nginx block in `deploy/`; edit them there first, then copy to the hosts. Internal hosts, ports, accounts and paths stay out of this public repo (placeholders like `<app-host>`).

CI (`.github/workflows/ci.yml`): frontend `npm run lint` + `npm run build`; backend `pytest` against a Postgres 17 service. `publish-container.yml` pushes the image to GHCR (`latest` + the release tag) when a GitHub Release is published.

## Import layout (non-obvious)

The backend has two import roots. Uvicorn runs with cwd `backend/` and `--app-dir app`, so:
- `backend/app/` provides the top-level packages `api`, `core`, `strategies`, and module `main`.
- `backend/` provides `db` and `scripts`.

Imports are absolute against these roots (`from core.pipeline import ...`, `from db.models import ...`), never `from app.core ...`. `tests/conftest.py` adds `backend/app` to `sys.path` to match. `db/database.py` raises at import time if `DATABASE_URL` is unset, and `main.py` raises at import time if two routes share a name (OPA keys its rules on route names).

## Architecture

Request flow: React page → `/api/*` router (`app/api/`) → pipeline (`app/core/pipeline.py`) → `strategies.registry.get_strategy(name, config)` → concrete strategy → DB comparison (`db/comparison.py`) → response shaped by `core/pipeline_response.py`.

**Strategies** (`app/strategies/`): every format implements `StrategyInterface` in `base.py`. `validate()` returns `{"valid", "error", "message"}` (enforced by `core/validation_result.py`); `generate()` returns one candidate string. Strategies check format only. In-file duplicates, database conflicts, and collision retries (`MAX_GENERATION_ATTEMPTS`) are the pipeline's job. `registry.py` validates the config needed to choose a strategy (e.g. PCGL picks `PCGLStrategy` vs `PCGL_Modifiers` from `variant`/`variants`, with allowed variants per `entity_type`). Strategies that derive several IDs from one source ID override `get_strategy_info()` and `generate_derived_identifiers()`; the pipeline switches to derived generation based on that metadata.

Adding a strategy: new class + register in `registry.py` + API config validation if needed + tests; on the frontend, add it to `ConfigPanel.jsx` and to `buildConfig()` in `pages/ToolkitPage.jsx`. No DB migration is needed: `strategy_name` is a plain string column. The docstrings in `base.py` and `registry.py` list these steps in full.

**Pipelines**: validation is multi-pass (structural → in-file duplicates, which mark every row sharing the value invalid → DB comparison). Generation builds a blocked set from valid uploaded values plus DB-reserved values, then generates for missing rows while avoiding that set and other values generated in the same run.

**Registry / DB** (`db/`): SQLAlchemy models `Project` (unique `(name, strategy_name)`), `IdentifierRegistry` (unique `(project_id, identifier_value)`, cascade from project), `User`. Repositories hold the queries. A match in the selected project scope is a hard conflict; a match in another project under the same strategy is a soft warning. Each strategy gets its own `Unassigned` project (created on demand in `project_repository.py`) for saves made with no project. Schema is created via `Base.metadata.create_all` (no Alembic).

**Auth** (`app/core/authorization.py`, `identity.py`, `opa.py`; policy in `../c3g-opa-policies/uuid_toolkit/`):
- `authorize()` is an app-wide dependency (`FastAPI(dependencies=[...])`), so every route, including routes added later, runs it. It reads oauth2-proxy's `X-Forwarded-Email`/`-User`/`-Groups` headers (none → 401), then asks OPA `allow` with `{method, path, endpoint, groups_header}` (deny or OPA unreachable → 403). Only `PUBLIC_ENDPOINTS` (`health_check`, `readiness_check`) skip it.
- `endpoint` is the FastAPI route name, i.e. the endpoint function's name, and the Rego rules key on it. **Renaming an endpoint function changes access**: update `member_endpoints` in the policy. A new member-accessible route needs a policy change; admins get every endpoint.
- Don't add `app.mount(...)`: mounts bypass app dependencies, which is why built assets are served by the `serve_frontend_asset` route. FastAPI's `/docs` and `/openapi.json` also bypass them, so they are off unless `API_DOCS_ENABLED=true`.
- The display name comes from the ID token oauth2-proxy forwards as `Authorization: Bearer` (`OAUTH2_PROXY_PASS_AUTHORIZATION_HEADER`), decoded without signature check in `core/identity.py`. Read nothing else from it: access comes only from `X-Forwarded-Groups` via OPA.
- The headers are trusted only because the pod publishes just oauth2-proxy's port and the app listens on `127.0.0.1` (`Containerfile`). Never publish the app's port.
- `GET /api/auth/me` asks OPA's `role` rule (UI only) and upserts the `users` mirror by email. It never touches `cilogon_sub`, which is kept so a rollback to the old CILogon login still matches rows. The mirror never grants access.
- Group names live only in the policy's `data.json`: `uuid-toolkit-admins` and `uuid-toolkit-members`, plain CO groups on the COmanage test registry (they replace the old `CO:COU:c3g tech-dev uuid-toolkit:*` groups).

**Tests and auth**: the `client` fixture sends admin `X-Forwarded-*` headers and overrides `get_opa_client` with `FakeOPA` (allows everything, role admin); `client.fake_opa` records every OPA input. `member_client` switches to member headers and an OPA that allows only `fake_opa.allowed_endpoints`; `anonymous_client` sends no headers. Policy rules themselves are tested in the policy repo with `opa test uuid_toolkit/ -v`.

**Frontend** (`frontend-vite/src/`): React 19 + react-router, plain JS/JSX, no state library. `context/AuthContext.jsx` holds identity and role (a 401 from `/api/auth/me`, on load or when the tab comes back into view, sends the browser to oauth2-proxy's sign-in page `/oauth2/sign_in`, once per 30 s; other 401s show a "session expired" message), and `App.jsx` hides admin-only routes. All HTTP goes through `services/apiClient.js` (same-origin, `API_BASE_URL = ""`) and the per-domain `services/*Api.js` modules.

## Conventions

Backend modules start with a long docstring that explains how the file connects to the rest of the system. Keep it current when you change a module's role. The code uses one argument per line in calls and signatures. Follow that style.
