# Cleanup (one VM at a time)

Workflow: **Actions → homelab-cleanup → Run workflow**, pick `target` and `vm`, type `reset` in `confirm`.

| `target` | What it does | Script |
|---|---|---|
| `docker-images` | Removes all Docker containers and images (below) | `ci/docker-cleanup.sh` |

Anything other than exactly `reset` fails the run before any VM is contacted.

## docker-images

On the selected VM it stops and removes **all** Docker containers (running or not),
then removes **all** images. Volumes, networks and files on disk (such as the
security UI's `nginx.conf`) are kept. k3s uses its own containerd, so pods are not
touched. If Docker isn't installed, the run succeeds and does nothing.

| `vm` | How it is reached |
|---|---|
| `k8s-cp`, `k8s-w1`, `k8s-w2`, `devops` | SSH as `ubuntu` to `NET_PREFIX` + VM ID (.100-.103) |
| `vm-runner` | Runs directly on the runner; removes the toolbox image too (the next deploy pulls it again) |

The workflow doesn't use the toolbox image, because on
`vm-runner` it would be stopping its own container. The log lists containers,
images and disk use before and after.

### Getting k8s-w1 back

`k8s-w1` runs the live services, so cleaning it **takes them offline** until they
are deployed again, in this order:

| Container | Redeploy with |
|---|---|
| `auth-service` | `homelab-deploy-apps` → `service` = `authentication-service` |
| `security-ui` | `homelab-deploy-apps` → `ui` = `security-ui` (needs auth-service up) |
| `cloudflared` | `homelab-cloudflare-tunnel` → `apply` (public URLs are down until then) |

The images are pulled from the registry again, so the tags you deploy must still be there.

## Adding a target

For example, a Kubernetes node cleanup:

1. Write its script under `ci/`. It must run on the VM with only `bash` available as a
   given: it runs as root over SSH on VMs 100-103, and as the runner user (not root) on `vm-runner`.
2. In `homelab-cleanup.yml`, add the option to `target` and a line to `case "$TARGET"`.
   If it only makes sense on some VMs, reject the others there.
3. Describe it here.
