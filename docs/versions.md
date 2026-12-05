# What is deployed (homelab-versions)

A table of what runs in the k3s cluster, on GitHub:
**Actions → homelab-versions → the latest run → Summary.**

It runs by itself after `homelab-release`, `homelab-services` or `homelab-frontend` finishes
(success or failure), and any time with **Run workflow**. It only reads; nothing is installed on the cluster.

| Column | Meaning |
|---|---|
| Build | The [build number](release.md#build-numbers) of the running image; `no number` if it never got one |
| Commit | The commit that is deployed (link), matched by image digest among recent commits when the image is not tagged with it |
| Compared to `dev` | latest, or how many commits `dev` is ahead of what is deployed |
| Ready | Ready pods / wanted, and the node. ❌ when they differ |
| Deployed | When the last deploy applied it |

`unknown` or `?` means the commit or its details could not be looked up; the run log shows
nothing secret. For private app repos this needs `SOURCE_REPO_TOKEN` ([ci-setup.md](ci-setup.md)).

It is a snapshot from the time of the run, not a live view. A manual change on the cluster shows up on
the next run. Docker (`deploy_mode=normal`) containers are not listed.

The apps listed come from `release/components.yml`.
