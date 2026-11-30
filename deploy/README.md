# Deploying uuid-toolkit

uuid-toolkit is a **Tier 3a** app in the C3G
[web-app-template](https://github.com/c3g/web-app-template) sense: oauth2-proxy logs people in
against COmanage, and an OPA sidecar decides every request. All three run in one podman pod
on the shared webapp VM, behind the shared nginx. The pod publishes **only oauth2-proxy's
port**.

```
browser ──► nginx (TLS, uuid-toolkit.c3g-app.sd4h.ca)
              └─► <app-host>:<host-port> ──► pod "uuid-toolkit"
                    ├─ oauth2-proxy   0.0.0.0:4180   login, X-Forwarded-* headers
                    ├─ app            127.0.0.1:8000 FastAPI + built React app
                    └─ OPA            127.0.0.1:8181 policy uuid_toolkit.authz
```

Production runs at **https://uuid-toolkit.c3g-app.sd4h.ca** (since release v1.0.0). The files
deployed are in this folder, with internal values replaced by placeholders (`<app-host>`,
`<host-port>`, `<policy-dir>`):

- `systemd/`: the four user units (pod, OPA, oauth2-proxy, app), enabled so they start at
  boot.
- `nginx/uuid-toolkit.conf`: the server block on the shared nginx.

Change those files here first, then copy them to the hosts. Host names, ports, accounts, paths
and how to reach the hosts are in the private runbook, not in this public repo.

## Never publish the app's port

The app trusts the `X-Forwarded-Email` / `-User` / `-Groups` headers and the forwarded ID token.
That is only safe because nothing but oauth2-proxy can reach the app. The app listens on
`127.0.0.1` inside the pod (see `Containerfile`), and the pod publishes oauth2-proxy's 4180
only. If port 8000 is ever published, anyone who can reach it can claim to be an admin. nginx
also clears those headers from client requests, as a second layer.

## What it needs

| What | Value |
|---|---|
| Login | COmanage test registry (issuer `https://test.cilogon.org`), one OIDC client with callback `https://uuid-toolkit.c3g-app.sd4h.ca/oauth2/callback` and the `groups` claim |
| Groups | `uuid-toolkit-admins`, `uuid-toolkit-members` (plain CO groups); names must match `c3g-opa-policies/uuid_toolkit/data.json`, or everyone gets a 403 |
| Policy | `authz.rego` and `data.json` from `c3g-opa-policies/uuid_toolkit/`, in `<policy-dir>`, which OPA watches (until the policy bundle CI publishes bundles OPA can poll) |
| Database | PostgreSQL database `uuid_toolkit` with its own role and a connection limit; the pod reaches the VM's Postgres at `10.0.2.2` (slirp4netns `allow_host_loopback`) |

| Podman secret | Target env var | Container |
|---|---|---|
| `UUID_TOOLKIT_DATABASE_URL` | `DATABASE_URL` | app |
| `UUID_TOOLKIT_OAUTH2_CLIENT_SECRET` | `OAUTH2_PROXY_CLIENT_SECRET` | oauth2-proxy |
| `UUID_TOOLKIT_OAUTH2_COOKIE_SECRET` | `OAUTH2_PROXY_COOKIE_SECRET` | oauth2-proxy |

`DATABASE_URL` looks like `postgresql+psycopg://uuid_toolkit:<pw>@10.0.2.2:5432/uuid_toolkit`.
The cookie secret is 32 random bytes, base64url. Keep the source of each secret in root-only
files and create the podman secrets from them (`podman secret create NAME -` reads only from a
pipe).

## First deploy

1. **Database**: create the role (`LOGIN`, with a connection limit) and the database owned by
   it; `REVOKE CONNECT … FROM PUBLIC`, `GRANT CONNECT` to the role.
2. **Secrets**: write the secret files, then create the three podman secrets.
3. **Policy**: copy `authz.rego` and `data.json` (not the test file) to `<policy-dir>`.
4. **Units**: install `systemd/*.service` with the placeholders filled in, `daemon-reload`,
   `enable` all four.
5. **Tables**, once (and after any schema change):
   ```bash
   podman run --rm --network slirp4netns:allow_host_loopback=true \
   	--secret UUID_TOOLKIT_DATABASE_URL,type=env,target=DATABASE_URL \
   	ghcr.io/c3g/uuid-toolkit:latest python -m scripts.create_tables
   ```
6. **Start**: `systemctl --user start podman-uuid-toolkit-pod.service` (it pulls in the three
   containers).
7. **nginx**: install `nginx/uuid-toolkit.conf` with the placeholders filled in, `nginx -t`,
   then reload. DNS needs nothing: `*.c3g-app.sd4h.ca` already points at the shared nginx.

## Updating

- **App**: publish a GitHub Release (tag `vX.Y.Z`); it builds `ghcr.io/c3g/uuid-toolkit`
  (public) tagged `latest` and `vX.Y.Z`, for amd64 and arm64. The VM's user-level
  `podman-auto-update.timer` picks up the new `latest` **once a day at midnight**; run
  `podman auto-update` as the service user to update now. To roll back, change the image tag
  in `podman-uuid-toolkit-app.service` to the previous release, `daemon-reload` and restart it.
- **Policy**: merge the change in `c3g-opa-policies`, then copy `authz.rego` / `data.json` into
  `<policy-dir>`; OPA reloads on its own (`--watch`).
- **Unit or nginx changes**: edit the files here, copy them over, `daemon-reload` and restart
  the pod (or `nginx -t` and reload).

## Why some settings are there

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
- **No `--skip-auth-route`**: `/api/health` and `/api/ready` skip OPA in the app and are only
  called from inside the pod, so they never need to be public.
- **Images are pinned** (OPA `1.22.4`, oauth2-proxy `v7.15.6`), as the template requires for
  third-party images. Only the app image auto-updates.
- **nginx**: `always` on the security headers, because oauth2-proxy serves its sign-in page with
  a 403; client-sent identity headers cleared; the server's shared per-IP rate limit; larger
  proxy buffers for oauth2-proxy's session cookie; 50 MB uploads.

## Check after deploy

- `https://uuid-toolkit.c3g-app.sd4h.ca/` shows the sign-in page. After login, a member sees the
  toolkit, and only admins see Database Management and Users.
- A logged-in member gets a 403 on `GET /api/users`.
- **Forged headers are ignored.** As a logged-in user, send
  `curl -H 'X-Forwarded-Groups: <other group>' -b _oauth2_proxy=<session cookie> .../api/auth/me`.
  The role must not change. Same with a made-up
  `-H 'Authorization: Bearer x.<base64 of {"name":"Fake"}>.y'`: the returned `name` must still
  be the real one.
- Stop the OPA unit: every request except the health checks gets a 403.

## Sign-in page and logout

When signed out, the browser gets oauth2-proxy's own sign-in page ("UUID-Toolkit", **Sign in
with CILogon**); API calls get a 401 instead. **Sign out** goes to `/oauth2/sign_out`, which ends
the oauth2-proxy session and comes back to that page. The CILogon session stays alive, so
**Sign in** logs straight back in without asking for an identity provider. The page footer
links to CILogon's logout page to end that session too (CILogon has no OIDC end-session
endpoint, so a browser visit is the only way).

An open tab re-checks `/api/auth/me` when it comes back into view, so a sign-out in another
tab shows up there instead of a stale "Signed in as".
