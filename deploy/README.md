# Deploying uuid-toolkit

uuid-toolkit is a **Tier 3a** app in the C3G
[web-app-template](https://github.com/c3g/web-app-template) sense: oauth2-proxy logs people in
against COmanage, and an OPA sidecar decides every request. All three run in one podman pod.
The pod publishes **only oauth2-proxy's port**.

```
nginx ──► pod "uuid-toolkit" (publishes 4180 only)
            ├─ oauth2-proxy   0.0.0.0:4180   login, X-Forwarded-* headers
            ├─ app            127.0.0.1:8000 FastAPI + built React app
            └─ OPA            127.0.0.1:8181 policy uuid_toolkit.authz
```

The systemd units follow `for-maintainers.md` in web-app-template. This page lists what is
specific to this app.

> These commands have not been run on the webapp VM yet. Check them on first deploy, and update
> this page with whatever actually worked.

## Never publish the app's port

The app trusts the `X-Forwarded-Email` / `-User` / `-Groups` headers. That is only safe because
nothing but oauth2-proxy can reach the app. The app listens on `127.0.0.1` inside the pod (see
`Containerfile`), and the pod publishes 4180 only. If port 8000 is ever published, anyone who
can reach it can claim to be an admin.

## Before the first deploy

1. **COmanage**: register an OIDC client for this app with redirect URI
   `https://<app>.c3g-app.sd4h.ca/oauth2/callback`, with the `groups` claim released.
2. **Groups**: `c3g-opa-policies/uuid_toolkit/data.json` names `uuid-toolkit-admins` and
   `uuid-toolkit-members` (plain CO groups, made on the COmanage test registry). The registry
   that serves production must have groups with exactly these names in the `groups` claim, or
   **everyone gets a 403**.
3. **Policy bundle**: publish the `uuid_toolkit` bundle (`opa build -b uuid_toolkit/ --ignore
   authz_test.rego`) to an endpoint the VM can poll. This is `<bundle URL>` below.
4. **Postgres**: create the database and role as in `for-maintainers.md`.

## Secrets

| Podman secret | Target env var | Container |
|---|---|---|
| `UUID_TOOLKIT_DATABASE_URL` | `DATABASE_URL` | app |
| `UUID_TOOLKIT_OAUTH2_CLIENT_SECRET` | `OAUTH2_PROXY_CLIENT_SECRET` | oauth2-proxy |
| `UUID_TOOLKIT_OAUTH2_COOKIE_SECRET` | `OAUTH2_PROXY_COOKIE_SECRET` | oauth2-proxy |

`DATABASE_URL` looks like
`postgresql+psycopg://uuid_toolkit:<pw>@10.0.2.2:5432/uuid_toolkit`. The cookie secret is 32
random bytes, base64-encoded.

## Commands

```bash
podman pod create --name uuid-toolkit \
	--network slirp4netns:allow_host_loopback=true \
	-p <public-port>:4180

podman run -d --name uuid-toolkit-opa --pod uuid-toolkit \
	docker.io/openpolicyagent/opa:1.22.4 \
	run --server --addr 127.0.0.1:8181 --bundle <bundle URL>

podman run -d --name uuid-toolkit-oauth2-proxy --pod uuid-toolkit \
	--secret UUID_TOOLKIT_OAUTH2_CLIENT_SECRET,type=env,target=OAUTH2_PROXY_CLIENT_SECRET \
	--secret UUID_TOOLKIT_OAUTH2_COOKIE_SECRET,type=env,target=OAUTH2_PROXY_COOKIE_SECRET \
	-e OAUTH2_PROXY_PROVIDER=oidc \
	-e OAUTH2_PROXY_OIDC_ISSUER_URL=<COmanage OIDCop issuer URL> \
	-e OAUTH2_PROXY_CLIENT_ID=<client id> \
	-e OAUTH2_PROXY_REDIRECT_URL=https://<app>.c3g-app.sd4h.ca/oauth2/callback \
	-e OAUTH2_PROXY_EMAIL_DOMAINS='*' \
	-e OAUTH2_PROXY_SCOPE='openid email profile org.cilogon.userinfo' \
	-e OAUTH2_PROXY_OIDC_GROUPS_CLAIM=groups \
	-e OAUTH2_PROXY_PASS_USER_HEADERS=true \
	-e OAUTH2_PROXY_PASS_AUTHORIZATION_HEADER=true \
	-e OAUTH2_PROXY_API_ROUTES='^/api/' \
	-e OAUTH2_PROXY_PROVIDER_DISPLAY_NAME=CILogon \
	-e OAUTH2_PROXY_BANNER=UUID-Toolkit \
	-e OAUTH2_PROXY_CUSTOM_SIGN_IN_LOGO=- \
	-e OAUTH2_PROXY_FOOTER='<a href="https://<CILogon host>/logout/">Also sign out of CILogon</a>' \
	-e OAUTH2_PROXY_COOKIE_REFRESH=15m \
	-e OAUTH2_PROXY_UPSTREAMS=http://127.0.0.1:8000 \
	-e OAUTH2_PROXY_HTTP_ADDRESS=0.0.0.0:4180 \
	quay.io/oauth2-proxy/oauth2-proxy:v7.15.6

podman run -d --name uuid-toolkit --pod uuid-toolkit \
	--label io.containers.autoupdate=registry \
	--secret UUID_TOOLKIT_DATABASE_URL,type=env,target=DATABASE_URL \
	ghcr.io/c3g/uuid-toolkit:latest

# Once, and after any schema change:
podman run --rm --pod uuid-toolkit \
	--secret UUID_TOOLKIT_DATABASE_URL,type=env,target=DATABASE_URL \
	ghcr.io/c3g/uuid-toolkit:latest python -m scripts.create_tables
```

Why some of these flags are there:

- **`OAUTH2_PROXY_SCOPE` adds `org.cilogon.userinfo`**: without it CILogon sends no `groups`
  claim, and OPA denies everyone.
- **`OAUTH2_PROXY_PASS_AUTHORIZATION_HEADER=true`** forwards the ID token, from which the app
  reads only the display `name` (oauth2-proxy has no header for it). Access never comes from
  the token.
- **`OAUTH2_PROXY_ALLOWED_GROUPS` is not set.** In Tier 3a, OPA decides access, not the proxy.
- **`OAUTH2_PROXY_API_ROUTES='^/api/'`**: when the session is missing, oauth2-proxy answers API
  calls with a 401 instead of redirecting. The frontend turns that 401 into a fresh login.
- **`OAUTH2_PROXY_COOKIE_REFRESH=15m`**: groups are re-read from COmanage when the session
  refreshes. A removed group can keep working for up to this long.
- **No `--skip-auth-route`**: `/api/health` and `/api/ready` skip OPA in the app. The
  container healthcheck calls them from inside the pod, so they never need to be public.
- **Images are pinned** (OPA `1.22.4`, oauth2-proxy `v7.15.6`), as the template requires for
  third-party images. Only the app image auto-updates.

## Check after deploy

- `https://<app>.c3g-app.sd4h.ca/` redirects to COmanage. After login, a member sees the
  toolkit, and only admins see Database Management and Users.
- A logged-in member gets a 403 on `GET /api/users`.
- **Forged headers are ignored.** As a logged-in member, send
  `curl -H 'X-Forwarded-Groups: <admin group>' -b <session cookie> .../api/auth/me`. The role
  must still be `member`: oauth2-proxy must replace the header, not keep the client's value.
  Same with a made-up `-H 'Authorization: Bearer x.<base64 of {"name":"Fake"}>.y'`: the
  returned `name` must still be the real one.
- Stop the OPA container: every request except the health checks gets a 403.

## Releasing

Publishing a GitHub Release (tag `vX.Y.Z`) builds and pushes `ghcr.io/c3g/uuid-toolkit` tagged
`latest` and `vX.Y.Z` (`.github/workflows/publish-container.yml`). Auto-update picks up the new
`latest` within about 15 minutes. To roll back: `podman pull
ghcr.io/c3g/uuid-toolkit:<previous tag>`, then restart the app's unit with that tag.

## Sign-in page and logout

When signed out, the browser gets oauth2-proxy's own sign-in page ("UUID-Toolkit", **Sign in
with CILogon**); API calls get a 401 instead. **Sign out** goes to `/oauth2/sign_out`, which ends
the oauth2-proxy session and comes back to that page. The CILogon session stays alive, so
**Sign in** logs straight back in without asking for an identity provider. The page footer
links to CILogon's logout page to end that session too (CILogon has no OIDC end-session
endpoint, so a browser visit is the only way).

An open tab re-checks `/api/auth/me` when it comes back into view, so a sign-out in another
tab shows up there instead of a stale "Signed in as".
