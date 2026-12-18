"""Dispatch a protected-main release without touching the caller's checkout."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\Z")
VERSION = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\Z")
SHA = re.compile(r"[0-9a-f]{40}\Z")


class ReleaseError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise ReleaseError(message)


def run(root, *args, input=None):
    result = subprocess.run(args, cwd=root, input=input, capture_output=True)
    if result.returncode:
        raise ReleaseError(f"{shlex.join(args)} failed\n{result.stderr.decode(errors='replace').strip()}")
    return result.stdout


def git(root, *args):
    return run(root, "git", "--no-pager", *args).decode().strip()


def blob(root, sha, path):
    return run(root, "git", "show", f"{sha}:{path}")


def version_field(raw):
    fields = re.findall(rb"^version: ([^\r\n]+)\r?$", raw, re.M)
    require(len(fields) == 1, "Expected exactly one top-level version scalar")
    value = fields[0].decode("ascii", errors="replace")
    require(VERSION.fullmatch(value), f"Invalid semantic version {value!r}")
    return value


def bump_version(version, bump):
    require(VERSION.fullmatch(version), f"Invalid semantic version {version!r}")
    require(bump in {"major", "minor", "patch"}, "BUMP must be major, minor or patch")
    major, minor, patch = map(int, version.split("."))
    return {
        "major": f"{major + 1}.0.0",
        "minor": f"{major}.{minor + 1}.0",
        "patch": f"{major}.{minor}.{patch + 1}",
    }[bump]


def replace_version(raw, target):
    current = version_field(raw)
    require(VERSION.fullmatch(target), "Invalid target version")
    return re.sub(rb"(?m)^(version: )" + re.escape(current.encode()) + rb"(\r?)$",
                  lambda m: m[1] + target.encode() + m[2], raw, count=1)


@dataclass(frozen=True)
class ReleaseBump:
    plugin: str
    previous_version: str
    target_version: str

    def __post_init__(self):
        require(NAME.fullmatch(self.plugin), "Invalid plugin name")
        require(VERSION.fullmatch(self.previous_version) and VERSION.fullmatch(self.target_version),
                "Invalid semantic version")
        require(self.target_version in {bump_version(self.previous_version, b) for b in ("major", "minor", "patch")},
                "Expected one major, minor or patch bump")

    @property
    def source(self):
        return f"src/plugins/{self.plugin}/plugin.yaml"

    @property
    def tag(self):
        return f"{self.plugin}/v{self.target_version}"

    @property
    def branch(self):
        return f"release/{self.plugin}-v{self.target_version}"


def repository(root):
    value = run(root, "gh", "repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner").decode().strip()
    require(re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", value), "Invalid GitHub repository")
    return value


def gh_api(root, repo, path, *, missing=False, method=None, token=None, **fields):
    args = ["gh", "api", f"repos/{repo}/{path}"]
    if method:
        args += ["--method", method]
    for key, value in fields.items():
        args += ["-F" if isinstance(value, (bool, int)) else "-f",
                 f"{key}={str(value).lower() if isinstance(value, bool) else value}"]
    result = subprocess.run(args, cwd=root, capture_output=True,
                            env=None if token is None else {**os.environ, "GH_TOKEN": token})
    if missing and result.returncode and b"HTTP 404" in result.stderr:
        return None
    require(result.returncode == 0, f"gh api {path} failed\n{result.stderr.decode(errors='replace')}")
    return json.loads(result.stdout) if result.stdout.strip() else None


def write_release_summary(text: str) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as summary:
            summary.write(text + "\n")
    except OSError as exc:
        print(f"warning: could not write release summary: {exc}", file=sys.stderr)


def open_release(plugin, bump, root=ROOT):
    require(NAME.fullmatch(plugin), "Invalid PLUGIN")
    require(bump in {"major", "minor", "patch"}, "BUMP must be major, minor or patch")
    git(root, "fetch", "origin", "refs/heads/main:refs/remotes/origin/main")
    base = git(root, "rev-parse", "origin/main")
    require("tools/reconcile_release.py" in git(root, "ls-tree", "-r", "--name-only", base).splitlines(),
            "origin/main does not support App releases yet. Deploy PR2 and finish App setup first.")
    version_field(blob(root, base, f"src/plugins/{plugin}/plugin.yaml"))
    repo = repository(root)
    run(root, "gh", "workflow", "run", "release.yml", "--repo", repo, "--ref", "main",
        "-f", f"plugin={plugin}", "-f", f"bump={bump}")
    return (f"Dispatched Prepare release on main for {plugin} ({bump}). "
            f"Find this request at https://github.com/{repo}/actions/workflows/release.yml. "
            "The run summary links its prepared PR. Re-run that run after a failure, not make release.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plugin", required=True)
    parser.add_argument("--bump", required=True, choices=("major", "minor", "patch"))
    args = parser.parse_args()
    try:
        print(open_release(args.plugin, args.bump))
    except (ReleaseError, OSError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
