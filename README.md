# UUID-Toolkit

Web application for validating and generating research identifiers, with COmanage login through oauth2-proxy and per-request authorization by an OPA sidecar.

## Overview

The UUID Toolkit lets researchers and collaborators upload a spreadsheet of identifiers (CSV, XLSX, or JSON), validate them against a chosen identifier format, generate new identifiers where they're missing, and check the results against a persistent PostgreSQL registry so that a value used months ago is caught as a conflict today. It supports several identifier conventions out of the box, including CPHI, PCGL, RFC4122 UUIDs, and a configurable CUSTOM format, and is built so that a new convention can be added without touching the core pipeline.

## Architecture

The application is a layered pipeline: React collects a request, FastAPI receives it, a strategy registry selects the identifier format's rules, a multi-pass pipeline coordinates validation or generation, and PostgreSQL supplies persistent conflict knowledge.

```
 USER
  |
  v
+------------------+
| React Frontend    |
+--------+---------+
         | HTTP
         v
+------------------+
| FastAPI Routes    |
+--------+---------+
         v
+------------------+
| Core Pipeline     |
+--------+---------+
         v
+------------------+
| Strategy Registry |
+--------+---------+
         |
   +-----+-----+-------+
   |     |     |       |
   v     v     v       v
 UUID  CPHI  PCGL   CUSTOM
         |
         v
+------------------+
| DB Comparison     |
+--------+---------+
         v
+------------------+
| PostgreSQL         |
+------------------+
```

For production-style deployment, the React build is compiled once (`npm run build`) and served directly by FastAPI from the same container image, so there is a single disposable application container in front of a persistent PostgreSQL instance.

## Authentication & Authorization

The app follows **Tier 3a** of the C3G [web-app-template](https://github.com/c3g/web-app-template): it has no login code of its own.

- **Authentication** ("who is this person?") is done by [oauth2-proxy](https://oauth2-proxy.github.io/oauth2-proxy/), in front of the app, against the COmanage OIDC provider. It forwards each request with `X-Forwarded-Email`, `X-Forwarded-User` and `X-Forwarded-Groups` headers.
- **Authorization** ("what can they do here?") is decided by an [OPA](https://www.openpolicyagent.org) sidecar, on every request, from the policy `uuid_toolkit.authz` in the private `c3g-opa-policies` repository.

oauth2-proxy, the app and OPA run in one podman pod that publishes only oauth2-proxy's port. That is why the app can trust the headers. See [Deployment requirements](#deployment-requirements).

**Gate before content, deny by default:** `core/authorization.py` runs before every route, including the pages and the built JS/CSS. It sends OPA `{method, path, endpoint, groups_header}`, where `endpoint` is the FastAPI route name, and returns 401 without identity headers and 403 when OPA denies or cannot be reached. Only `/api/health` and `/api/ready` skip it.

**Roles:** `admin` (every endpoint) and `member` (the toolkit: validate, generate, list projects, save identifiers). The group names live only in the policy's `data.json`. The frontend asks `GET /api/auth/me` for the role to show or hide admin pages; that is cosmetic, every request is still decided by OPA.

**The `users` table is a mirror, not a gate.** `GET /api/auth/me` creates or updates the row for the signed-in email, and the admin-only Users page lists who has signed in. It never grants access.

**Login and logout** are oauth2-proxy's: signed-out visitors get its sign-in page ("UUID-Toolkit", **Sign in with CILogon**), and **Sign out** (`/oauth2/sign_out`) comes back to it. API calls without a session get a 401 (`OAUTH2_PROXY_API_ROUTES=^/api/`); the frontend sends the browser to the sign-in page when `/api/auth/me` returns one (on load, and when the tab comes back into view), and shows a "session expired" message for other calls.

## Code Structure

**Frontend (React + Vite)**

- `frontend-vite/src/`
  - `App.jsx` — route definitions, admin-only route gating
  - `main.jsx` — application bootstrap (`AuthProvider`, `BrowserRouter`)
  - `pages/ToolkitPage.jsx` — the main validate/generate workflow page
  - `pages/DatabaseManagementPage.jsx` — admin project/identifier management
  - `pages/UsersPage.jsx` — read-only list of who has signed in
  - `components/` — `ConfigPanel`, `UploadPanel`, `ResultPanel`, `ResultsTable`, `SummaryCards`, `DownloadActions`, `Sidebar`, `Topbar`, and supporting modals
  - `context/AuthContext.jsx`, `useAuth.js` — signed-in identity and role, 401 → oauth2-proxy login
  - `services/` — `apiClient.js`, `identifiersApi.js`, `projectsApi.js`, `usersApi.js`
  - `layouts/DashboardLayout.jsx` — shared page chrome

**Backend (FastAPI)**

- `backend/app/`
  - `main.py` — app entry point, the app-wide `authorize` dependency, router registration, serving the built frontend
  - `core/` — `pipeline.py` (validation/generation orchestration), `parser.py`, `normalizer.py`, `validation_result.py`, `pipeline_response.py`, `authorization.py` (the per-request OPA check), `identity.py` (oauth2-proxy headers), `opa.py` (OPA client)
  - `strategies/` — `base.py` (the `StrategyInterface` contract), `registry.py` (strategy factory), `uuid_standard.py`, `cphi.py`, `pcgl.py`, `pcgl_modifiers.py`, `custom.py`
  - `api/` — `validate.py`, `generate.py`, `projects.py`, `identifier_database.py`, `database_management.py`, `auth.py`, `users.py`, `utils.py`
- `backend/db/` — `database.py`, `models.py` (`Project`, `IdentifierRegistry`, `User`), `project_repository.py`, `identifier_repository.py`, `comparison.py`, `database_management.py`, `schema_management.py`, `user_repository.py`
- `backend/scripts/` — `create_tables.py`, `reset_tables.py`

**Container / CI**

- `Containerfile` — multi-stage build: Node/Vite compiles the frontend, then a Python runtime image serves both the built assets and the FastAPI backend
- `compose.yml` — local stack shaped like production: PostgreSQL, a one-shot `db-init` step, and oauth2-proxy + app + OPA sharing one network namespace
- `.github/workflows/` — automated tests, and image publish to GHCR on a published GitHub Release

## Features

**1. Identifier strategies**
- CPHI: `<PROJECT_CODE>-<6-digit ID>` (e.g. `NRGI-123456`)
- PCGL: base format identical to CPHI, plus variant modifiers (`NRGI-123456_EXP_4829`) with patient (`SPE`) and sample (`EXP`, `RG`, `ANA`, `LIB`, `WRK`) modifier sets
- UUID: RFC4122 UUIDv4
- CUSTOM: user-configurable prefix/connector/suffix format

**2. Validation and generation, multi-pass**
- Structural validation, then in-file duplicate detection, then database comparison
- Fill-missing generation with collision avoidance against the upload, the database, and other values generated in the same run (bounded retries)
- Derived generation (PCGL-style): one confirmed base identifier produces several variant identifiers in a single pass, regenerated together on collision

**3. PostgreSQL-backed identifier registry**
- Project Tags define comparison scope; a match in the selected scope is a hard conflict, a match elsewhere under the same strategy is a soft warning
- An `Unassigned` system tag catches identifiers saved without a chosen project
- No database migration is needed to add a new strategy — `strategy_name` is a plain string column

**4. Results and downloads**
- Download all rows, only the incorrect rows (for a fix-and-reupload loop), or only the clean rows
- Save clean identifiers directly to the registry

**5. Admin-only database management**
- Create/delete Project Tags, delete identifiers by row, value, project, or strategy, with a separate, more destructive "clear all data" action

## Deployment

Production runs at https://uuid-toolkit.c3g-app.sd4h.ca. How it is deployed on the C3G webapp VM (units, nginx, hosts, updates) is in the internal wiki, not in this public repo. Publishing a GitHub Release (tag `vX.Y.Z`) builds `ghcr.io/c3g/uuid-toolkit`, tagged `latest` and the release tag, for amd64 and arm64.

### Deployment requirements

What any deployment of this app must provide (web-app-template Tier 3a):

- **One podman pod** with oauth2-proxy, the app and an OPA sidecar. The pod publishes **only oauth2-proxy's port (4180)**. The app listens on `127.0.0.1:8000` and trusts the `X-Forwarded-*` headers and the forwarded ID token, so **never publish port 8000**: anyone who could reach it could claim to be an admin. A reverse proxy in front should also clear those headers from client requests.
- **OPA** on `127.0.0.1:8181` with the `uuid_toolkit` policy from `c3g-opa-policies` (package `uuid_toolkit.authz`). If OPA is down or the policy isn't loaded, every request except the health checks gets a 403.
- **oauth2-proxy** (OIDC against COmanage/CILogon), with at least:

  | Setting | Why |
  |---|---|
  | `OAUTH2_PROXY_SCOPE=openid email profile org.cilogon.userinfo` | without `org.cilogon.userinfo`, CILogon sends no `groups` claim and everyone gets a 403 |
  | `OAUTH2_PROXY_OIDC_GROUPS_CLAIM=groups` | the groups OPA decides on |
  | `OAUTH2_PROXY_PASS_USER_HEADERS=true` | the `X-Forwarded-Email`/`-User`/`-Groups` headers the app reads |
  | `OAUTH2_PROXY_PASS_AUTHORIZATION_HEADER=true` | the ID token, read only for the display name |
  | `OAUTH2_PROXY_API_ROUTES=^/api/` | API calls without a session get a 401 (the frontend turns it into a login) instead of a redirect |
  | `OAUTH2_PROXY_UPSTREAMS=http://127.0.0.1:8000` | the app, inside the pod |
  | `OAUTH2_PROXY_COOKIE_REFRESH=15m` | how long a removed group can keep working |

  `OAUTH2_PROXY_ALLOWED_GROUPS` stays unset: OPA decides access, not the proxy. `compose.yml` has the full set, including the sign-in page settings.
- **COmanage**: an OIDC client with the `groups` claim and callback `https://<host>/oauth2/callback`, and the groups named in the policy's `data.json` (`uuid-toolkit-admins`, `uuid-toolkit-members`).
- **PostgreSQL**: a database for the app, given as `DATABASE_URL` (`postgresql+psycopg://…`). Create the tables once, and after any schema change, with `python -m scripts.create_tables` in the app image.
- **Secrets**: `DATABASE_URL` (app), `OAUTH2_PROXY_CLIENT_SECRET` and `OAUTH2_PROXY_COOKIE_SECRET` (oauth2-proxy; 32 random bytes, base64url), as podman secrets, never in the image.

After a deploy, check:
- The site shows the sign-in page. After login, a member sees the toolkit, and only admins see Database Management and Users. A member gets a 403 on `GET /api/users`.
- Forged headers are ignored: with a valid session, a made-up `X-Forwarded-Groups` or `Authorization: Bearer …` header must not change the role or name returned by `/api/auth/me`.
- With OPA stopped, every request except `/api/health` and `/api/ready` gets a 403.

**Sign out** ends the oauth2-proxy session and comes back to its sign-in page; the CILogon session stays alive, so signing in again is one click. The sign-in page footer can link to CILogon's logout page to end that session too (CILogon has no OIDC end-session endpoint).

### Local stack (Podman Compose)

Needs a COmanage OIDC client with redirect URI `http://localhost:4180/oauth2/callback` and a checkout of `c3g-opa-policies` next to this repository (or set `OPA_POLICY_DIR`).

```bash
cp .env.example .env.podman-test   # fill in the database and OAUTH2_PROXY_* values
podman compose -f compose.yml up -d
```

Then open http://localhost:4180.

### Local development (separate dev servers)

There is no oauth2-proxy here: the Vite dev server adds the `X-Forwarded-*` headers itself, from `DEV_FORWARDED_*` in `frontend-vite/.env.local` (see `.env.example`). The backend still asks a real OPA.

```bash
# OPA, watching the policy checkout
opa run --server --addr 127.0.0.1:8181 --watch ../c3g-opa-policies/uuid_toolkit/

# Backend
cd backend
python -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m uvicorn main:app --app-dir app --host 127.0.0.1 --port 8000 --reload

# Frontend
cd frontend-vite
npm install
npm run dev
```

Vite runs on port 5173 and proxies `/api` to the backend on port 8000. Use groups from the policy's `data.json` in `DEV_FORWARDED_GROUPS`.

### Initialize the database

```bash
cd backend
python -m scripts.create_tables
```

## Database Schema

**Core tables:**
- `projects` — Project Tags, unique on `(name, strategy_name)`
- `identifier_registry` — stored identifiers, unique on `(project_id, identifier_value)`, cascading delete from `projects`
- `users` — the local mirror of who has used the app, synced on `GET /api/auth/me` by email (`email`, `role`, `last_login_at`; `cilogon_sub` is left from the earlier CILogon login, kept so a rollback still works)

No database enum or check constraint restricts `strategy_name` — adding a new identifier strategy requires no migration.

## Data Flow

**Validation:**
1. File uploaded with a chosen strategy and configuration
2. Parsed and normalized into a common record shape
3. Structural validation, then in-file duplicate detection
4. Compared against the PostgreSQL registry (hard conflicts / soft warnings)
5. Final summary and clean records returned to the frontend

**Generation:**
1. Existing identifiers are validated and classified; missing rows are identified
2. A blocked-identifier set is built from valid uploaded values plus database-reserved values
3. Candidates are generated for missing rows and checked against that set and each other, with bounded retries on collision
4. Final database comparison, then results returned

**Save:**
1. Clean identifiers from a validate/generate run are POSTed to the registry
2. Already-saved identifiers are skipped rather than erroring
3. A project/strategy mismatch is rejected (a PCGL identifier cannot be saved into a CPHI project)

## Troubleshooting

**Authentication issues:**
- Everyone gets a 403: the policy's `data.json` groups don't match what COmanage puts in the `groups` claim (`uuid-toolkit-admins`, `uuid-toolkit-members`), or OPA is down or has not loaded its bundle — the app fails closed.
- 401 on every API call behind oauth2-proxy: check `OAUTH2_PROXY_PASS_USER_HEADERS=true`.
- A person removed from a group keeps access for up to `OAUTH2_PROXY_COOKIE_REFRESH` (15 minutes).
- In `npm run dev`, a 401 means `DEV_FORWARDED_EMAIL` is not set in `frontend-vite/.env.local`.

**Database issues:**
- Ensure `DATABASE_URL` points at a reachable PostgreSQL instance
- Run `python -m scripts.create_tables` to create missing tables (safe to re-run; it does not touch existing tables)
- `python -m scripts.reset_tables --confirm-reset` drops and recreates everything — development only, never point it at production

**Local Podman networking (Windows):**
- `http://localhost:4180` failing to connect usually means the request needs to go to the Podman VM's IP instead of `localhost` — check it with `podman machine ssh "ip -4 -o addr show eth0"`. The COmanage client's redirect URI must then use that IP too.

## Contact

- Johnny Weng Lin: johnny.wenglin@mail.mcgill.ca
- Paul Stretenowich: paul.stretenowich@mcgill.ca
