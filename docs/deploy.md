# Deploying the apps (homelab-deploy-apps)

**Actions → homelab-deploy-apps → Run workflow.**

| Field | Choices | Default |
|---|---|---|
| Include versions (`include_versions`) | on, off | on |
| Deploy as package (`package`) | `none`, `security`, `travelbesty`, `all` | `none` |
| Deploy UI only (`ui`) | `none`, `security-ui`, `travel-besty-ui`, `all` | `none` |
| Deploy service only (`service`) | `none`, `authentication-service`, `store-engine-service`, `notification-service`, `all` | `none` |
| `source_ref` | branch, tag or commit of the app repos | `dev` |
| `deploy_mode` | `kube` (k3s), `normal` (Docker on a VM) | `kube` |
| `vm_target` | `auto`, `k8s-w1`, `k8s-w2` | `auto` |
| `build_key` | must equal the secret `DEARLAVION_BUILD_KEY` ([ci-setup.md](ci-setup.md#build-key)) | required |

| App | Repo | `ui` / `service` choice | `package` |
|---|---|---|---|
| auth-service | [dearlavion-spring-authentication-service](https://github.com/dearlavion/dearlavion-spring-authentication-service) | `service` = `authentication-service` | `security` |
| security-ui | [dearlavion-security-ui](https://github.com/dearlavion/dearlavion-security-ui) | `ui` = `security-ui` | `security` |
| store-service | [dearlavion-spring-store-engine-service](https://github.com/dearlavion/dearlavion-spring-store-engine-service) | `service` = `store-engine-service` | `travelbesty` |
| notification-service | [dearlavion-spring-notification-service](https://github.com/dearlavion/dearlavion-spring-notification-service) | `service` = `notification-service` | `travelbesty` ([docs](notification-service.md)) |
| dearcreative-service, dearcreative-ui | see [docs](dearcreative.md) | `dearcreative-service` / `dearcreative-ui` | `dearcreative` |
| travel-besty-ui | [dearlavion-travel-besty-ui](https://github.com/dearlavion/dearlavion-travel-besty-ui) | `ui` = `travel-besty-ui` | `travelbesty` |

`all` in `ui` means both UIs, in `service` every service, in `package` every app. A package deploys its
backend and then its UI.

Choices in several fields add up (an app is deployed once). With `package`, `ui` and `service` all on
`none` nothing is deployed: with **Include versions** on, the run only shows
[what is deployed](#what-is-deployed).
The order is always auth-service → security-ui → notification-service → store-service → travel-besty-ui.
It deploys as soon as you run it: there is no preview step or confirmation.

`source_ref` applies to every chosen app, so a commit or tag fits only when one app is chosen.
With `kube`, `vm_target` must be `auto`. `normal` is refused on a VM that is a k3s node.

## What happens

1. Takes the commit of `source_ref` in each chosen app repo.
2. Builds its image if the registry does not have it (an existing one is reused).
3. Gives each new image a [build number](#build-numbers).
4. Checks that every image exists, and prints what will be deployed:

   ```
   Deploying to k3s:
     1. auth-service     now homelab      -> 1.2.0    update
     2. security-ui      now 1.4.0        -> 1.4.0    same version, redeploy
   ```
5. Deploys one app at a time, even if its version did not change, so changed settings, secrets,
   nginx config and templates are applied too. In `kube` mode each must roll out (the two services
   must also report `UP`) before the next starts.

It **stops at the first failure**. Apps deployed before it keep the new version, and the failed app's
Deployment may already point at the new image. There is no automatic rollback. Secrets are checked
app by app, so a missing secret for a later app is found only at its step.

Keep backend changes compatible with the UI that is still running.

## What is deployed

With **Include versions** on (the default), the last job of every run, whether the deploy passed or failed (not when the run is cancelled), adds
the result and two tables to the run's **Summary** page. To only look, run the workflow with the
defaults (**Include versions** on, the rest on `none`). It reads only, and if the tables cannot be made, the run's result does not change.

**Deployed**: what is really running in k3s, taken from ready pods only. A version that was applied
but did not become ready is not listed here; the version still serving is.

| Column | Meaning |
|---|---|
| Build | The [build number](#build-numbers) of the running image; `no number` if it never got one |
| Commit | The commit that is deployed (link), matched by image digest among recent commits when the image is not tagged with it |
| Compared to `dev` | latest, or how many commits `dev` is ahead of what is deployed |
| Ready | Ready pods of that version / wanted, and the node. ❌ when fewer pods are ready than wanted |
| Deployed | When the deploy that created the pod applied it |

**Failed deployments** (`None.` when there is nothing):

| Reason | Where it comes from |
|---|---|
| build failed, giving build numbers failed, deploy step failed, not run | this run only |
| `CrashLoopBackOff`, `ImagePullBackOff`, cannot be scheduled, not ready | pods that are not ready now, so it also shows on later runs |

A service can be ready but fail the deploy's health check. Then its new version is in **Deployed** and
also in **Failed deployments** of that run. Later runs do not check health, so it is not listed again.

`unknown` or `?` means the commit or its details could not be looked up; the run log shows
nothing secret. For private app repos this needs `SOURCE_REPO_TOKEN` ([ci-setup.md](ci-setup.md)).

Both tables are a snapshot from the time of the run, not a live view. No history of failures is kept: open
the earlier run for that. A manual change on the cluster shows up on
the next run. Docker (`deploy_mode=normal`) containers are not listed.

The apps listed come from `release/components.yml`.

## Build numbers

Each app has its own number, `major.minor.0`, starting at **1.1.0**. It is a second tag on the image
(`:1.1.0` next to `:<commit>`), added without rebuilding.

The number is also shown on the commit in the app repo: a commit status `homelab/build` ("Build 1.2.0"),
which appears as a ✓ next to the commit in its commit list, with the number when you click it. Only
commits numbered from now on get one. It needs the secret `DEARLAVION_PAT` in this repo, with access to
commit statuses on the app repos ([ci-setup.md](ci-setup.md)); without it the run prints a warning and
nothing else changes.

After a successful deploy, the `release` job also creates a GitHub Release `v1.2.0` (and its tag) on the
deployed commit in each app repo. Apps that failed or were not run get none, a pinned number (no commit)
gets none, and an existing release is left alone. It needs `DEARLAVION_PAT` with Contents write on the
app repos (classic `repo` scope covers it). Only new deploys get one; old builds are not backfilled.

| Situation | Number |
|---|---|
| A new image of the app | previous minor + 1 (`1.1.0` → `1.2.0` → … → `1.10.0`) |
| The same image again | keeps its number |
| A new major | set `first_version: "2.0.0"` (all apps) in `release/components.yml`, or on one component |

The third part stays 0. `homelab-deploy-apps` gives the numbers, and its runs wait for each other, so two
builds do not get the same number. An app repo's **Homelab DEV** gets its number through the run it
starts. Numbering follows the order images are numbered, not commit order.

## Pin, skip or roll back

Edit the plan file in `release/`, commit, and run the workflow from that branch.

| `version:` | Meaning |
|---|---|
| `latest` | the commit of `source_ref` (the default) |
| `skip` | never deploy this app |
| `"1.2.0"` | deploy exactly this build, e.g. to roll back |
| `"<40-character commit SHA>"` | deploy exactly this commit |

The earlier number is in the previous run's log (`now ...`). Put `latest` back afterwards.

## Homelab DEV (from an app repo)

It builds the image, then starts `homelab-deploy-apps` on the `dev` branch of this repo for that app, with
`source_ref` = the commit it built. It needs the secrets `HOMELAB_DISPATCH_TOKEN` and `DEARLAVION_BUILD_KEY`
(the same value as in this repo) in each app repo; without the key it pushes the image and warns instead
of deploying.

## One-time setup

1. The workflow appears in Actions only after `homelab-deploy-apps.yml` is on the default branch (`main`).
2. `SOURCE_REPO_TOKEN` and each image package's **Write** access for this repo: see
   [ci-setup.md](ci-setup.md#building-service-images).

## Add an app

Add it under `components` in `release/components.yml` (`playbook: services` or `frontend` decides
which field lists it), add a step to a plan file, give its role's image the `image_tag` form used by
the others, add a play to the playbook, and any new secrets to `homelab-deploy-apps.yml`.

## Not covered

The Cloudflare tunnel (`homelab-cloudflare-tunnel`).
