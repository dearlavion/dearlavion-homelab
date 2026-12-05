#!/usr/bin/env python3
"""What is deployed in the k3s cluster, as a Markdown table (homelab-versions, docs/versions.md).

Reads only. Runs in the toolbox on vm-runner. Apps come from release/components.yml.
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
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "homelab-versions"}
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


def row(config, name, info, items, branch):
    owner, repo = config["owner"], info["repo"]
    image = f"ghcr.io/{owner}/{repo}"
    deployment = next((i for i in items if i["kind"] == "Deployment"
                       and i["metadata"]["name"] == info["deployment"]), None)
    if not deployment:
        return f"| {name} | not deployed | | | | | |"
    template = deployment["spec"]["template"]
    wanted = template["spec"]["containers"][0]["image"]
    tag = wanted[len(image) + 1:] if wanted.startswith(image + ":") else wanted
    ready = f"{deployment['status'].get('readyReplicas', 0)}/{deployment['spec'].get('replicas', 0)}"
    deployed = (template["metadata"].get("annotations") or {}).get("homelab/deployed-at", "")
    deployed = deployed.replace("T", " ")[:16] + " UTC" if deployed else ""

    pods = [i for i in items if i["kind"] == "Pod" and i["metadata"].get("labels", {}).get("app") == info["deployment"]
            and not i["metadata"].get("deletionTimestamp")]
    nodes = ", ".join(sorted({p["spec"].get("nodeName", "?") for p in pods}))
    digests = {s.get("imageID", "").partition("@")[2]
               for p in pods for s in p.get("status", {}).get("containerStatuses", [])} - {""}

    number, sha = build_and_commit(owner, repo, tag, digests.pop() if len(digests) == 1 else None, branch)
    version = f"**{number}**" if number else (f"`:{tag}`" if tag == "homelab" else "no number")
    if sha:
        link = f"[`{sha[:7]}`](https://github.com/{owner}/{repo}/commit/{sha})"
        commit = github(f"{owner}/{repo}/commits/{sha}")
        committed = commit["commit"]["committer"]["date"][:10] if commit else "?"
        status = compared_to_branch(owner, repo, sha, branch)
    else:
        link, committed, status = "unknown", "?", "?"
    health = ready if ready.split("/")[0] == ready.split("/")[1] else f"❌ {ready}"
    return f"| {name} | {version} | {link} | {committed} | {status} | {health} on {nodes or '-'} | {deployed} |"


def report(config, branch):
    namespace, items = cluster_objects()
    lines = [f"## Deployed in `{namespace}`", "",
             f"| App | Build | Commit | Commit date | Compared to `{branch}` | Ready | Deployed |",
             "|---|---|---|---|---|---|---|"]
    lines += [row(config, name, info, items, branch) for name, info in config["components"].items()]
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--branch", default="dev")
    parser.add_argument("--out", help="also write the table to this file")
    args = parser.parse_args(argv)
    try:
        text = report(r.load_config(), args.branch)
    except r.ReleaseError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    print(text)
    if args.out:
        Path(args.out).write_text(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
