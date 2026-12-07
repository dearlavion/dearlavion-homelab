#!/usr/bin/env python3
"""Deploy steps for homelab-deploy-apps (files in release/, see docs/deploy.md).

  resolve  the commit to deploy for each chosen component, and which of those have no image yet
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


def component_choice(config, choice, playbook, field):
    """The components for a ui / service choice: `all`, or one app by its dropdown name."""
    every = [c for c, info in config["components"].items() if info["playbook"] == playbook]
    if choice == "all":
        return set(every)
    names = {config["components"][c].get("choice", c): c for c in every}
    if choice in names:
        return {names[choice]}
    raise ReleaseError(f"'{choice}' is not a valid {field}. Choose one of: none, {', '.join(names)}, all.")


def select(config, package, ui, service):
    """The chosen components in deploy order. The three choices add up."""
    chosen = set()
    if package not in ("", "none"):
        chosen |= {c for c, _ in load_steps(config, package)}
    for choice, playbook, field in ((ui, "frontend", "ui"), (service, "services", "service")):
        if choice not in ("", "none"):
            chosen |= component_choice(config, choice, playbook, field)
    return [step for step in load_steps(config, "all") if step[0] in chosen]


# ---------------------------------------------------------------- GitHub and GHCR

def http(url, headers, method="GET"):
    request = urllib.request.Request(url, headers=headers, method=method)
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read()


def latest_commit(owner, repo, branch):
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "homelab-deploy"}
    token = os.environ.get("SOURCE_REPO_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    url = f"https://api.github.com/repos/{owner}/{repo}/commits/{urllib.parse.quote(branch, safe='')}"
    try:
        return json.loads(http(url, headers))["sha"]
    except urllib.error.HTTPError as error:
        raise ReleaseError(
            f"Cannot read '{branch}' of {owner}/{repo} (HTTP {error.code}). Check source_ref, "
            "and that SOURCE_REPO_TOKEN can read this repo (docs/ci-setup.md).") from error


def image_exists(owner, repo, tag):
    """True/False from the registry. Anything other than found / not found is an error."""
    user, token = os.environ.get("GHCR_USER"), os.environ.get("GHCR_TOKEN")
    if not (user and token):
        user, token = os.environ.get("GITHUB_ACTOR"), os.environ.get("GITHUB_TOKEN")
    headers = {"User-Agent": "homelab-deploy"}
    if user and token:
        headers["Authorization"] = "Basic " + base64.b64encode(f"{user}:{token}".encode()).decode()
    try:
        url = f"https://ghcr.io/token?service=ghcr.io&scope=repository:{owner}/{repo}:pull"
        bearer = json.loads(http(url, headers))["token"]
        http(f"https://ghcr.io/v2/{owner}/{repo}/manifests/{tag}",
             {"Authorization": f"Bearer {bearer}", "Accept": MANIFEST_TYPES, "User-Agent": "homelab-deploy"},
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
    if args.deploy_mode == "kube" and args.vm_target != "auto":
        raise ReleaseError("With deploy_mode kube the scheduler picks the node: vm_target must be auto.")
    owner, resolved, missing = config["owner"], {}, []
    steps = select(config, args.package, args.ui, args.service)
    if not steps:
        print("Nothing chosen: nothing will be deployed.")
    for component, version in steps:
        if version == "skip":
            print(f"{component}: skip (release/ plan file)")
            continue
        info = config["components"][component]
        if version == "latest":
            sha, source = latest_commit(owner, info["repo"], args.ref), f"latest of {args.ref}"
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
    target = "k3s" if args.deploy_mode == "kube" else f"Docker, vm_target {args.vm_target}"
    print(f"Deploying to {target}:")
    to_deploy, missing = [], []
    for number, (component, version) in enumerate(resolved.items(), 1):
        if component not in config["components"] or not (SHA.fullmatch(version) or SEMVER.fullmatch(version)):
            raise ReleaseError(f"No version was resolved for {component}. Run the workflow again.")
        info = config["components"][component]
        image = f"ghcr.io/{owner}/{info['repo']}"
        if not image_exists(owner, info["repo"], version):
            missing.append(component)
            print(f"  {number}. {component:<16} {short(version):<8} IMAGE MISSING")
            continue
        if args.deploy_mode == "kube":
            current = running_image(info["deployment"])
            tag = current[len(image) + 1:] if current.startswith(image + ":") else current
            status = "new" if not current else (
                "same version, redeploy" if current == f"{image}:{version}" else "update")
            print(f"  {number}. {component:<16} now {short(tag) if tag else 'not deployed':<12} -> "
                  f"{short(version):<8} {status}")
        else:
            print(f"  {number}. {component:<16} -> {short(version)}")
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
    for choice in ("--package", "--ui", "--service"):
        p.add_argument(choice, default="none")
    p.add_argument("--ref", default="dev")
    p.add_argument("--deploy-mode", choices=["kube", "normal"], default="kube")
    p.add_argument("--vm-target", default="auto")
    p = commands.add_parser("plan")
    p.add_argument("--resolved", required=True, help="JSON {component: version} from resolve")
    p.add_argument("--deploy-mode", choices=["kube", "normal"], default="kube")
    p.add_argument("--vm-target", default="auto")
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
