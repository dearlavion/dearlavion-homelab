# security.travelbesty.store on the internet (Cloudflare Tunnel)

The same tunnel (Deploy Mode = Docker Image) also serves the public store, `https://travelbesty.store`:
see [travel-besty.md](travel-besty.md#public-address-httpstravelbestystore) before the first apply.

Workflow: **Actions → homelab-cloudflare-tunnel → Run workflow → Apply / Status** (every run needs the
[Build Key](ci-setup.md#build-key))
Playbook: `ansible/playbook/tunnel.yml`, role: `ansible/roles/cloudflared/`

```
Browser ──HTTPS──► Cloudflare (DNS + certificate + optional login)
                       │  tunnel: opened OUTWARD by the connector, so no router ports
                       ▼
        devops (.103): cloudflared container ─► k3s NodePort via k8s-w1 (.101:30080) ─► security-ui pod ─► auth Service :9081
```

Nothing is opened on your router. HTTPS is Cloudflare's certificate (automatic and free).
The diagram shows Deploy Mode = Docker Image, which serves the live site.

## Moving the connector from k8s-w1 to devops
Same tunnel and same route, so the two connectors can run side by side while you switch.

1. Run **homelab-cloudflare-tunnel**: Apply, Docker Image, Devops VM.
2. Confirm the new connector registered: `ssh ubuntu@192.168.8.103 'sudo docker logs --tail 30 cloudflared'`
   shows `Registered tunnel connection`. (A passing run is not enough: the old connector also answers.)
3. Stop the old one: `ssh ubuntu@192.168.8.101 'sudo docker stop cloudflared'`.
4. Check the site in a private window, and run the workflow with Status.
   To go back: `ssh ubuntu@192.168.8.101 'sudo docker start cloudflared'`.
5. Once stable: `ssh ubuntu@192.168.8.101 'sudo docker rm cloudflared'`.

Do not run Apply with Target VM = `k8s-w1` afterwards: it would start the old connector again.
Rebuilding the `devops` VM removes the connector: run Apply again.

## Deploy Mode: Docker Image or Kube node

| Field | Choices | Default |
|---|---|---|
| Action | `None`, `Apply`, `Status` | `None` |
| Deploy Mode | `Docker Image`, `Kube node` | `Docker Image` |
| Target VM | `Devops VM`, `k8s-w1`, `k8s-w2` | `Devops VM` |
| Build Key | must equal the secret `DEARLAVION_BUILD_KEY` | |

Target VM only matters for Docker Image; with Kube node the scheduler picks the node and the field is ignored.

| | Docker Image | Kube node |
|---|---|---|
| Connector | Docker container on Target VM | 1 pod on a worker the scheduler picks, namespace `dearlavion-dev-ns` |
| Tunnel | `homelab` | `homelab-k8s` (separate) |
| Hostname | `security.travelbesty.store` | `security-k8s.travelbesty.store` (test) |
| Goes to | `192.168.8.101:30080` (UI in k3s, NodePort) | `security-ui` Service in the cluster |

- Docker Image is refused on a k3s node. Its route always points to the k3s UI through `k8s-w1:30080`,
  whatever VM runs the connector.
- Kube node needs the UI deployed with Deploy Mode = `kube` in `homelab-deploy-apps`. It never changes the live hostname.
- For Status, pick the same Deploy Mode you applied. Target VM is not used by Status.

### Before the first Kube node apply
1. **Add `security-k8s.travelbesty.store` to Cloudflare Access first** (Part 4 shows how; use this
   hostname). It is a superadmin UI. If the run finds it answering without a login it fails, but it
   is already public by then. A passing check does not prove your Access policy is right: test in a
   private window.
2. To test login, add `https://security-k8s.travelbesty.store` to `auth_service_frontend_origins`
   (comma-separated) and redeploy auth with Deploy Mode = `kube` in `homelab-deploy-apps`.

To take the test address down: remove the `homelab-k8s` tunnel and its DNS record in Cloudflare, and
on `k8s-cp` run `sudo k3s kubectl delete deployment/cloudflared secret/cloudflared-token -n dearlavion-dev-ns`.
Moving the live hostname to the cluster is not covered yet: do not just add it to the kube routes,
because a later Docker Image apply would point it back.

---

## Part 1: Cloudflare (once, in the browser)

### 1. Create an account
`https://dash.cloudflare.com/sign-up` → email + password, verify the email.

### 2. Add your domain
1. Dashboard → **Add a domain** (or **Onboard a domain**) → type `travelbesty.store` → continue.
2. Choose the **Free** plan.
3. Cloudflare scans the existing DNS records. Review them and keep what you need, then continue.
4. It shows **two nameservers**, like `xxxx.ns.cloudflare.com`. Keep this page open.

### 3. Point the domain at Cloudflare (at your registrar, where you bought it)
1. If **DNSSEC** is on at the registrar, turn it off first (it breaks the switch). You can re-enable it later from Cloudflare.
2. In the domain's **nameservers** setting, choose "custom nameservers" and replace the existing ones with the **two Cloudflare gave you**. Save.
3. Back in Cloudflare click **Check nameservers now**. It can take minutes up to a few hours. The domain
   shows **Active** (and you get an email) when it is done. Do not continue before that.

### 4. Force HTTPS
Domain → **SSL/TLS → Edge Certificates** → turn on **Always Use HTTPS**.
(The tunnel itself needs no certificate on your server. Cloudflare terminates HTTPS.)

### 5. Create the API token the pipeline uses
1. Top-right profile → **My Profile → API Tokens → Create Token → Create Custom Token**.
2. Name: `homelab-cloudflare-tunnel`.
3. Permissions (three rows):
   - **Account** · **Cloudflare Tunnel** · **Edit**
   - **Zone** · **DNS** · **Edit**
   - **Zone** · **Zone** · **Read**
4. Account Resources: **Include → your account**. Zone Resources: **Include → Specific zone → travelbesty.store**.
5. **Continue → Create Token** and **copy it now**: it is shown once.

---

## Part 2: GitHub (once)

Homelab repo → **Settings → Secrets and variables → Actions → Secrets → New repository secret**
- Name: `CLOUDFLARE_API_TOKEN` (exactly), Secret: the token from step 5.

The other secrets and variables (`GHCR_TOKEN`, `GHCR_USER`, `AUTH_*`, `NET_PREFIX`) are already in place from the auth deploys.

---

## Part 3: Deploy, in this order

Commit and push the homelab changes to `dev` first. Then run, one after the other:

1. **homelab-deploy-apps → `service` = `authentication-service`**: switches the session cookie to HTTPS-only (`SESSION_COOKIE_SECURE=true`),
   adds the UI's `https://` origin, and keeps the `security` tenant.
2. **homelab-deploy-apps → `ui` = `security-ui`**: installs the hardened nginx config (see below).
3. **homelab-cloudflare-tunnel → Apply**: creates the tunnel `homelab`, its route
   `security.travelbesty.store → http://192.168.8.101:30080`, the DNS record (CNAME, proxied), starts the
   `cloudflared` container on `devops` (default), then checks the tunnel is healthy and the public URL answers.

First run of any workflow also builds the toolbox image (a new collection was added), which takes a few minutes.

Open **https://security.travelbesty.store**. Run **homelab-cloudflare-tunnel → Status** any time to re-check.

---

## Part 4: Lock it down (do this before sharing the URL)

This is a **superadmin** UI on the open internet.

1. **Put a login in front (Cloudflare Access, free for small teams).**
   1. `https://one.dash.cloudflare.com` → first time: pick a team name and the **Free** plan (it may ask for a payment method; the plan costs $0).
   2. **Access → Applications → Add an application → Self-hosted**.
   3. Name `security-ui`, Domain `security.travelbesty.store`.
   4. Add a policy: **Action: Allow**, **Include → Emails → your email**. Login method **One-time PIN** (default).
   5. Save. Visitors now must enter an emailed code before the page even loads.
2. **Change the Mongo password.** The `admin` user's password was pasted in chat. Atlas → Database Access → edit → new strong password → update the `AUTH_MONGODB_URI` secret → redeploy the auth service.
3. **Use a strong `AUTH_JWT_SECRET`** (not the default in the public source) and set `AUTH_PROVISION_SECRET`.
4. **Create the first SUPERADMIN** in the `security` tenant (see the auth service README), or you cannot log in.

What the pipeline already does for you:
- nginx exposes only `session/login`, `session/refresh`, `session/logout` of the auth API. Register,
  password reset and the rest return 404 from outside.
- Login attempts are rate limited per visitor (about 10 per minute).
- The refresh cookie is `Secure`, `HttpOnly`, `SameSite=Strict`.

---

## Adding another UI later
Add a line to `cloudflared_routes` in `roles/cloudflared/defaults/main.yml`:
```yaml
  - hostname: other.travelbesty.store
    service: "http://{{ cloudflared_net_prefix }}.101:8081"
```
Run **homelab-cloudflare-tunnel → Apply**. The DNS record and route are created for you.

---

## Troubleshooting

| You see | Cause and fix |
|---|---|
| `zone ... is 'pending'` in the run | Nameservers not switched yet. Finish Part 1 step 3 and wait for **Active**. |
| `401`/`403` from the Cloudflare API in the run | Token missing a permission or scoped to the wrong zone. Recreate it as in Part 1 step 5. |
| Browser: **Error 1033** | The tunnel is not connected. On the connector VM (`devops`): `sudo docker logs --tail 30 cloudflared`. |
| Browser: **502 Bad gateway** | The UI is down or the route points to the wrong address. On `devops`: `curl -I http://192.168.8.101:30080`. On `k8s-cp`: `sudo k3s kubectl get pods,svc -n dearlavion-dev-ns`. |
| Browser: **404** from Cloudflare | The hostname is not in `cloudflared_routes`. Add it and apply again. |
| Page loads but login loops or fails | Auth service not redeployed with the secure cookie, or `security` missing in `CUSTOMERS`. Redeploy the auth service. |
| "Unknown customer" | `security` is not in `auth_service_customers`. |
| **429** / `503` on login | The rate limit. Wait a minute. |
| Works on the LAN `http://192.168.8.101:30080` but cannot log in | Expected: Secure cookies are not kept over plain HTTP. Use the `https://` name. |

Commands (the UI is on `k8s-w1`: `ssh ubuntu@192.168.8.101`; cloudflared is on `devops`: `ssh ubuntu@192.168.8.103`):
```bash
# on devops
sudo docker ps
sudo docker logs --tail 30 cloudflared
# on k8s-w1
sudo docker ps
sudo docker logs --tail 30 security-ui
```
