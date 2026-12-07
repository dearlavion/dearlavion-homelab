# Kubernetes (k3s) on the homelab

Workflow: **Actions → homelab-kubernetes → Run workflow → Install / Status / Restart / Delete**
Playbook: `ansible/playbook/kubernetes.yml`, role: `ansible/roles/k3s/`

Every run needs the **Build Key** ([ci-setup.md](ci-setup.md#build-key)). The other fields start at
`None`, so pick only what your action uses.

| Action | Does, on each selected node | Control plane | Worker node |
|---|---|---|---|
| **Install** | **clean install**: stops and removes any k3s, stops all Docker containers, removes Docker, reboots, installs k3s | `k8s-cp` reinstalls the cluster | `k8s-w1`, `k8s-w2` or `All` |
| **Status** | shows the nodes and system pods; fails if a node is `NotReady` | always checked | optional |
| **Restart** | restarts the k3s service (not the VM) | optional | optional |
| **Delete** | stops and removes k3s **and Docker**, reboots | only with Worker node = `All` | optional |

Install, Restart and Delete need at least one node. A run with `Action` = `None` or no node stops with an
`ERROR:` before any VM is contacted.

**To add k8s-w1:** Install with Worker node = `k8s-w1`. If it ran Docker, read
"Install and Delete remove Docker" below first.

Order: control plane first, then workers one at a time. Workers you did not select are never touched.
Installing only workers needs a running control plane; each worker is drained first so its pods move
to the other one.

k3s = Kubernetes as one small binary (about half the memory of kubeadm), which suits the 3-3.5 GB VMs.
It ships with containerd, flannel networking, CoreDNS, Traefik (ingress), and metrics-server.

## Roadmap

| Step | What |
|---|---|
| 1 | Install k3s: server on **k8s-cp (100)**, agent on **k8s-w2 (102)** |
| 2 | Use the cluster from your Mac with `kubectl` |
| 3 | Deploy the auth service to the cluster (manifests) |
| 4 | Switch traffic, then remove the Docker containers from **k8s-w1** |
| 5 | Run Install with Worker node = `k8s-w1` (or `All`): k8s-w1 joins |

k8s-w1 is left out at first because it runs the auth containers in Docker, and Docker's firewall
rules can break pod networking. Move the services off it before installing it.

## Install and Delete remove Docker
**Warning:** both **stop every running container** on the node, so its apps go **offline**, and the VM
**reboots**. Move apps elsewhere, switch traffic and verify first. Back up anything you need, including
data inside containers.

On each selected node, in this order:
1. Install: stop and remove k3s if it is there (a worker is drained first; reinstalling the control
   plane deletes the cluster). Delete: the same removal.
2. Fail, removing nothing more, if Docker cannot be queried.
3. List containers, images and volumes in the run log.
4. Stop running containers, remove all containers and unused images.
5. Disable Docker and its socket, uninstall the packages (not purged: `/var/lib/docker`, including
   volumes, stays on disk).
6. Reboot. Install then installs k3s and waits until the node is `Ready`.

If a run fails part way, fix the cause and run it again with the same fields. Removed containers and
images are not restored.

Afterwards run Status with Worker node = `All`, and test traffic between pods on different workers:
`Ready` does not prove pod networking works. Docker-mode (`normal`) deploys to that VM are then blocked.

## Restart and delete
With Worker node = `All`, workers that never joined are skipped. Workers are handled one at a time
(except when deleting everything), and a failure stops the run.

- **Restart** restarts the k3s service, not the VM, control plane first.
- **Delete a worker** drains it, uninstalls k3s, removes its node entry, then removes Docker and
  reboots. The VM stays. Data stored on that node by k3s (including `local-path` volumes) is **lost**.
  The scheduler places the replacement pods on another worker if one has room; otherwise they stay
  `Pending`. If the drain fails, k3s is not removed.
- **Delete with the control plane** (Worker node must be `All`) uninstalls the joined workers, then the
  control plane: the **cluster is gone**, with its apps, secrets, volumes and settings, and old
  kubeconfig copies stop working. Back up first. No cluster check runs afterwards.
- If the public site runs through the cluster, deleting its node or the cluster takes it offline.
- To add a node again, run Install with it selected. After deleting everything, Install with the
  control plane and `All` creates a new, empty cluster; deploy your apps again.
- **Install with the control plane only** leaves the workers pointing at the old cluster: run Install
  for them as well (the run warns about it).

## Errors when something is not running
Failures start with `ERROR:` and name the VM: it cannot be reached over SSH, k3s is not installed,
the service is not running, or a node is not Ready. Search the failed workflow step for `ERROR:`.
A stopped service does not block Restart or Install, which can start it.

## Step 1: install
1. Make sure VMs 100 and 102 are running and `ssh ubuntu@192.168.8.100` works from vm-runner.
2. Run **homelab-kubernetes** with Action = `Install`, Control plane = `k8s-cp` and Worker node = `k8s-w2`. It installs the server, waits until it is Ready, reads the
   join token (never printed), installs the agent, then shows the nodes and system pods.
3. Run **Status** any time to see them again. Expect `k8s-cp` and `k8s-w2` both `Ready`.

Re-running Install **starts from scratch**: it reinstalls the selected nodes (it does not skip finished steps).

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
