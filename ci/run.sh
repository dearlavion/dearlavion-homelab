#!/usr/bin/env bash
# Runs INSIDE the toolbox container on vm-runner (VM 104), started by the workflow.
#   /work   = repo checkout
#   /state  = persistent folder on vm-runner (Terraform state + API token)
#   /ssh-ro = the runner user's ~/.ssh (read-only)
set -euo pipefail

# Which playbook: infra (default) | services | frontend | kubernetes | tunnel. Set by the workflow.
PLAYBOOK="${PLAYBOOK:-infra}"
case "$PLAYBOOK" in infra|services|frontend|kubernetes|tunnel) ;; *) echo "Unknown PLAYBOOK '$PLAYBOOK'" >&2; exit 1 ;; esac
if [ "$PLAYBOOK" = infra ]; then
  : "${PVE_HOST:?set repo variable PVE_HOST}"   # read by inventory/group_vars/proxmox.yml
fi
SETUP_HOST="${SETUP_HOST:-false}"            # infra playbook
CREATE_VMS="${CREATE_VMS:-none}"             # infra playbook
TEMPLATE_ACTION="${TEMPLATE_ACTION:-none}"   # infra playbook
TARGET=""
SERVICE="${SERVICE:-}"          # services playbook
APP="${APP:-}"                  # frontend playbook
VM_TARGET="${VM_TARGET:-}"      # services, frontend and tunnel playbooks
DEPLOY_MODE="${DEPLOY_MODE:-}"  # services, frontend and tunnel playbooks
ACTION="${ACTION:-}"            # kubernetes and tunnel playbooks
CONTROLLER="${CONTROLLER:-}"    # kubernetes playbook
WORKERS="${WORKERS:-}"          # kubernetes playbook
CONFIRM="${CONFIRM:-}"          # kubernetes playbook (restart, delete, remove-docker)
PREPARE_NODE="${PREPARE_NODE:-}"  # kubernetes playbook (install)
IMAGE_TAG="${IMAGE_TAG:-}"        # services and frontend playbooks (set by ci/release.sh)
# kubernetes restart/delete sends its target in K3S_TARGET
if [ "$PLAYBOOK" = kubernetes ]; then TARGET="${K3S_TARGET:-}"; fi

# Docker runs as real root: hand files back to the runner user on exit,
# otherwise the next actions/checkout cannot clean the workspace.
trap 'chown -R "${HOST_UID:-0}:${HOST_GID:-0}" /work /state 2>/dev/null || true' EXIT

# SSH key (copied so ssh can write known_hosts)
mkdir -p ~/.ssh && chmod 700 ~/.ssh
cp /ssh-ro/id_ed25519 /ssh-ro/id_ed25519.pub ~/.ssh/
chmod 600 ~/.ssh/id_ed25519

# All settings as one JSON blob (safe for values with spaces, like SSH keys)
EXTRA_VARS=$(jq -nc \
  --arg target "$TARGET" \
  --arg service "$SERVICE" \
  --arg app "$APP" \
  --arg vm_target "$VM_TARGET" \
  --arg deploy_mode "$DEPLOY_MODE" \
  --arg operation "$ACTION" \
  --arg controller "$CONTROLLER" \
  --arg workers "$WORKERS" \
  --arg confirm "$CONFIRM" \
  --arg prepare_node "$PREPARE_NODE" \
  --arg image_tag "$IMAGE_TAG" \
  --arg key "${VM_EXTRA_SSH_KEY:-}" \
  --argjson setup_host "$SETUP_HOST" \
  --arg create_vms "$CREATE_VMS" \
  --arg template_action "$TEMPLATE_ACTION" \
  '{
     target: $target,
     service: $service,
     app: $app,
     vm_target: $vm_target,
     deploy_mode: $deploy_mode,
     operation: $operation,
     controller: $controller,
     workers: $workers,
     confirm: $confirm,
     prepare_node: $prepare_node,
     image_tag: $image_tag,
     infra_tf_state_path: "/state/terraform.tfstate",
     infra_tf_token_file: "/state/pve-token.auto.tfvars",
     setup_host: $setup_host,
     create_vms: $create_vms,
     template_action: $template_action,
     infra_extra_ssh_key: $key
   }')

cd /work/ansible
ansible-playbook "playbook/${PLAYBOOK}.yml" -e "$EXTRA_VARS"
