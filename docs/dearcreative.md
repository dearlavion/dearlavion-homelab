# Dear Creative

| | API | UI |
|---|---|---|
| Component | `dearcreative-service` | `dearcreative-ui` |
| Repo | `dearlavion-spring-dearcreative-service` | `dearlavion-dearcreative-ui` |
| In k3s | Service `dearcreative:8080`, cluster only | NodePort `30082` |

Deploy: **homelab-deploy-apps** with `package` = `dearcreative`, `deploy_mode` = `kube` (the only supported mode),
`source_ref` = a branch both app repos have.

## One-time setup

| Where | Type | Name | Value |
|---|---|---|---|
| homelab repo | Secret | `DEARCREATIVE_MONGODB_URI` | Atlas connection string (database: `creative-strategist`) |
| homelab repo | Secret | `AUTH_JWT_SECRET` | shared with the auth service ([auth-service.md](auth-service.md)) |
| homelab repo | Secret | `AUTH_SERVICE_KEY` | shared with the auth service; required for Dear Creative |
| both app repos | Secret | `HOMELAB_DISPATCH_TOKEN`, `DEARLAVION_BUILD_KEY` | for **Homelab DEV** |

`SOURCE_REPO_TOKEN` must be able to read both repos, and `GHCR_TOKEN` must be able to pull both images.

## Public address

`https://create.travelbesty.store`: routed to port `30082` in `roles/cloudflared/defaults/main.yml`.
After deploying the apps, run **homelab-cloudflare-tunnel** with Action = `Apply`, Deploy Mode = `Docker Image`
([tunnel.md](tunnel.md)). Login stays signed in only over HTTPS (secure cookie).

Accounts live in the shared auth service (tenant `dearcreative`): deploy `auth-service` first. The UI's nginx sends
`/api/v1/auth/` there.

**Anyone who can reach the site can register an account** (`POST /api/v1/auth/register` is public).
