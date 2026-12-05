#!/usr/bin/env python3
"""Release plans for homelab-release (files in release/, see docs/release.md).

  resolve  latest commit of each component's repo, and which of those have no image yet
  write    put resolved commits into the plan files (only if every image exists)
  plan     compare the plan files with what the cluster runs; list the steps to deploy

resolve/write run on a GitHub-hosted runner, plan runs in the toolbox on vm-runner.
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
    """[(plan name, component, version)] in deploy order, validated."""
    if release not in config["releases"]:
        raise ReleaseError(f"Unknown release '{release}'. Choose one of: {', '.join(config['releases'])}.")
    steps, seen = [], set()
    for name in config["releases"][release]:
        data = yaml.safe_load(plan_path(name).read_text()) or {}
        if not data.get("steps"):
            raise ReleaseError(f"release/{name}.yml has no steps.")
        for step in data["steps"]:
            component, version = step.get("component"), str(step.get("version", "unset"))
            if component not in config["components"]:
                raise ReleaseError(f"release/{name}.yml: unknown component '{component}'.")
            if component in seen:
                raise ReleaseError(f"{component} is listed twice in release '{release}'.")
            if version not in ("skip", "unset") and not SHA.fullmatch(version):
                raise ReleaseError(
                    f"release/{name}.yml: version of {component} must be a full 40-character commit SHA, "
                    f"skip or unset. Got '{version}'.")
            seen.add(component)
            steps.append((name, component, version))
    return steps


def set_version(text, component, version):
    """Change one component's version line, keeping comments and layout."""
    lines, current, done = text.split("\n"), None, False
    for i, line in enumerate(lines):
        if line.lstrip().startswith("#"):
            continue
        found = re.match(r"\s*-\s*component:\s*([\w-]+)", line)
        if found:
            current = found.group(1)
            continue
        found = re.match(r"(\s*version:\s*)([^\s#]+)(.*)$", line)
        if found and current == component:
            # quoted, so a SHA made only of digits stays text
            lines[i] = f'{found.group(1)}"{version}"{found.group(3)}'
            done = True
    if not done:
        raise ReleaseError(f"No 'version:' line found for {component}.")
    return "\n".join(lines)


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
    for _, component, version in load_steps(config, args.release):
        if version == "skip":
            print(f"{component}: skip")
            continue
        info = config["components"][component]
        sha = latest_commit(owner, info["repo"], args.branch)
        exists = image_exists(owner, info["repo"], sha)
        print(f"{component}: {args.branch} is at {short(sha)}, image {'found' if exists else 'MISSING'}")
        resolved[component] = sha
        if not exists:
            missing.append({"component": component, "repo": info["repo"], "sha": sha,
                            "build_args": info.get("build_args", "")})
    github_output = os.environ.get("GITHUB_OUTPUT")
    if github_output:
        with open(github_output, "a") as out:
            out.write(f"resolved={json.dumps(resolved)}\n")
            out.write(f"missing={json.dumps(missing)}\n")


def write(config, args):
    owner, resolved = config["owner"], json.loads(args.resolved)
    steps = load_steps(config, args.release)
    absent = [f"{c} ({short(resolved[c])})" for _, c, v in steps
              if v != "skip" and not image_exists(owner, config["components"][c]["repo"], resolved[c])]
    if absent:
        raise ReleaseError(
            f"No image for: {', '.join(absent)}. Run prepare with build_missing on, or build them first. "
            "No plan file was changed.")
    texts, rows = {}, []
    for name, component, version in steps:
        if version == "skip":
            rows.append(f"| {component} | skip | skip |")
            continue
        new = resolved[component]
        if new != version:
            texts[name] = set_version(texts.get(name) or plan_path(name).read_text(), component, new)
        rows.append(f"| {component} | {short(version)} | {short(new) if new != version else 'unchanged'} |")
    for name, text in texts.items():
        plan_path(name).write_text(text)
    report = "\n".join([f"## Release plan: {args.release}", "",
                        "| Component | In plan | New |", "|---|---|---|", *rows, "",
                        "To hold a component back, revert its line before merging. "
                        "After merging, run homelab-release with mode `plan`, then `deploy`.", ""])
    print(report)
    if args.report:
        Path(args.report).write_text(report)


def plan(config, args):
    owner = config["owner"]
    steps = load_steps(config, args.release)
    unset = [c for _, c, v in steps if v == "unset"]
    if unset:
        raise ReleaseError(
            f"No version yet for: {', '.join(unset)}. Run mode=prepare and merge its pull request "
            "(or set the version to skip).")

    print(f"Release: {args.release}")
    to_deploy, missing = [], []
    for number, (_, component, version) in enumerate(steps, 1):
        if version == "skip":
            print(f"  {number}. {component:<16} skip")
            continue
        info = config["components"][component]
        image = f"ghcr.io/{owner}/{info['repo']}"
        current = running_image(info["deployment"])
        tag = current[len(image) + 1:] if current.startswith(image + ":") else current
        if not image_exists(owner, info["repo"], version):
            status = "IMAGE MISSING"
            missing.append(component)
        elif not current:
            status = "NEW"
        elif current == f"{image}:{version}":
            status = "redeploy" if args.redeploy_unchanged else "no change"
        else:
            status = "CHANGE"
        shown = short(tag) if tag else "not deployed"
        print(f"  {number}. {component:<16} now {shown:<12} -> {short(version):<8} {status}")
        if status in ("NEW", "CHANGE", "redeploy"):
            to_deploy.append(f"{component} {info['playbook']} {version}")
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
    p = commands.add_parser("write")
    p.add_argument("--release", required=True)
    p.add_argument("--resolved", required=True, help="JSON {component: sha} from resolve")
    p.add_argument("--report")
    p = commands.add_parser("plan")
    p.add_argument("--release", required=True)
    p.add_argument("--steps-file")
    p.add_argument("--redeploy-unchanged", action="store_true")
    args = parser.parse_args(argv)
    try:
        {"resolve": resolve, "write": write, "plan": plan}[args.command](load_config(), args)
    except ReleaseError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
