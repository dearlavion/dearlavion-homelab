#!/usr/bin/env bash
# homelab-release, deploy step. Runs INSIDE the toolbox container on vm-runner
# (same mounts as ci/run.sh). Needs RELEASE, RESOLVED (from release.py resolve) and the app secrets.
set -euo pipefail

RELEASE="${RELEASE:?}"
RESOLVED="${RESOLVED:?}"
HERE="$(cd "$(dirname "$0")" && pwd)"

# Hand files back to the runner user on exit (see ci/run.sh)
trap 'chown -R "${HOST_UID:-0}:${HOST_GID:-0}" /work /state 2>/dev/null || true' EXIT

# SSH key, for reading what the cluster runs
mkdir -p ~/.ssh && chmod 700 ~/.ssh
cp /ssh-ro/id_ed25519 /ssh-ro/id_ed25519.pub ~/.ssh/
chmod 600 ~/.ssh/id_ed25519

# Preflight: show what will change; every image must exist before anything is deployed.
steps_file="$(mktemp)"
python3 "$HERE/release.py" plan --release "$RELEASE" --resolved "$RESOLVED" --steps-file "$steps_file"

# Deploy in plan order. Each playbook waits for the rollout (and health, for the services),
# so the next step starts only after this one is up.
steps=()
while IFS= read -r line; do steps+=("$line"); done < "$steps_file"
done_list=()
for step in ${steps[@]+"${steps[@]}"}; do
  read -r component playbook version <<< "$step"
  echo
  short="$version"; if [ ${#version} -eq 40 ]; then short="${version:0:7}"; fi
  echo "=============== $component -> $short ==============="
  service="" app=""
  if [ "$playbook" = services ]; then service="$component"; else app="$component"; fi
  if ! PLAYBOOK="$playbook" SERVICE="$service" APP="$app" IMAGE_TAG="$version" \
       DEPLOY_MODE=kube VM_TARGET=auto bash "$HERE/run.sh" < /dev/null; then
    echo >&2
    echo "ERROR: $component failed. Later steps were NOT run." >&2
    echo "Deployed before it (still running the new version): ${done_list[*]:-none}" >&2
    echo "To roll back, put the earlier build number in release/ and run again (docs/release.md)." >&2
    exit 1
  fi
  done_list+=("$component")
done
echo
echo "Release '$RELEASE' finished. Deployed: ${done_list[*]:-nothing (all skipped)}"
