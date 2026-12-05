# One-click releases (homelab-release)

Deploys several apps to k3s in order. It uses the same Ansible deploys as `homelab-services` and
`homelab-frontend` (`deploy_mode=kube`).

**Actions → homelab-release → Run workflow → pick a `release`.** That is the only choice.

| Release | Steps, in order | Plan file |
|---|---|---|
| `security` | auth-service → security-ui | `release/security.yml` |
| `travelbesty` | store-service → travel-besty-ui | `release/travelbesty.yml` |
| `all` | security, then travelbesty | both |

It deploys as soon as you run it: there is no preview step or confirmation.

## What happens

1. Takes the newest commit on **`dev`** of each app repo (`SOURCE_BRANCH` in the workflow).
2. Builds the image for that commit if the registry does not have it (`:<sha>` only; `:homelab` is
   not moved). An existing image is reused.
3. Gives each new image a [build number](#build-numbers).
4. Checks that every image exists, and prints what runs now and what will run:

   ```
   Release: all
     1. auth-service     now homelab      -> 1.2.0    update
     2. security-ui      now 1.4.0        -> 1.4.0    same version, redeploy
     3. store-service    now not deployed -> 1.1.0    new
     4. travel-besty-ui  skip
   ```
5. Deploys **every** app in the release, one at a time, so changed settings, secrets, nginx config
   and templates are applied too. Each must roll out (the two services must also report `UP`)
   before the next starts.

It **stops at the first failure**. Apps deployed before it keep the new version, and the failed app's
Deployment may already point at the new image. There is no automatic rollback. Secrets are checked
app by app, so a missing secret for a later app is found only at its step.

Keep backend changes compatible with the UI that is still running.

## Build numbers

Each app has its own number, `major.minor.0`, starting at **1.1.0**. It is a second tag on the image
(`:1.1.0` next to `:<commit>`), added without rebuilding.

| Situation | Number |
|---|---|
| A new image of the app | previous minor + 1 (`1.1.0` → `1.2.0` → … → `1.10.0`) |
| The same image again | keeps its number |
| A new major | set `first_version: "2.0.0"` (all apps) in `release/components.yml`, or on one component |

The third part stays 0. Numbers are given by `homelab-release`, and by `homelab-services` and
`homelab-frontend` (to the image they built, or with `build` off to the current `:homelab`). An app
repo's **Homelab DEV** gets its number through the homelab workflow it starts. These workflows run one
at a time, so two builds do not get the same number. An image that was built but never passed through
one of them has no number yet. Numbering follows the order images are numbered, not commit order.

## Pin, skip or roll back

Edit the plan file, commit, and run the workflow from that branch.

| `version:` | Meaning |
|---|---|
| `latest` | newest commit on `dev` (the default) |
| `skip` | do not deploy this app |
| `"1.2.0"` | deploy exactly this build, e.g. to roll back |
| `"<40-character commit SHA>"` | deploy exactly this commit |

The earlier number is in the previous run's log (`now ...`). Put `latest` back afterwards.
Before your **first** release the apps run `:homelab`; to go back to that, run `homelab-services`
or `homelab-frontend` for the app with `build` off.

## Don't mix with the single-app workflows

A release does not move the `:homelab` tag. Running `homelab-services` or `homelab-frontend` (or an
app repo's **Homelab DEV**) afterwards replaces the released version with `:homelab`: with `build` off
that can be **older** code than the release; with `build` on they build `main` by default.

## One-time setup

1. The workflow appears in Actions only after `homelab-release.yml` is on the default branch (`main`).
2. `SOURCE_REPO_TOKEN` and each image package's **Write** access for this repo: see
   [ci-setup.md](ci-setup.md#building-service-images).

## Add an app

Add it under `components` in `release/components.yml`, add a step to a plan file, give its role's
image the `image_tag` form used by the others, and add any new secrets to `homelab-release.yml`.

## Not covered

Docker deploys (`deploy_mode=normal`) and the Cloudflare tunnel.
