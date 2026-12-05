# Auth service → k8s-w1 (Docker)

Workflow: **Actions → homelab-services → Run workflow → service `auth-service`**

```
GitHub secrets ─► workflow step env ─► docker run toolbox (on vm-runner) ─► ansible services.yml
                                          └─ play 3: add VM <NET_PREFIX>.101 → role auth_service
                                               SSH ubuntu@k8s-w1: install Docker → docker login ghcr.io
                                               → docker run auth-service (port 9081) → wait for /actuator/health
```

Nothing is installed or scripted on vm-runner: it only runs the toolbox container.
The image (tag `:homelab`) is built from `dearlavion-spring-authentication-service`, either by this
workflow or by that repo's own workflow.

**homelab-services builds the image first by default** (`build` on, from `source_ref`, default
`main`), then deploys it. Turn `build` off to redeploy the image already in the registry. Setup:
[ci-setup.md](ci-setup.md#building-service-images).

You can also build and deploy from the service repo: in `dearlavion-spring-authentication-service`, **Actions → Homelab DEV →
Run workflow**, pick `vm_target` and `deploy_mode`. Pushing to `dev` does not deploy.

## VM target and deploy mode

| Option | Choices | Default |
|---|---|---|
| `deploy_mode` | `kube` (k3s, node picked by the scheduler), `normal` (Docker on that VM) | `kube` |
| `vm_target` | `auto`, `k8s-w1`, `k8s-w2` | `auto` |

The default is `kube`. **The live site still runs in Docker until you switch it: to update it, choose
`normal`.** A run that sends no `deploy_mode` through GitHub also gets `kube`.

- **normal** is refused on a VM that is a k3s node (Docker can break pod networking). `k8s-w2` has
  joined the cluster, so use `kube` there.
- **kube** needs `vm_target` = `auto` (a named VM is refused). The Kubernetes scheduler picks a
  worker from what the pod requests and what is unreserved; pods are kept off `k8s-cp`. At least one
  worker must be `Ready`. The run log shows the chosen node (`NODE` column). Two apps may or may not
  land on different workers, and running pods are not moved when a node joins.
- In `normal` mode, `auto` means `k8s-w1`.
- **kube** runs `k3s kubectl` on `k8s-cp` and deploys into the `dearlavion-dev-ns` namespace (`kube_namespace` in `ansible/vars/kube.yml`). It does not
  stop or change a Docker deploy, so both can run side by side.
  **Both use the same database and secrets: changes made through either one are real.**
- Deploy the auth service in `kube` mode before the UI: the UI calls the `auth` Service inside the cluster.
- In `kube` mode auth is internal only. The UI is on `http://<node IP>:30080` (LAN). Login needs HTTPS
  while the session cookie is `Secure`, and the UI's HTTPS origin must be in `auth_service_frontend_origins`.
- The Cloudflare tunnel is unchanged: it still points to the Docker UI on `k8s-w1:8080`.
- There is no rollback action. To go back, on `k8s-cp`: `sudo k3s kubectl rollout undo deployment/<name> -n dearlavion-dev-ns`.
  The image uses a fixed tag, so this restores the earlier settings, not necessarily the earlier image build.

## One-time setup (repo → Settings → Secrets and variables → Actions)

| Type | Name | Value |
|---|---|---|
| Secret | `AUTH_MONGODB_URI` | Atlas connection string |
| Secret | `AUTH_JWT_SECRET` | base64 HMAC key (same one other services verify with) |
| Secret | `AUTH_SERVICE_KEY` | shared key for `/auth/internal/*` (can be empty) |
| Secret | `AUTH_PROVISION_SECRET` | needed to create ADMIN/STAFF (can be empty) |
| Secret | `AUTH_SMTP_USERNAME` | Gmail address that sends password reset emails (superadmins and Travel Besty users) (can be empty: no emails) |
| Secret | `AUTH_SMTP_PASSWORD` | Gmail app password for that address, without spaces (can be empty: no emails) |
| Secret | `GHCR_TOKEN` | **read-only** PAT with `read:packages` for the image |
| Variable | `GHCR_USER` | GitHub user that owns that token |

Other settings (tenants, Kafka, cookie path, memory, image tag) are in
`ansible/roles/auth_service/defaults/main.yml`.

## Check it

```bash
curl http://192.168.8.101:9081/actuator/health      # from the LAN
ssh ubuntu@192.168.8.101 'sudo docker logs --tail 50 auth-service'
```

Redeploy after a new image: run the same workflow again (`pull: always` replaces the container).
