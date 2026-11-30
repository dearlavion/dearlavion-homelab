# Security UI → k8s-w1 (Docker)

Workflow: **Actions → homelab-frontend → Run workflow → app `security-ui`**. It builds the image
first by default (`build` on, `source_ref` `main`); turn `build` off to redeploy the existing image
([ci-setup.md](ci-setup.md#building-service-images)).
(or build and deploy from the UI repo: in `dearlavion-security-ui`, **Actions → Homelab DEV → Run workflow**, pick
`vm_target` and `deploy_mode`). Pushing to `dev` does not deploy.

```
UI repo, run by hand ─► homelab-dev.yml: build image ghcr.io/dearlavion/dearlavion-security-ui:homelab
                          └─ gh workflow run homelab-frontend.yml (needs HOMELAB_DISPATCH_TOKEN)
homelab-frontend ─► vm-runner: docker run toolbox ─► ansible playbook/frontend.yml -e app=security-ui
   SSH ubuntu@<NET_PREFIX>.101 (k8s-w1): install Docker (if missing) → docker login ghcr.io
   → check the auth service answers /actuator/health = UP → render /etc/security-ui/nginx.conf
   → docker run security-ui  -p 8080:80  (nginx.conf mounted over the image's) → wait for HTTP 200
```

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

## How the browser reaches the API
The browser only talks to this container (same origin, which the refresh cookie needs).
nginx forwards `/api/v1/auth/` and `/api/v1/superadmin/` to the auth service. The image's own
`nginx.conf` hardcodes the host `auth`, so the role renders its own from
`roles/security_ui/templates/nginx.conf.j2` and mounts it. The upstream defaults to the auth
container on the same VM (`http://<VM IP>:9081`); change `security_ui_auth_upstream` if it moves.

## One-time setup
Needs `GHCR_TOKEN` (secret) and `GHCR_USER` (variable) in the homelab repo, the same ones
`auth-service` uses. In `dearlavion-security-ui`, add the secret `HOMELAB_DISPATCH_TOKEN`
(same token as in the auth repo).

The UI logs in to the `security` tenant (`X-Customer: security`), so the auth service must list
it in `CUSTOMERS`. `auth_service_customers` now includes it: **redeploy the auth service once**.
You also need a SUPERADMIN user in that tenant (see the auth service README).

## Open it
```
http://192.168.8.101:8080        # from the LAN (or via Tailscale with the subnet route)
```
Over plain HTTP the session cookie works because the auth service runs with
`SESSION_COOKIE_SECURE=false`. Behind HTTPS, set it to `true`.

```bash
ssh ubuntu@192.168.8.101 'sudo docker logs --tail 50 security-ui'
```
