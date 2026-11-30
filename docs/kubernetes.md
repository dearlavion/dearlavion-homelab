# Kubernetes (k3s) on the homelab

Workflow: **Actions → homelab-kubernetes → Run workflow → `install` / `status` / `restart` / `delete`**
Playbook: `ansible/playbook/kubernetes.yml`, role: `ansible/roles/k3s/`

Every choice starts at `none` (GitHub cannot hide fields), so fill in only what your action uses.

| `action` | Fill in | Leave at `none` / empty |
|---|---|---|
| `install` | `workers` (and `prepare_node` + `confirm`, only to remove Docker) | `target` |
| `status` | `workers` (`none` checks the control plane only) | the rest |
| `restart` | `target`, `confirm` = `restart` | `prepare_node` (`workers` is ignored) |
| `delete` | `target`, `confirm` = `delete` | `prepare_node` (`workers` is ignored) |

Choices: `workers` = `k8s-w1`, `k8s-w2`, `all` · `target` = `k8s-w1`, `k8s-w2`, `all-workers`,
`k8s-cp`, `all` · `controller` is always `k8s-cp`. A run with `action` = `none`, or `install` with no
worker, stops with an `ERROR:` before any VM is contacted.

**To add k8s-w1:** `action` = `install`, `workers` = `k8s-w1`. If it ran Docker, read
"Adding a worker that ran Docker" below first.

`install` sets up the controller (if needed) and the selected workers. It never removes a worker
that you did not select. `status` checks that the controller and the selected workers are `Ready`,
and fails if any node is `NotReady`.

k3s = Kubernetes as one small binary (about half the memory of kubeadm), which suits the 3-3.5 GB VMs.
It ships with containerd, flannel networking, CoreDNS, Traefik (ingress), and metrics-server.

## Roadmap

| Step | What |
|---|---|
| 1 | Install k3s: server on **k8s-cp (100)**, agent on **k8s-w2 (102)** |
| 2 | Use the cluster from your Mac with `kubectl` |
| 3 | Deploy the auth service to the cluster (manifests) |
| 4 | Switch traffic, then remove the Docker containers from **k8s-w1** |
| 5 | Run `install` with workers = `k8s-w1` (or `all`): k8s-w1 joins |

k8s-w1 is left out at first because it runs the auth containers in Docker, and Docker's firewall
rules can break pod networking. Move the services off it before joining it. Without `prepare_node`, `install`
stops for a worker that has not joined yet and is running Docker containers (stopped containers are not detected).

## Adding a worker that ran Docker (`prepare_node=remove-docker`)
Run `install` with the worker (for example `k8s-w1`), `prepare_node` = `remove-docker`, and type
`remove-docker` in `confirm`.

**Warning:** this **stops every running container** on that VM, so its apps go **offline**. Move them
elsewhere, switch traffic and verify first. Back up anything you need, including data inside
containers. The VM **reboots**, so make sure nothing else on it is needed meanwhile.

For each selected worker **without** the k3s agent, it:
1. fails, removing nothing, if Docker cannot be queried;
2. lists containers, images and volumes in the run log;
3. stops running containers, then removes all containers and unused images;
4. disables Docker and its socket, and uninstalls the packages (not purged: `/var/lib/docker`,
   including volumes, stays on disk);
5. reboots, then joins the worker as usual and checks that it is `Ready`.

Workers that already have the agent, and the control plane, are not prepared. If a run fails part
way, fix the cause and run it again with the same fields. Removed containers and images are not restored.

Afterwards run `status` with `workers=all`, and test traffic between pods on different workers:
`Ready` does not prove pod networking works. Docker-mode (`normal`) deploys to that VM are then blocked.

## Restart and delete
Both only run when `confirm` is exactly the chosen action (lowercase, no spaces). Otherwise the run
fails before any VM is contacted. `install` and `status` ignore the field.

With `all-workers` and `all`, workers that never joined are skipped. Workers are handled one at a
time (except when deleting `all`), and a failure stops the run.

- **restart** restarts the k3s service, not the VM, control plane first.
- **delete a worker** drains it, uninstalls k3s and removes its node entry. It is **not**
  reinstalled; the VM stays. Data stored on that node by k3s (including `local-path` volumes) is
  **lost**. The scheduler places the apps' replacement pods on another worker if one has room;
  otherwise they stay `Pending`. If the drain fails,
  k3s is not removed. The final check covers the control plane, and fails if any node is `NotReady`.
- **delete `all`** uninstalls the joined workers, then the control plane: the **cluster is gone**,
  with its apps, secrets, volumes and settings, and old kubeconfig copies stop working. Back up
  first. `k8s-cp` cannot be deleted alone. No cluster check runs afterwards.
- If the public site runs through the cluster, deleting its node or the cluster takes it offline.
- To add a worker again, run `install` with it in `workers`. After `delete all`, `install` creates a
  new, empty cluster; deploy your apps again.
- Deleting does not reboot the VM. Reboot it before using it for Docker.
- The `workers` dropdown is ignored by restart and delete.

## Errors when something is not running
Failures start with `ERROR:` and name the VM: it cannot be reached over SSH, k3s is not installed,
the service is not running, or a node is not Ready. Search the failed workflow step for `ERROR:`.
A stopped service does not block `restart` or `install`, which can start it.

## Step 1: install
1. Make sure VMs 100 and 102 are running and `ssh ubuntu@192.168.8.100` works from vm-runner.
2. Run **homelab-kubernetes** with `action` = `install` and `workers` = `k8s-w2`. It installs the server, waits until it is Ready, reads the
   join token (never printed), installs the agent, then shows the nodes and system pods.
3. Run **status** any time to see them again. Expect `k8s-cp` and `k8s-w2` both `Ready`.

Re-running `install` is safe: finished steps are skipped.

## Step 2: kubectl from your Mac
```bash
brew install kubectl
```
```bash
mkdir -p ~/.kube && ssh ubuntu@192.168.8.100 'sudo cat /etc/rancher/k3s/k3s.yaml' | sed 's#127.0.0.1#192.168.8.100#' > ~/.kube/homelab.yaml && chmod 600 ~/.kube/homelab.yaml
```
```bash
export KUBECONFIG=~/.kube/homelab.yaml && kubectl get nodes -o wide
```
The kubeconfig is admin access to the cluster: keep it private, never commit it. Away from
home, `192.168.8.100` is reachable only through Tailscale with the subnet route.

Try: `kubectl get pods -A`, `kubectl top nodes`, `kubectl create deployment hello --image=nginx`.
Remove the test with `kubectl delete deployment hello`.

## Notes
- Version: pinned with `k3s_version` in `roles/k3s/defaults/main.yml` (it takes precedence over
  `k3s_channel`). Changing it does not upgrade nodes that are already installed.
- The built-in ingress (Traefik) uses ports 80 and 443 on the nodes. Add `--disable traefik` through
  `k3s_server_extra_args` if you prefer another one.
- Uninstall (by hand): `sudo /usr/local/bin/k3s-uninstall.sh` on the server,
  `sudo /usr/local/bin/k3s-agent-uninstall.sh` on an agent.
- The control plane (3 GB) is not tainted to stay free of workloads by default. Fine for a homelab.
