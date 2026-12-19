# CI/CD: run a workflow → the homelab is updated

Workflows in `.github/workflows/` (all manual: **Actions → pick one → Run workflow**):

| File | Deploys | Dropdown |
|---|---|---|
| `homelab-deploy-infra.yml` | Proxmox host, template, VMs. | `setup_host`, `create_vms`, `template_action`, `build_key` |
| `homelab-deploy-apps.yml` | Backend services and UIs, as a package or separately; builds missing images, then shows what is deployed (see [deploy.md](deploy.md)) | `package`, `ui`, `service`, `source_ref`, `deploy_mode`, `vm_target` |
| `homelab-cloudflare-tunnel.yml` | DNS + HTTPS for the UIs (Cloudflare Tunnel, see `docs/tunnel.md`) | `action` (apply, status) |
| `homelab-kubernetes.yml` | k3s cluster (see `docs/kubernetes.md`) | `action`, `control_plane`, `workers`, `build_key` |
| `homelab-cleanup.yml` | Deploys nothing: cleans up one VM (see `docs/cleanup.md`) | `target` (docker-images), `vm` (k8s-cp, k8s-w1, k8s-w2, devops, vm-runner) |

**Toolbox image** (Ansible + Terraform): built by the reusable workflow
`build-toolbox.yml`, which every workflow above except `homelab-cleanup` calls (you don't run it yourself).
It is tagged by a hash of `toolbox/` and built **only if that tag is not in GHCR
yet** (first run, after `toolbox/` changed, or if the image was deleted).

## Building service images

`homelab-deploy-apps` takes the commit of `source_ref` (default `dev`) in each chosen app repo. If the
registry has no image for it, a GitHub-hosted job builds its `Dockerfile` and pushes `:<commit>`
(Travel Besty UI with `BUILD_CONFIG=homelab`), and only then deploys. If a build fails, nothing is
deployed. "Service repo" below includes the UI repos.

An app repo's own **Homelab DEV** workflow builds the image first, then starts `homelab-deploy-apps` for
that commit, so nothing is built twice.

One-time setup:

1. Homelab repo secret `SOURCE_REPO_TOKEN`, a fine-grained token for
   `dearlavion-spring-authentication-service`, `dearlavion-spring-store-engine-service`,
   `dearlavion-spring-notification-service`,
   `dearlavion-security-ui` and `dearlavion-travel-besty-ui` with **Contents: Read-only** (needed if the
   repos are private; without it the checkout fails with "Repository not found").
   If the secret is not set, `DEARLAVION_PAT` is used; it must be able to read the private repos
   (`dearlavion-spring-dearcreative-service`, `dearlavion-dearcreative-ui`).
   The build number shown next to each commit ([deploy.md](deploy.md#build-numbers)) is posted with
   the secret **`DEARLAVION_PAT`** (the token your old `dev.yml` workflows use; add the same value to
   this repo, or make it an organization secret). It needs the classic `repo` scope, or fine-grained
   **Commit statuses: Read and write** on the four app repos. `SOURCE_REPO_TOKEN` is used instead if
   `DEARLAVION_PAT` is missing. Without either, a warning is printed and the deploy is unaffected.
2. For each image package that **already exists** (GitHub → Packages → the package → **Package
   settings → Manage Actions access**): add `dearlavion-homelab` with the **Write** role. Without it
   the push is refused (`403` / `permission_denied`).
3. A package first created by this workflow belongs to the homelab repo. For that service's
   **Homelab DEV** to push too, add the service repo there with **Write**. Also check that
   `GHCR_TOKEN`'s account can read the package.

All workflows share one `concurrency` group (`homelab-deploy`), so only one runs at a time.
To add a service or UI, see [deploy.md](deploy.md#add-an-app).

| Machine | IP | Role |
|---|---|---|
| Proxmox host `pve` | 192.168.8.50 | Managed by the pipeline (Ansible + Terraform API) |
| **vm-runner (VM 104)** | 192.168.8.104 | Runs the GitHub runner; created **by hand**, not in Terraform |
| Router | 192.168.8.1 | Gateway + DNS |

## Why a self-hosted runner (unlike dearlavion-projects)

`dearlavion-projects` runs Ansible on a **GitHub-hosted** runner and SSHes to
the VPS, which works because the VPS has a **public IP**. Proxmox is on a
**private LAN IP** behind your router, so GitHub's machines can't reach it.
The runner on vm-runner connects **out** to GitHub (HTTPS, long polling) and
picks up jobs. No port forwarding, nothing exposed to the internet.

## Why VM 104 and not VM 103 or the Proxmox host

- **Not VM 103 (devops):** Terraform manages 100-103. A run that replaces 103
  would delete the runner in the middle of its own job.
- **Not the Proxmox host:** keeps Docker and the runner off the hypervisor.

```
Actions → pick a workflow → Run workflow
   │
   ├─ Job 1  build-toolbox   (calls build-toolbox.yml; GitHub-hosted, ubuntu-latest)
   │          toolbox/Dockerfile → ghcr.io/dearlavion/dearlavion-homelab-toolbox:<hash of toolbox/>
   │          (built only if that tag is missing)
   │
   └─ Job 2  deploy          (self-hosted runner on vm-runner, label "proxmox-deploy")
              docker pull ghcr.io/dearlavion/dearlavion-homelab-toolbox:<hash>
              docker run … bash ci/run.sh
                 ansible-playbook playbook/<name>.yml

For homelab-deploy-infra, <name> is infra:
   roles/infra: host.yml → template.yml → api_token.yml → vms.yml
   (Setup Host: host.yml, template, token; Create VMs: check_host.yml → terraform plan → safety check → apply)
```

Persistent data on vm-runner: `/var/lib/homelab-state/`
(`terraform.tfstate` + `pve-token.auto.tfvars`). **Back up VM 104.**

---

## One-time setup

Prerequisite: VM 104 `vm-runner` exists (1 vCPU, 1 GB RAM, 15G on `local`,
IP 192.168.8.104) and you can `ssh ubuntu@192.168.8.104`.

All commands below run **on vm-runner** unless marked otherwise.

### 1. Swap file (1 GB RAM is tight while pulling images)

```bash
sudo fallocate -l 1G /swapfile && sudo chmod 600 /swapfile
sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
echo 'vm.swappiness=10' | sudo tee /etc/sysctl.d/99-swappiness.conf
sudo sysctl --system >/dev/null
```

### 2. Docker + a dedicated runner user

The workflows run `docker` commands on this VM.

```bash
sudo apt update && sudo apt install -y docker.io
sudo useradd -m -s /bin/bash github-runner

# lets the runner use Docker without sudo
sudo usermod -aG docker github-runner
```

Membership in the `docker` group is root-equivalent on this VM, so only run
trusted workflows on this runner. If the runner service is already installed,
restart it after changing groups.

### 3. State folder + SSH key

```bash
sudo mkdir -p /var/lib/homelab-state
sudo chown github-runner: /var/lib/homelab-state
sudo chmod 700 /var/lib/homelab-state

sudo -u github-runner mkdir -p -m 700 /home/github-runner/.ssh
sudo -u github-runner ssh-keygen -t ed25519 -N "" -f /home/github-runner/.ssh/id_ed25519
sudo cat /home/github-runner/.ssh/id_ed25519.pub     # copy this line
```

**On the Proxmox host** (`pve → Shell` in the web UI), allow that key to log
in as root (Ansible needs root on the host):

```bash
echo 'ssh-ed25519 AAAA...paste...the...line... github-runner@vm-runner' >> /root/.ssh/authorized_keys
```

Back **on vm-runner**, test it:

```bash
sudo -u github-runner ssh -o StrictHostKeyChecking=accept-new root@192.168.8.50 pveversion
```

This same key is also put into VMs 100-103 by Terraform, so the runner can
reach them too.

### 4. Install the GitHub runner

On GitHub: **repo → Settings → Actions → Runners → New self-hosted runner →
Linux / x64**. Copy the *Download* commands and the *token* from that page.

```bash
sudo -iu github-runner
mkdir actions-runner && cd actions-runner
# paste the "curl -o actions-runner-linux-x64-…tar.gz" and "tar xzf" lines here

./config.sh --url https://github.com/dearlavion/dearlavion-homelab \
  --token <TOKEN_FROM_PAGE> --name vm-runner --labels proxmox-deploy --unattended
exit
```

Install it as a service:

```bash
cd /home/github-runner/actions-runner
sudo ./svc.sh install github-runner
sudo ./svc.sh start
sudo ./svc.sh status
```

The runner should now show **Idle** on the Runners page, with the label
`proxmox-deploy`. Jobs stay queued without it. For an existing runner, add the
label on that page (click the runner); no need to register it again.

Quick test that Docker works for the runner:

```bash
sudo -iu github-runner docker run --rm alpine echo ok
```

---

## Repository variables

GitHub: **repo → Settings → Secrets and variables → Actions → Variables**
(or with `gh variable set NAME -b VALUE`):

| Variable | Value | Used for |
|---|---|---|
| `PVE_HOST` | `192.168.8.50` | Ansible → Proxmox host |
| `PVE_ENDPOINT` | `https://192.168.8.50:8006/` | Terraform API |
| `PVE_NODE` | `pve` | Node name (optional, default `pve`) |
| `NET_PREFIX` | `192.168.8` | VM IPs = prefix + VM ID (.100-.103) |
| `GATEWAY` | `192.168.8.1` | VM gateway + DNS |
| `VM_EXTRA_SSH_KEY` | contents of your Mac's `~/.ssh/id_ed25519.pub` | So you can SSH to the VMs from your Mac |

```bash
gh variable set PVE_HOST     -b 192.168.8.50               -R dearlavion/dearlavion-homelab
gh variable set PVE_ENDPOINT -b https://192.168.8.50:8006/ -R dearlavion/dearlavion-homelab
gh variable set PVE_NODE     -b pve                        -R dearlavion/dearlavion-homelab
gh variable set NET_PREFIX   -b 192.168.8                  -R dearlavion/dearlavion-homelab
gh variable set GATEWAY      -b 192.168.8.1                -R dearlavion/dearlavion-homelab
gh variable set VM_EXTRA_SSH_KEY -b "$(cat ~/.ssh/id_ed25519.pub)" -R dearlavion/dearlavion-homelab
```

Infra needs no secrets: the Proxmox API token is created by the `infra` role
and kept in `/var/lib/homelab-state` on vm-runner. Deploying services does need
secrets; see [auth-service.md](auth-service.md).

---

## Using it

All workflows are started by hand; pushing does not run them.

**Actions → homelab-deploy-infra → Run workflow**, pick the branch (usually
`dev`) and the options. GitHub only offers **Run workflow** once the workflow
file is also on the default branch (`main`), so merge new workflows there first.

| Option | Default | Effect |
|---|---|---|
| Setup Host | off | Proxmox repos, storage and swap settings, the template **if it is missing**, and the Terraform API token |
| Create VMs | `None` | `All (4 VMs)` or one of `VM1 (k8s-cp)`, `VM2 (k8s-w1)`, `VM3 (k8s-w2)`, `VM4 (devops)`: **deletes and recreates** the selection (a missing VM is just created) |
| Template Action | `None` | `Create`: delete the template if there is one and build it again. `Delete`: remove it |
| Build Key | | must equal the secret `DEARLAVION_BUILD_KEY`, or nothing runs |

One run does them in this order: host setup, template, VMs. `Delete` cannot be combined with the
others.

**Create VMs** first checks that host setup is complete (repos, storage content types, swap setting,
cloud-init snippet, template, API token) and stops with the list of what is missing. Turn on
**Setup Host** to fix it, in the same run if you like.

### Build key

The infrastructure, Kubernetes, tunnel and app deploy workflows need the same key. The app repos' **Homelab DEV** workflows pass it too, so add the same secret to each app repo. Add the repository secret **`DEARLAVION_BUILD_KEY`** (repo → Settings → Secrets and variables →
Actions). Use a long random value used nowhere else. GitHub has no password field for workflow
inputs: the value is masked in the log, but it is stored with the run. It guards against accidental
runs, not against someone who can already push to this repo. **Re-run jobs** on an earlier run
reuses its key and choices, so it rebuilds again.

### Deleting VMs

A VM you select is deleted with its disk: `k8s-cp` holds the cluster's data. A run that would also
delete a VM you did not select stops before applying.

### Already ran Terraform from your Mac?

CI uses its own state on vm-runner. Either delete VMs 100-103 first, or copy
your Mac's state over once:

```bash
scp terraform/terraform.tfstate ubuntu@192.168.8.104:/tmp/
ssh ubuntu@192.168.8.104 'sudo mv /tmp/terraform.tfstate /var/lib/homelab-state/ && sudo chown github-runner: /var/lib/homelab-state/terraform.tfstate'
```

### Security notes

- The workflows run only when started by hand, never on pushes or pull
  requests. Don't add a `pull_request` trigger to a `deploy` job.
- The runner's SSH key can log in to Proxmox as root. Protect the `dev`
  and `main` branches (Settings → Branches) so only you can push to them.
- Turn on **Protection** for VM 104 in Proxmox (Options → Protection) so it
  can't be deleted by accident.
