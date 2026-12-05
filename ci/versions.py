#!/usr/bin/env python3
"""What is deployed in the k3s cluster, and what failed, as Markdown (last job of homelab-deploy-apps).

First table: what is running, taken from ready pods only. Second table: versions that failed, from
pods that are not ready and from the jobs of this run (RUN_* variables, set by the workflow).
Reads only. Runs in the toolbox on vm-runner. Apps come from release/components.yml.
See docs/deploy.md.
"""
import argparse
import json
import os
import subprocess
import sys
import urllib.error
import urllib.parse
from pathlib import Path

import yaml

import buildnumber as b
import release as r

SEARCH_COMMITS = 50   # how far back to look for the commit of an image not tagged with its SHA


def cluster_objects():
    prefix = os.environ.get("TF_VAR_net_prefix")
    if not prefix:
        raise r.ReleaseError("TF_VAR_net_prefix is not set (repo variable NET_PREFIX).")
    namespace = yaml.safe_load((r.ROOT / "ansible" / "vars" / "kube.yml").read_text())["kube_namespace"]
    result = subprocess.run(
        ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no", "-o", "ConnectTimeout=15",
         f"ubuntu@{prefix}.100", f"sudo k3s kubectl get deployments,pods -n {namespace} -o json"],
        capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=90)
    if result.returncode != 0:
        raise r.ReleaseError(f"Cannot read the cluster on {prefix}.100: {result.stderr.strip()}")
    return namespace, json.loads(result.stdout)["items"]


def github(path):
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "homelab-deploy"}
    token = os.environ.get("SOURCE_REPO_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        return json.loads(r.http(f"https://api.github.com/repos/{path}", headers))
    except (urllib.error.URLError, ValueError):
        return None   # the version is still shown, without these details


def commit_for_digest(registry, owner, repo, digest, branch):
    """The recent commit whose :<sha> image is the one running, or None."""
    seen = []
    for name in dict.fromkeys([branch, "main"]):
        commits = github(f"{owner}/{repo}/commits?sha={urllib.parse.quote(name, safe='')}&per_page={SEARCH_COMMITS}")
        seen += [c["sha"] for c in commits or []]
    for sha in dict.fromkeys(seen):
        try:
            if registry.digest(sha) == digest:
                return sha
        except KeyError:
            pass   # that commit was never built
    return None


def compared_to_branch(owner, repo, sha, branch):
    data = github(f"{owner}/{repo}/compare/{sha}...{urllib.parse.quote(branch, safe='')}")
    if not data:
        return "?"
    ahead, behind = data.get("ahead_by", 0), data.get("behind_by", 0)
    if not ahead and not behind:
        return "✅ latest"
    if ahead and not behind:
        return f"⚠️ {ahead} commit(s) behind"
    if behind and not ahead:
        return f"{behind} commit(s) ahead of {branch}"
    return f"⚠️ differs from {branch}"


def build_and_commit(owner, repo, tag, digest, branch):
    """(build number, commit sha) of the running image; None for what cannot be found."""
    number = tag if r.SEMVER.fullmatch(tag) else None
    sha = tag if r.SHA.fullmatch(tag) else None
    if digest and not (number and sha):
        try:
            registry = b.Registry(owner, repo)
            number = number or b.version_of(registry, digest, registry.tags())
            sha = sha or commit_for_digest(registry, owner, repo, digest, branch)
        except (r.ReleaseError, KeyError, urllib.error.URLError):
            pass   # shown as unknown
    return number, sha


def pods_of(items, deployment):
    return [i for i in items if i["kind"] == "Pod" and i["metadata"].get("labels", {}).get("app") == deployment
            and not i["metadata"].get("deletionTimestamp")
            and i.get("status", {}).get("phase") not in ("Failed", "Succeeded")]


def is_ready(pod):
    return any(c["type"] == "Ready" and c["status"] == "True" for c in pod.get("status", {}).get("conditions", []))


def tag_of(config, info, pod):
    image = f"ghcr.io/{config['owner']}/{info['repo']}"
    wanted = pod["spec"]["containers"][0]["image"]
    return wanted[len(image) + 1:] if wanted.startswith(image + ":") else wanted


def label(version):
    if r.SEMVER.fullmatch(version):
        return f"**{version}**"
    return f"`{version[:7]}`" if r.SHA.fullmatch(version) else f"`:{version}`"


def find_deployment(items, info):
    return next((i for i in items if i["kind"] == "Deployment"
                 and i["metadata"]["name"] == info["deployment"]), None)


def running_versions(config, info, items):
    """{(tag, digest): [ready pods]}: only what really runs, never what was merely asked for."""
    found = {}
    for pod in pods_of(items, info["deployment"]):
        if is_ready(pod):
            statuses = pod["status"].get("containerStatuses") or [{}]
            digest = statuses[0].get("imageID", "").partition("@")[2]
            found.setdefault((tag_of(config, info, pod), digest), []).append(pod)
    return found


def deployed_rows(config, name, info, items, branch):
    owner, repo = config["owner"], info["repo"]
    deployment = find_deployment(items, info)
    if not deployment:
        return [f"| {name} | not deployed | | | | | |"]
    wanted = deployment["spec"].get("replicas", 0)
    versions = running_versions(config, info, items)
    if not versions:
        return [f"| {name} | ❌ nothing running | | | | 0/{wanted} | |"]
    total = sum(len(pods) for pods in versions.values())
    rows = []
    for (tag, digest), pods in versions.items():
        number, sha = build_and_commit(owner, repo, tag, digest or None, branch)
        version = f"**{number}**" if number else (f"`:{tag}`" if tag == "homelab" else "no number")
        if sha:
            link = f"[`{sha[:7]}`](https://github.com/{owner}/{repo}/commit/{sha})"
            commit = github(f"{owner}/{repo}/commits/{sha}")
            committed = commit["commit"]["committer"]["date"][:10] if commit else "?"
            status = compared_to_branch(owner, repo, sha, branch)
        else:
            link, committed, status = "unknown", "?", "?"
        nodes = ", ".join(sorted({p["spec"].get("nodeName", "?") for p in pods}))
        ready = f"{len(pods)}/{wanted} on {nodes}"
        deployed = max((p["metadata"].get("annotations") or {}).get("homelab/deployed-at", "") for p in pods)
        deployed = deployed.replace("T", " ")[:16] + " UTC" if deployed else ""
        rows.append(f"| {name} | {version} | {link} | {committed} | {status} | "
                    f"{'❌ ' if total < wanted else ''}{ready} | {deployed} |")
    return rows


def why_not_ready(pod):
    status = pod.get("status", {})
    for container in status.get("containerStatuses", []):
        state = container.get("state", {})
        if "waiting" in state:
            code = container.get("lastState", {}).get("terminated", {}).get("exitCode")
            return state["waiting"].get("reason", "waiting") + (f" (exit code {code})" if code is not None else "")
        if "terminated" in state:
            return f"{state['terminated'].get('reason', 'stopped')} (exit code {state['terminated'].get('exitCode')})"
    for condition in status.get("conditions", []):
        if condition["type"] == "PodScheduled" and condition["status"] == "False":
            return f"cannot be scheduled: {condition.get('message', '')[:120]}"
    return "running but not ready"


def add(failures, component, version, reason):
    reasons = failures.setdefault((component, version), [])
    if reason not in reasons:
        reasons.append(reason)


def cluster_failures(config, items, failures):
    for name, info in config["components"].items():
        if find_deployment(items, info):
            for pod in pods_of(items, info["deployment"]):
                if not is_ready(pod):
                    add(failures, name, tag_of(config, info, pod),
                        f"pod on {pod['spec'].get('nodeName', 'no node')}: {why_not_ready(pod)}")


def build_reason(config, component, version):
    try:
        if not r.image_exists(config["owner"], config["components"][component]["repo"], version):
            return "build failed"
    except (r.ReleaseError, urllib.error.URLError):
        return "a build failed (see the build jobs)"
    return "not deployed: another app's build failed"


def run_failures(config, env, items, failures):
    """Adds what this run tried and did not finish; returns a note when no version can be named."""
    if env.get("RUN_RESOLVE") == "failure":
        return "This run stopped before it chose any version (see its resolve job)."
    planned = json.loads(env.get("RUN_PLANNED") or "{}")
    planned = {c: v for c, v in planned.items() if c in config["components"]}
    if env.get("RUN_BUILD") == "failure":
        for component, version in planned.items():
            add(failures, component, version, build_reason(config, component, version))
    elif env.get("RUN_NUMBER") == "failure":
        for component, version in planned.items():
            add(failures, component, version, "not deployed: giving build numbers failed")
    elif env.get("RUN_DEPLOY") == "failure":
        # written by ci/release.sh: the app that failed, then the apps that were not started
        report = (env.get("RUN_REPORT") or "").split()
        if not report:
            for component, version in planned.items():
                add(failures, component, version, "the deploy job failed outside the app steps (see its log)")
        for position, component in enumerate(report):
            if component not in planned:
                continue
            version = planned[component]
            if position:
                add(failures, component, version, f"not run: {report[0]} failed first")
                continue
            info = config["components"][component]
            runs = items is not None and any(tag == version for tag, _ in running_versions(config, info, items))
            add(failures, component, version, "deploy step failed (see the deploy job log)"
                + ("; the pod is ready, so check the app's health" if runs else ""))
    return None


def report(config, branch, env):
    try:
        namespace, items = cluster_objects()
    except (r.ReleaseError, subprocess.TimeoutExpired) as error:
        namespace, items = None, None
        print(f"ERROR: {error}", file=sys.stderr)
    if items is None:
        lines = ["## Deployed", "", "The cluster could not be read, so what is running is unknown "
                 "(see the log of this job)."]
    else:
        lines = [f"## Deployed in `{namespace}`", "",
                 f"| App | Build | Commit | Commit date | Compared to `{branch}` | Ready | Deployed |",
                 "|---|---|---|---|---|---|---|"]
        for name, info in config["components"].items():
            lines += deployed_rows(config, name, info, items, branch)

    failures = {}
    note = run_failures(config, env, items, failures)
    if items is not None:
        cluster_failures(config, items, failures)
    lines += ["", "## Failed deployments", ""]
    if note:
        lines += [note, ""]
    if failures:
        lines += ["| App | Version | Reason |", "|---|---|---|"]
        order = list(config["components"])
        for (component, version), reasons in sorted(failures.items(), key=lambda f: order.index(f[0][0])):
            text = "; ".join(reasons).replace("|", "/").replace("\n", " ")
            lines.append(f"| {component} | {label(version)} | {text} |")
    elif not note:
        lines.append("None.")
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--branch", default="dev")
    parser.add_argument("--out", help="also write the table to this file")
    args = parser.parse_args(argv)
    try:
        text = report(r.load_config(), args.branch, os.environ)
    except r.ReleaseError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    print(text)
    if args.out:
        Path(args.out).write_text(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
