#!/usr/bin/env bash
# homelab-release, modes plan and deploy. Runs INSIDE the toolbox container on vm-runner
# (same mounts as ci/run.sh). Needs RELEASE and MODE; the app secrets for mode=deploy.
set -euo pipefail

RELEASE="${RELEASE:?}"
MODE="${MODE:-plan}"
case "$MODE" in plan|deploy) ;; *) echo "Unknown MODE '$MODE'" >&2; exit 1 ;; esac
if [ "$MODE" = deploy ] && [ "${CONFIRM:-}" != deploy ]; then
  echo "ERROR: type 'deploy' in the confirm field to deploy. Nothing was changed." >&2
  exit 1
fi
HERE="$(cd "$(dirname "$0")" && pwd)"

# Hand files back to the runner user on exit (see ci/run.sh)
trap 'chown -R "${HOST_UID:-0}:${HOST_GID:-0}" /work /state 2>/dev/null || true' EXIT

# SSH key, for reading what the cluster runs
mkdir -p ~/.ssh && chmod 700 ~/.ssh
cp /ssh-ro/id_ed25519 /ssh-ro/id_ed25519.pub ~/.ssh/
chmod 600 ~/.ssh/id_ed25519

# Preview. Also the preflight: every image must exist before anything is deployed.
steps_file="$(mktemp)"
extra=()
if [ "${REDEPLOY_UNCHANGED:-false}" = true ]; then extra+=(--redeploy-unchanged); fi
python3 "$HERE/release.py" plan --release "$RELEASE" --steps-file "$steps_file" ${extra[@]+"${extra[@]}"}

if [ "$MODE" = plan ]; then
  echo "Plan only: nothing was deployed."
  exit 0
fi

# Deploy in plan order. Each playbook waits for the rollout (and health, for the services),
# so the next step starts only after this one is up.
steps=()
while IFS= read -r line; do steps+=("$line"); done < "$steps_file"
done_list=()
for step in ${steps[@]+"${steps[@]}"}; do
  read -r component playbook version <<< "$step"
  echo
  echo "=============== $component -> ${version:0:7} ==============="
  service="" app=""
  if [ "$playbook" = services ]; then service="$component"; else app="$component"; fi
  if ! PLAYBOOK="$playbook" SERVICE="$service" APP="$app" IMAGE_TAG="$version" \
       DEPLOY_MODE=kube VM_TARGET=auto bash "$HERE/run.sh" < /dev/null; then
    echo >&2
    echo "ERROR: $component failed. Later steps were NOT run." >&2
    echo "Deployed before it (still running the new version): ${done_list[*]:-none}" >&2
    echo "To roll back, revert the versions in release/ and run deploy again." >&2
    exit 1
  fi
  done_list+=("$component")
done
echo
echo "Release '$RELEASE' finished. Deployed: ${done_list[*]:-nothing to change}"
