#!/usr/bin/env python3
"""Build numbers: gives each new image a version tag such as 1.1.0, 1.2.0, ... (docs/deploy.md).

The number is only a second tag on an image already in the registry (nothing is rebuilt). The minor
goes up by one for every new image of an app; the major comes from first_version in
release/components.yml. An image that already has a version keeps it.

  assign --component auth-service --tag <commit sha | homelab>
  assign --resolved '{"auth-service": "<commit sha>", ...}'      (used by homelab-deploy-apps)
  release --shas '{...}' --versions '{...}' --failed "..."       (after a successful deploy: tag + Release)

Run only from homelab-* workflows that share a concurrency group, so two runs cannot pick the same
number. Needs GITHUB_TOKEN with packages: write.

Each numbered commit also gets a commit status "homelab/build" with the number, so it shows next to
the commit in the app repo's commit list. That needs COMMIT_STATUS_TOKEN (the workflow passes the secret
DEARLAVION_PAT, or SOURCE_REPO_TOKEN) with write access to commit statuses on the app repos; without
it a warning is printed and nothing else changes. After the deploy, "release" creates the GitHub Release
v1.2.0 (which also creates the tag) on each deployed commit; that needs contents: write on the app repos.
"""
import argparse
import base64
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

import release as r

SEMVER = r.SEMVER


def parse(version):
    return tuple(int(part) for part in version.split("."))


class Registry:
    """The few registry calls needed, for one image on ghcr.io."""

    def __init__(self, owner, repo, push=False):
        self.name = f"{owner}/{repo}"
        if push:   # only the workflow's own token is allowed to write
            user, token = os.environ.get("GITHUB_ACTOR"), os.environ.get("GITHUB_TOKEN")
        else:
            user, token = os.environ.get("GHCR_USER"), os.environ.get("GHCR_TOKEN")
            if not (user and token):
                user, token = os.environ.get("GITHUB_ACTOR"), os.environ.get("GITHUB_TOKEN")
        headers = {}
        if user and token:
            headers["Authorization"] = "Basic " + base64.b64encode(f"{user}:{token}".encode()).decode()
        scope = "pull,push" if push else "pull"
        body, _ = self._call(f"https://ghcr.io/token?service=ghcr.io&scope=repository:{self.name}:{scope}", headers)
        self.bearer = json.loads(body)["token"]

    def _call(self, url, headers, method="GET", data=None):
        request = urllib.request.Request(url, headers={"User-Agent": "homelab-deploy", **headers},
                                         method=method, data=data)
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.read(), response.headers
        except urllib.error.HTTPError as error:
            if error.code == 404:
                raise KeyError(url) from error
            raise r.ReleaseError(
                f"ghcr.io/{self.name}: {method} failed (HTTP {error.code}). The homelab repo needs Write "
                "access to this package (docs/ci-setup.md).") from error

    def _headers(self, **more):
        return {"Authorization": f"Bearer {self.bearer}", **more}

    def tags(self):
        url, found = f"https://ghcr.io/v2/{self.name}/tags/list?n=1000", []
        while url:
            body, headers = self._call(url, self._headers())
            found += json.loads(body).get("tags") or []
            following = re.search(r'<([^>]+)>;\s*rel="next"', headers.get("Link") or "")
            url = urllib.parse.urljoin("https://ghcr.io", following.group(1)) if following else None
        return found

    def digest(self, tag):
        _, headers = self._call(f"https://ghcr.io/v2/{self.name}/manifests/{tag}",
                                self._headers(Accept=r.MANIFEST_TYPES), method="HEAD")
        return headers.get("Docker-Content-Digest")

    def manifest(self, tag):
        body, headers = self._call(f"https://ghcr.io/v2/{self.name}/manifests/{tag}",
                                   self._headers(Accept=r.MANIFEST_TYPES))
        return body, headers.get("Content-Type"), headers.get("Docker-Content-Digest")

    def tag(self, tag, body, content_type):
        self._call(f"https://ghcr.io/v2/{self.name}/manifests/{tag}",
                   self._headers(**{"Content-Type": content_type}), method="PUT", data=body)


def version_tags(tags):
    """Version tags only, newest first."""
    return sorted((t for t in tags if SEMVER.fullmatch(t)), key=parse, reverse=True)


def version_of(registry, digest, tags):
    """The version already given to the image with this digest, or None."""
    return next((t for t in version_tags(tags) if registry.digest(t) == digest), None)


def next_version(tags, first):
    """Minor + 1 from the highest version with the same major; `first` when there is none yet."""
    start = parse(first)
    same_major = [parse(t) for t in version_tags(tags) if parse(t)[0] == start[0]]
    if not same_major:
        return first
    highest = max(same_major)
    return "%d.%d.%d" % max((highest[0], highest[1] + 1, 0), start)


def assign(config, component, ref):
    if component not in config["components"]:
        raise r.ReleaseError(f"Unknown component '{component}' (release/components.yml).")
    if SEMVER.fullmatch(ref):
        print(f"{component}: {ref} (pinned)")
        return ref
    info = config["components"][component]
    first = str(info.get("first_version", config["first_version"]))
    if not SEMVER.fullmatch(first):
        raise r.ReleaseError(f"first_version must look like 1.1.0, got '{first}'.")
    registry = Registry(config["owner"], info["repo"], push=True)
    try:
        body, content_type, digest = registry.manifest(ref)
    except KeyError:
        raise r.ReleaseError(f"{component}: no image tagged {ref} in the registry.") from None
    tags = registry.tags()
    existing = version_of(registry, digest, tags)
    if existing:
        print(f"{component}: {existing} (this image already has it)")
        return existing
    version = next_version(tags, first)
    registry.tag(version, body, content_type)
    if registry.digest(version) != digest:
        raise r.ReleaseError(f"{component}: tag {version} does not point at the expected image.")
    print(f"{component}: {version} (new, for {r.short(ref)})")
    return version


def mark_commit(config, component, sha, version):
    """Shows the build number next to the commit in the app repo (a commit status)."""
    token = os.environ.get("COMMIT_STATUS_TOKEN")
    if not token:
        print(f"::warning::{component}: no DEARLAVION_PAT (or SOURCE_REPO_TOKEN) secret in the homelab repo, "
              f"so build {version} is not shown on the commit.")
        return
    repo = config["components"][component]["repo"]
    run = "{}/{}/actions/runs/{}".format(os.environ.get("GITHUB_SERVER_URL", "https://github.com"),
                                        os.environ.get("GITHUB_REPOSITORY", ""), os.environ.get("GITHUB_RUN_ID", ""))
    body = json.dumps({"state": "success", "context": "homelab/build", "description": f"Build {version}",
                       "target_url": run}).encode()
    request = urllib.request.Request(
        f"https://api.github.com/repos/{config['owner']}/{repo}/statuses/{sha}", data=body, method="POST",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                 "Content-Type": "application/json", "User-Agent": "homelab-deploy"})
    try:
        urllib.request.urlopen(request, timeout=30).read()
        print(f"{component}: build {version} shown on commit {r.short(sha)}")
    except (urllib.error.URLError, OSError) as error:
        print(f"::warning::{component}: could not show build {version} on commit {r.short(sha)} ({error}). "
              "DEARLAVION_PAT needs write access to commit statuses on the app repo.")


def publish_release(config, component, sha, version):
    """Creates the GitHub Release v<version> (and its tag) on the deployed commit in the app repo."""
    token = os.environ.get("COMMIT_STATUS_TOKEN")
    if not token:
        print(f"::warning::{component}: no DEARLAVION_PAT secret, so release v{version} was not created.")
        return
    repo = config["components"][component]["repo"]
    run = "{}/{}/actions/runs/{}".format(os.environ.get("GITHUB_SERVER_URL", "https://github.com"),
                                        os.environ.get("GITHUB_REPOSITORY", ""), os.environ.get("GITHUB_RUN_ID", ""))
    body = json.dumps({"tag_name": f"v{version}", "target_commitish": sha, "name": f"Build {version}",
                       "body": f"Deployed by homelab-deploy-apps: {run}", "generate_release_notes": True}).encode()
    request = urllib.request.Request(
        f"https://api.github.com/repos/{config['owner']}/{repo}/releases", data=body, method="POST",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                 "Content-Type": "application/json", "User-Agent": "homelab-deploy"})
    try:
        urllib.request.urlopen(request, timeout=30).read()
        print(f"{component}: release v{version} created on commit {r.short(sha)}")
    except urllib.error.HTTPError as error:
        if error.code == 422:
            print(f"{component}: release v{version} already exists, nothing to do")
        else:
            print(f"::warning::{component}: could not create release v{version} (HTTP {error.code}). "
                  "DEARLAVION_PAT needs write access to contents on the app repo.")
    except (urllib.error.URLError, OSError) as error:
        print(f"::warning::{component}: could not create release v{version} ({error})")


def publish(shas, versions, failed):
    """A release for every deployed component that has a commit; never fails the run."""
    try:
        config = r.load_config()
    except r.ReleaseError as error:
        print(f"::warning::{error}")
        return 0
    for component, version in versions.items():
        sha = shas.get(component, "")
        if component in failed:
            print(f"{component}: not deployed, no release")
        elif not r.SHA.fullmatch(sha):
            print(f"{component}: {version} was pinned (no commit), no release")
        else:
            publish_release(config, component, sha, version)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("assign")
    p.add_argument("--component")
    p.add_argument("--tag")
    p.add_argument("--resolved", help="JSON {component: commit sha or version}")
    q = commands.add_parser("release", help="create the v<version> GitHub Release after a deploy")
    q.add_argument("--shas", required=True, help="JSON {component: commit sha}")
    q.add_argument("--versions", required=True, help="JSON {component: build number}")
    q.add_argument("--failed", default="", help="components that failed or were not run")
    args = parser.parse_args(argv)
    if args.command == "release":
        return publish(json.loads(args.shas), json.loads(args.versions), args.failed.split())
    if bool(args.resolved) == bool(args.component and args.tag):
        parser.error("give either --resolved, or --component and --tag")
    wanted = json.loads(args.resolved) if args.resolved else {args.component: args.tag}
    try:
        config = r.load_config()
        versions = {component: assign(config, component, ref) for component, ref in wanted.items()}
    except r.ReleaseError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    for component, ref in wanted.items():
        if r.SHA.fullmatch(ref):
            mark_commit(config, component, ref, versions[component])
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as out:
            out.write(f"resolved={json.dumps(versions)}\n")
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as out:
            out.write("| App | Build number |\n|---|---|\n"
                      + "".join(f"| {c} | `{v}` |\n" for c, v in versions.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
