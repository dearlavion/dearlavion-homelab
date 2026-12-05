#!/usr/bin/env python3
"""Releases for homelab-release (files in release/, see docs/release.md).

  resolve  the commit to release for each component, and which of those have no image yet
  plan     show what runs now -> what will be deployed, and list the steps

resolve runs on a GitHub-hosted runner, plan runs in the toolbox on vm-runner.
"""
import argparse
import base64
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
SHA = re.compile(r"[0-9a-f]{40}")
SEMVER = re.compile(r"\d+\.\d+\.\d+")   # build number, see buildnumber.py
MANIFEST_TYPES = ", ".join([
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
    "application/vnd.docker.distribution.manifest.v2+json",
])


class ReleaseError(Exception):
    pass


# ---------------------------------------------------------------- plan files

def load_config():
    return yaml.safe_load((ROOT / "release" / "components.yml").read_text())


def plan_path(name):
    return ROOT / "release" / f"{name}.yml"


def load_steps(config, release):
    """[(component, version)] in deploy order, validated."""
    if release not in config["releases"]:
        raise ReleaseError(f"Unknown release '{release}'. Choose one of: {', '.join(config['releases'])}.")
    steps, seen = [], set()
    for name in config["releases"][release]:
        data = yaml.safe_load(plan_path(name).read_text()) or {}
        if not data.get("steps"):
            raise ReleaseError(f"release/{name}.yml has no steps.")
        for step in data["steps"]:
            component, version = step.get("component"), str(step.get("version", "latest"))
            if component not in config["components"]:
                raise ReleaseError(f"release/{name}.yml: unknown component '{component}'.")
            if component in seen:
                raise ReleaseError(f"{component} is listed twice in release '{release}'.")
            if version not in ("latest", "skip") and not (SHA.fullmatch(version) or SEMVER.fullmatch(version)):
                raise ReleaseError(
                    f"release/{name}.yml: version of {component} must be latest, skip, a build number "
                    f"such as 1.2.0, or a full 40-character commit SHA, in quotes. Got '{version}'.")
            seen.add(component)
            steps.append((component, version))
    return steps


# ---------------------------------------------------------------- GitHub and GHCR

def http(url, headers, method="GET"):
    request = urllib.request.Request(url, headers=headers, method=method)
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read()


def latest_commit(owner, repo, branch):
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "homelab-release"}
    token = os.environ.get("SOURCE_REPO_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    url = f"https://api.github.com/repos/{owner}/{repo}/commits/{urllib.parse.quote(branch, safe='')}"
    try:
        return json.loads(http(url, headers))["sha"]
    except urllib.error.HTTPError as error:
        raise ReleaseError(
            f"Cannot read branch '{branch}' of {owner}/{repo} (HTTP {error.code}). Check the branch name, "
            "and that SOURCE_REPO_TOKEN can read this repo (docs/ci-setup.md).") from error


def image_exists(owner, repo, tag):
    """True/False from the registry. Anything other than found / not found is an error."""
    user, token = os.environ.get("GHCR_USER"), os.environ.get("GHCR_TOKEN")
    if not (user and token):
        user, token = os.environ.get("GITHUB_ACTOR"), os.environ.get("GITHUB_TOKEN")
    headers = {"User-Agent": "homelab-release"}
    if user and token:
        headers["Authorization"] = "Basic " + base64.b64encode(f"{user}:{token}".encode()).decode()
    try:
        url = f"https://ghcr.io/token?service=ghcr.io&scope=repository:{owner}/{repo}:pull"
        bearer = json.loads(http(url, headers))["token"]
        http(f"https://ghcr.io/v2/{owner}/{repo}/manifests/{tag}",
             {"Authorization": f"Bearer {bearer}", "Accept": MANIFEST_TYPES, "User-Agent": "homelab-release"},
             method="HEAD")
        return True
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return False
        raise ReleaseError(
            f"Cannot check ghcr.io/{owner}/{repo} (HTTP {error.code}). The account used needs read access "
            "to this package (docs/ci-setup.md).") from error


# ---------------------------------------------------------------- the cluster

def running_image(deployment):
    """Image the Deployment asks for now, or '' if it does not exist."""
    prefix = os.environ.get("TF_VAR_net_prefix")
    if not prefix:
        raise ReleaseError("TF_VAR_net_prefix is not set (repo variable NET_PREFIX).")
    namespace = yaml.safe_load((ROOT / "ansible" / "vars" / "kube.yml").read_text())["kube_namespace"]
    remote = (f"sudo k3s kubectl get deployment {deployment} -n {namespace} --ignore-not-found "
              "-o 'jsonpath={.spec.template.spec.containers[0].image}'")
    result = subprocess.run(
        ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no", "-o", "ConnectTimeout=15",
         f"ubuntu@{prefix}.100", remote],
        capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=90)
    if result.returncode != 0:
        raise ReleaseError(f"Cannot read the cluster on {prefix}.100: {result.stderr.strip()}")
    return result.stdout.strip()


def short(version):
    return version[:7] if SHA.fullmatch(version) else version


# ---------------------------------------------------------------- commands

def resolve(config, args):
    owner, resolved, missing = config["owner"], {}, []
    for component, version in load_steps(config, args.release):
        if version == "skip":
            print(f"{component}: skip")
            continue
        info = config["components"][component]
        if version == "latest":
            sha, source = latest_commit(owner, info["repo"], args.branch), f"latest on {args.branch}"
        else:
            sha, source = version, "pinned"
        exists = image_exists(owner, info["repo"], sha)
        if not exists and SEMVER.fullmatch(sha):
            raise ReleaseError(f"{component}: there is no build {sha}. Nothing was changed.")
        print(f"{component}: {short(sha)} ({source}), image {'found' if exists else 'MISSING, will build'}")
        resolved[component] = sha
        if not exists:
            missing.append({"component": component, "repo": info["repo"], "sha": sha,
                            "build_args": info.get("build_args", "")})
    github_output = os.environ.get("GITHUB_OUTPUT")
    if github_output:
        with open(github_output, "a") as out:
            out.write(f"resolved={json.dumps(resolved)}\n")
            out.write(f"missing={json.dumps(missing)}\n")


def plan(config, args):
    owner, resolved = config["owner"], json.loads(args.resolved)
    print(f"Release: {args.release}")
    to_deploy, missing = [], []
    for number, (component, version) in enumerate(load_steps(config, args.release), 1):
        if version == "skip":
            print(f"  {number}. {component:<16} skip")
            continue
        info = config["components"][component]
        sha = resolved.get(component, "")
        if not (SHA.fullmatch(sha) or SEMVER.fullmatch(sha)):
            raise ReleaseError(f"No version was resolved for {component}. Run the workflow again.")
        image = f"ghcr.io/{owner}/{info['repo']}"
        current = running_image(info["deployment"])
        tag = current[len(image) + 1:] if current.startswith(image + ":") else current
        if not image_exists(owner, info["repo"], sha):
            status = "IMAGE MISSING"
            missing.append(component)
        elif not current:
            status = "new"
        elif current == f"{image}:{sha}":
            status = "same version, redeploy"
        else:
            status = "update"
        shown = short(tag) if tag else "not deployed"
        print(f"  {number}. {component:<16} now {shown:<12} -> {short(sha):<8} {status}")
        to_deploy.append(f"{component} {info['playbook']} {sha}")
    if missing:
        raise ReleaseError(f"No image in the registry for: {', '.join(missing)}. Nothing was deployed.")
    print(f"{len(to_deploy)} step(s) to deploy.")
    if args.steps_file:
        Path(args.steps_file).write_text("".join(line + "\n" for line in to_deploy))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("resolve")
    p.add_argument("--release", required=True)
    p.add_argument("--branch", required=True)
    p = commands.add_parser("plan")
    p.add_argument("--release", required=True)
    p.add_argument("--resolved", required=True, help="JSON {component: sha} from resolve")
    p.add_argument("--steps-file")
    args = parser.parse_args(argv)
    try:
        {"resolve": resolve, "plan": plan}[args.command](load_config(), args)
    except ReleaseError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
