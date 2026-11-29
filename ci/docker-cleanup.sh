#!/usr/bin/env bash
# Stops and removes ALL Docker containers on this machine, then removes ALL images.
# Volumes, networks and files on disk are kept.
# Run by .github/workflows/homelab-cleanup.yml: as root over SSH on VMs 100-103,
# or directly as the runner user on vm-runner.
set -euo pipefail

# Everything is inside main() so that bash has read the whole script before running it
# (over SSH the script arrives on stdin).
main() {
  if ! command -v docker >/dev/null 2>&1; then
    echo "Docker is not installed on $(hostname): nothing to clean."
    return 0
  fi

  # Fails here, before anything is changed, if the Docker daemon can't be reached.
  echo "== Before: $(hostname) =="
  docker ps -a
  docker images -a
  docker system df

  local ids
  ids="$(docker ps -aq)"
  if [ -n "$ids" ]; then
    echo "== Stopping containers =="
    # shellcheck disable=SC2086  # one argument per ID
    docker stop $ids
    echo "== Removing containers =="
    # shellcheck disable=SC2086
    docker rm $ids
  else
    echo "No containers."
  fi

  echo "== Removing images =="
  docker image prune -af

  echo "== After =="
  docker ps -a
  docker images -a
  docker system df

  if [ -n "$(docker ps -aq)" ] || [ -n "$(docker images -aq)" ]; then
    echo "ERROR: some containers or images are still there (see above)." >&2
    return 1
  fi
  echo "Done: no containers or images left."
}

main
