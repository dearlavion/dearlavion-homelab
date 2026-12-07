# Travel Besty (UI + store engine)

| Piece | Role | Image (`:homelab`) | In k3s | Docker (`normal`) |
|---|---|---|---|---|
| Store engine | `store_service` | `ghcr.io/dearlavion/dearlavion-spring-store-engine-service` | `store-engine:4010`, cluster only | port 4010 |
| Storefront | `travel_besty_ui` | `ghcr.io/dearlavion/dearlavion-travel-besty-ui` | NodePort `30081` | port 8081 |

```
Browser ─► travel-besty-ui (nginx) ─┬─ /api/auth/...  ─► auth:9081
                                    └─ /api/store/... ─► store-engine:4010 ─► auth:9081 (checks tokens)
                                                              └─► MongoDB Atlas
```

Through the UI, the only auth endpoints are `login`, `register`, `me` and `admin/users`. Everything
else under `/api/auth/` returns 404. Login and sign-up are limited to about 10 per minute per visitor.

## One-time setup

| Where | Type | Name | Value |
|---|---|---|---|
| homelab repo | Secret | `STORE_MONGODB_URI` | Atlas connection string **including the database name** (this decides which data the store shows) |
| homelab repo | Secret | `STORE_INTERNAL_API_KEY` | optional (empty = random per deploy) |
| both app repos | Secret | `HOMELAB_DISPATCH_TOKEN` | same token as in the auth repo |

`GHCR_TOKEN`, `GHCR_USER`, `NET_PREFIX` and the `AUTH_*` secrets are the ones already used. The token
must be able to read both new images. `travelbesty` is already in `auth_service_customers`.

## Deploy, in this order

1. Push the homelab changes to `dev`.
2. **homelab-deploy-apps → `service` = `authentication-service`** (`kube`), if auth is not already running in the cluster.
3. **homelab-deploy-apps → `package` = `travelbesty`** (`kube`, `source_ref` `dev`): builds missing images
   (the UI with the `homelab` configuration), then deploys the store engine and then the UI. Needs the
   one-time setup in [ci-setup.md](ci-setup.md#building-service-images). Each repo's **Homelab DEV**
   does the same for its own app.

"Run workflow" appears only once the workflow file is on the repo's default branch.
Running it again with no new commits redeploys the existing images.

On the LAN, open `http://<node IP>:30081`. Login uses a bearer token, so it also works over plain HTTP,
but the password is then sent unencrypted: use it on a trusted network only.

## Admins and permissions

A user is an admin when their role in the `travelbesty` tenant is `ADMIN` or `STAFF`. The store
engine's username allowlist is deliberately empty here (`store_service_admin_usernames`). The UI
still shows admin menus to a user named `admin`, but without an admin role the store engine rejects
their admin calls.

**First admin:** signing up in the store only creates a `USER`. With a superadmin account (security
UI), create a `travelbesty` user with the Admin role, or give that role to an existing user. The
store's own user pages cannot change roles.

The store engine's admin routes need the role's permission: `read` (view), `create` (`POST`),
`update` (`PUT`/`PATCH`), `delete`. A read-only admin can open admin pages, but changes are refused.
The auth service applies the same rules to user management. This needs a store engine image built
with permission checks; an older image lets any admin change data.

## Passwords and sessions

**Forgot password** emails the user a link to `https://travelbesty.store/reset-password`. The link works
once and expires after 15 minutes; the new password needs 8+ characters. It needs:

- the auth service's SMTP secrets (`AUTH_SMTP_USERNAME`, `AUTH_SMTP_PASSWORD`, see [auth-service.md](auth-service.md)),
- an auth service image built with `PROJECT_RESET_URLS` support (the address is `auth_service_project_reset_urls`),
- the public address below, since the emailed link points there.

An admin can also set a new password in **Admin → Users**. Logins last 24 hours by default, then the user
logs in again. A password reset does not end logins that were already issued.

## Master data (the survey's option lists)

Destinations, seasons, activities and the other lists are part of the store engine (`/api/store/destinations`,
`/api/store/collections`, ...), stored in the same database as the products. There is no separate service.

A new database has no values, so the survey would show no options. For the first deploy set
`store_service_master_data_seed_when_empty: "true"` (or pass `MASTER_DATA_SEED_WHEN_EMPTY` through
`store_service_extra_env`). At startup it fills each list that has **no values yet**; a list that already has
values is never changed. The service also adds its list registry (`master_collections`) and a unique
index on each list's `value` to the database on every start. All master data collections are prefixed
`master_` (`master_destinations`, `master_seasons`, ...).

Lists are edited in **Admin → Master data** and need the same permissions as other admin pages. The
UI image must be built from a version whose `homelab` configuration points `masterDataUrl` at `/api/store`.

## Not deployed yet

| Missing service | Effect |
|---|---|
| Payment | Submitting and reviewing payment proof does not work. |
| Media | Admin photo uploads do not work. |
| Notification | "Email my kit" uses `mailto:`; no newsletter email is sent. |

## Public address: https://travelbesty.store

The tunnel route `travelbesty.store → http://<net prefix>.101:30081` is in `cloudflared_routes`
(`roles/cloudflared/defaults/main.yml`). It needs the UI deployed with `deploy_mode=kube`. The store
engine and auth service stay private: the public reaches them only through the UI's nginx paths.
The site is open to anyone (no Cloudflare Access): visitors can sign up.

1. Deploy auth, the store engine and the UI (`kube`), and check
   `http://<net prefix>.101:30081/api/store/health` answers `{"status":"UP"}`.
2. **Once only:** in Cloudflare → `travelbesty.store` → **DNS → Records**, delete any existing `A`,
   `AAAA` or `CNAME` record named `travelbesty.store` (`@`). Cloudflare allows no CNAME beside them,
   so the run cannot create the tunnel record. Note their values first. Leave `MX` and `TXT` records.
3. **homelab-cloudflare-tunnel → `apply`, `deploy_mode` `normal`, `vm_target` `auto`.** `normal` is
   the live tunnel; `kube` is the separate test tunnel and does not serve this hostname. If the
   connector already runs on another VM, choose that one (see [tunnel.md](tunnel.md)).
4. Turn on **SSL/TLS → Edge Certificates → Always Use HTTPS**, so passwords are not sent over HTTP.

The apply checks every route before changing anything, so if the UI or the security UI is down, the
run stops. `www.travelbesty.store` has no route.

## After deploying, check

Sign up, log in, open **Admin → Users** as a full admin, then try a change as a read-only admin (it
should be refused).

## Check it from the LAN

```bash
curl http://192.168.8.101:30081/api/store/health        # {"status":"UP"}
curl -i http://192.168.8.101:30081/api/auth/auth/verify  # 404: not exposed
```
