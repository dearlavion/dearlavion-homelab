# Planned releases (homelab-release)

Deploys several apps to k3s as one release: each pinned to a commit SHA, in order, with a preview
first. It uses the same Ansible deploys as `homelab-services` and `homelab-frontend` (`deploy_mode=kube`).

| Release | Steps, in order | Plan file |
|---|---|---|
| `security` | auth-service → security-ui | `release/security.yml` |
| `travelbesty` | store-service → travel-besty-ui | `release/travelbesty.yml` |
| `all` | security, then travelbesty | both |

## Make a release

1. **Actions → homelab-release**: pick the `release`, `mode` = **`prepare`**, and `source_branch`
   (the app repos' branch to release, default `dev`). It takes the latest commit of each repo,
   builds images that are missing, and opens a pull request that changes the plan files.
2. Review the pull request. To hold an app back, revert its line. Merge.
3. Run again with `mode` = **`plan`**. Read the preview; nothing changes.
4. Run with `mode` = **`deploy`** and type `deploy` in `confirm`.

```
Release: all
  1. auth-service     now homelab      -> 3f9c2e1  CHANGE
  2. security-ui      now a81b7d4      -> a81b7d4  no change
  3. store-service    skip
  4. travel-besty-ui  now not deployed -> c04e9aa  NEW
```

**Check `source_branch` before the first release.** `:homelab` holds whatever branch was built last
(`homelab-services` and `homelab-frontend` build `main` by default). Preparing from a branch that is
behind it puts older code live.

## Versions in a plan file

| `version:` | Meaning |
|---|---|
| a 40-character commit SHA | deploy this build |
| `unset` | not filled in yet; `plan` and `deploy` refuse it |
| `skip` | leave this app alone; `prepare` keeps it as `skip` |

## What deploy does

- Checks that **every** image exists before it touches anything.
- Deploys only apps whose running image differs from the plan. After changing only settings, secrets,
  nginx config or a Deployment template, turn on `redeploy_unchanged`.
- Waits for each app (rollout; the two services must also report `UP`) before the next one.
- **Stops at the first failure.** Apps deployed before it keep the new version, and the failed app's
  Deployment may already point at the new image. There is no automatic rollback.
- Secrets are checked app by app, so a missing secret for a later app is found only at its step.

Keep backend changes compatible with the UI that is still running.

## Roll back

Revert the release's pull request (or put the earlier SHAs back), merge, and run `deploy`.

Before your **first** release the apps run `:homelab`, which has no SHA in a plan file. To go back to
it, run `homelab-services` or `homelab-frontend` for that app with `build` off. Release builds
made by `prepare` do not move `:homelab`.

## Don't mix with the single-app workflows

A release does not move the `:homelab` tag. Running `homelab-services` or `homelab-frontend` (or an
app repo's **Homelab DEV**) afterwards replaces the released version with `:homelab`: with `build` off
that can be **older** code than the release. The next `plan` shows it as `CHANGE`.

## One-time setup

1. The workflow appears in Actions only after `homelab-release.yml` is on the default branch (`main`).
2. Homelab repo → **Settings → Actions → General → Workflow permissions**: turn on **Allow GitHub
   Actions to create and approve pull requests**. Without it, `prepare` pushes a `release/...` branch
   and prints a link to open the pull request by hand. A repository setting controlled by the
   organization may have to be changed there first.
3. `SOURCE_REPO_TOKEN` and each image package's **Write** access for this repo: see
   [ci-setup.md](ci-setup.md#building-service-images).

`prepare` pushes only a new `release/...` branch; it never commits to the branch you run it on.

## Add an app

Add it under `components` in `release/components.yml`, add a step to a plan file, give its role's
image the `image_tag` form used by the others, and add any new secrets to `homelab-release.yml`.

## Not covered

Docker deploys (`deploy_mode=normal`) and the Cloudflare tunnel. Argo CD is not needed; if you add it
later, the plan files stay and only the deploy step changes.
