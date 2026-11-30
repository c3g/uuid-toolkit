# Deploying uuid-toolkit

uuid-toolkit is a **Tier 3a** app in the C3G
[web-app-template](https://github.com/c3g/web-app-template) sense: oauth2-proxy logs people in
against COmanage, and an OPA sidecar decides every request. All three run in one podman pod.
The pod publishes **only oauth2-proxy's port**.

```
browser ──► nginx on web (TLS, uuid-toolkit.c3g-app.sd4h.ca)
              └─► prod-appserver-podman-1:8008 ──► pod "uuid-toolkit"
                    ├─ oauth2-proxy   0.0.0.0:4180   login, X-Forwarded-* headers
                    ├─ app            127.0.0.1:8000 FastAPI + built React app
                    └─ OPA            127.0.0.1:8181 policy uuid_toolkit.authz
```

Production runs at **https://uuid-toolkit.c3g-app.sd4h.ca** since 2026-11-30 (release v1.0.0).
The files actually deployed are in this folder:

- `systemd/` — the four user units, installed in `/home/genome/.config/systemd/user/` on
  `prod-appserver-podman-1` and enabled (they start at boot; `genome` has lingering on).
- `nginx/uuid-toolkit.conf` — the server block in `/etc/nginx/conf.d/` on `web`.

Change those files here first, then copy them to the hosts.

## Never publish the app's port

The app trusts the `X-Forwarded-Email` / `-User` / `-Groups` headers and the forwarded ID token.
That is only safe because nothing but oauth2-proxy can reach the app. The app listens on
`127.0.0.1` inside the pod (see `Containerfile`), and the pod publishes 4180 only (as 8008 on
the host). If port 8000 is ever published, anyone who can reach it can claim to be an admin.
nginx also clears those headers from client requests, as a second layer.

## What is where

| What | Where |
|---|---|
| Login | COmanage **test** registry (issuer `https://test.cilogon.org`), OIDC client id 69, callbacks for `localhost:4180` and production |
| Groups | `uuid-toolkit-admins`, `uuid-toolkit-members` (plain CO groups on the test registry) |
| Policy | a copy of `c3g-opa-policies/uuid_toolkit/{authz.rego,data.json}` in `/home/genome/uuid-toolkit/opa/`, which OPA watches |
| Database | `uuid_toolkit`, owned by role `uuid_toolkit` (connection limit 30), on the VM's own Postgres; the pod reaches it at `10.0.2.2:5432` |
| Secret files | `/etc/uuid-toolkit/secrets/` (root only): `DATABASE_URL`, `DB_PASSWORD`, `OAUTH2_CLIENT_SECRET`, `OAUTH2_COOKIE_SECRET` |
| Podman secrets | made from those files, see below |

| Podman secret | Target env var | Container |
|---|---|---|
| `UUID_TOOLKIT_DATABASE_URL` | `DATABASE_URL` | app |
| `UUID_TOOLKIT_OAUTH2_CLIENT_SECRET` | `OAUTH2_PROXY_CLIENT_SECRET` | oauth2-proxy |
| `UUID_TOOLKIT_OAUTH2_COOKIE_SECRET` | `OAUTH2_PROXY_COOKIE_SECRET` | oauth2-proxy |

## Running commands on the hosts

Both hosts are reached through the bastion as `bastion_user`; the containers belong to `genome`:

```bash
ssh stretenp@bastion.sd4h.ca -- bastion_user@prod-appserver-podman-1 -- '<command>'
ssh stretenp@bastion.sd4h.ca -- bastion_user@web -- '<command>'

# On prod-appserver-podman-1, run podman and systemctl as genome (from a readable cwd such as /tmp):
G='sudo -u genome XDG_RUNTIME_DIR=/run/user/1002 DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1002/bus'
$G systemctl --user status podman-uuid-toolkit-pod.service
$G podman logs --tail 50 uuid-toolkit-app
```

Gotchas found on the first deploy:

- The bastion drops quoting and multi-line commands: send a script base64-encoded and run it
  with `f=$(mktemp); echo <b64> | base64 -d > $f; bash $f`.
- `bastion_user` can't list `/etc/uuid-toolkit` or `/home/genome`, so a glob there must run
  inside `sudo sh -c '…'`, not as `sudo chmod … /dir/*`.
- `podman secret create NAME -` reads only from a pipe: `sudo cat <file> | $G podman secret create NAME -`.

## First deploy (as done on 2026-11-30)

1. **Database**: as `postgres`, create role `uuid_toolkit` (`LOGIN CONNECTION LIMIT 30`) and
   database `uuid_toolkit` owned by it; `REVOKE CONNECT … FROM PUBLIC`, `GRANT CONNECT` to the
   role.
2. **Secrets**: write the four files in `/etc/uuid-toolkit/secrets/` (mode 600; the cookie
   secret is 32 random bytes, base64url), `DATABASE_URL` as
   `postgresql+psycopg://uuid_toolkit:<pw>@10.0.2.2:5432/uuid_toolkit`, then create the three
   podman secrets from them.
3. **Policy**: copy `authz.rego` and `data.json` (not the test file) to
   `/home/genome/uuid-toolkit/opa/`, owned by `genome`.
4. **Units**: install `systemd/*.service`, `daemon-reload`, `enable` all four.
5. **Tables**, once (and after any schema change):
   ```bash
   $G podman run --rm --network slirp4netns:allow_host_loopback=true \
   	--secret UUID_TOOLKIT_DATABASE_URL,type=env,target=DATABASE_URL \
   	ghcr.io/c3g/uuid-toolkit:latest python -m scripts.create_tables
   ```
6. **Start**: `$G systemctl --user start podman-uuid-toolkit-pod.service` (it pulls in the
   three containers).
7. **nginx**: install `nginx/uuid-toolkit.conf` on `web`, `nginx -t`, then reload. DNS needs
   nothing: `*.c3g-app.sd4h.ca` already points at `web`.

## Updating

- **App**: publish a GitHub Release (tag `vX.Y.Z`); it builds `ghcr.io/c3g/uuid-toolkit`
  (public) tagged `latest` and `vX.Y.Z`, for amd64 and arm64. `genome`'s
  `podman-auto-update.timer` picks up the new `latest` **once a day at midnight**; to update
  now, run `$G podman auto-update`. To roll back, change the image tag in
  `podman-uuid-toolkit-app.service` to the previous release, `daemon-reload` and restart it.
- **Policy**: merge the change in `c3g-opa-policies`, then copy `authz.rego` / `data.json` into
  `/home/genome/uuid-toolkit/opa/`; OPA reloads on its own (`--watch`). This copy is temporary
  until the policy bundle CI publishes bundles OPA can poll.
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
  a 403; larger proxy buffers for oauth2-proxy's session cookie; the server's shared `general`
  rate limit (10 r/s per IP, McGill exempt); 50 MB uploads.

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
