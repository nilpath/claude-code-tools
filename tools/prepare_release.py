"""Render one release from trusted base code, reading its candidate only as Git data."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import tomllib
from urllib.parse import quote

from open_release import (
    NAME, ROOT, SHA, ReleaseBump, ReleaseError, blob, bump_version, gh_api, git, replace_version,
    repository, require, run, version_field,
)

REGISTRIES = (".claude-plugin/marketplace.json", ".agents/plugins/marketplace.json",
              ".github/plugin/marketplace.json")
CLIENTS = ("claude", "copilot", "codex")


@contextmanager
def worktree(root, sha):
    with tempfile.TemporaryDirectory(prefix="nilpath-prepare-") as directory:
        work = Path(directory) / "work"
        git(root, "-c", "core.hooksPath=/dev/null", "worktree", "add", "--detach", str(work), sha)
        try:
            yield work
        finally:
            git(root, "worktree", "remove", "--force", str(work))


def release_request(root, base_sha, head_sha):
    require(SHA.fullmatch(base_sha) and SHA.fullmatch(head_sha), "Expected full commit SHAs")
    require(git(root, "merge-base", base_sha, head_sha) == base_sha,
            "Release is stale. Start from the latest main; do not rebase prepared output.")
    paths = git(root, "diff", "--name-only", "--no-renames", base_sha, head_sha).splitlines()
    sources = [p for p in paths if re.fullmatch(r"src/plugins/[a-z0-9-]+/plugin.yaml", p)]
    require(len(sources) == 1, "A release must bump exactly one plugin")
    source = sources[0]
    before, after = blob(root, base_sha, source), blob(root, head_sha, source)
    release = ReleaseBump(source.split("/")[2], version_field(before), version_field(after))
    require(after == replace_version(before, release.target_version), "Only the version scalar may change in plugin.yaml")
    allowed = {source, "README.md", "CHANGELOG.md", f"src/plugins/{release.plugin}/README.md", *REGISTRIES}
    require(all(p in allowed or any(p.startswith(f"dist/{client}/plugins/{release.plugin}/") for client in CLIENTS)
                for p in paths), "Release contains unrelated edits or executable candidate code")
    return release


def update_readmes(work, release):
    for path, pattern in (
        ("README.md", rb"(?m)^(\| \*\*" + release.plugin.encode() + rb"\*\* \| )([^\r\n|]+)( \|)"),
        (f"src/plugins/{release.plugin}/README.md", rb"(?m)^(Version: \*\*)([^*\r\n]+)(\*\*)"),
    ):
        target = work / path
        if not target.exists():
            require(path != "README.md", "Missing root README.md")
            continue
        raw = target.read_bytes()
        matches = list(re.finditer(pattern, raw))
        require(len(matches) == 1 if path == "README.md" else len(matches) <= 1,
                f"Missing or ambiguous current version in {path}")
        if matches:
            require(matches[0][2] == release.previous_version.encode(), f"Stale current version in {path}")
            target.write_bytes(re.sub(pattern, lambda m: m[1] + release.target_version.encode() + m[3], raw))


def release_anchor(root, base_sha, release):
    expected = f"{release.plugin}/v{release.previous_version}"
    tags = [tag for tag in git(root, "tag", "--list", f"{release.plugin}/v*").splitlines()
            if tag != release.tag]
    if expected in tags:
        anchor = git(root, "rev-parse", f"refs/tags/{expected}^{{commit}}")
    else:
        require(not tags, f"Missing previous tag {expected}; plugin tag history is inconsistent")
        data = tomllib.loads(blob(root, base_sha, ".release/baselines.toml").decode())
        anchor = data.get("baseline", {}).get(release.plugin, "")
        require(isinstance(anchor, str) and SHA.fullmatch(anchor), "Missing reviewed plugin baseline")
    require(git(root, "merge-base", anchor, base_sha) == anchor, "Release anchor is not an ancestor of the base")
    require(version_field(blob(root, anchor, release.source)) == release.previous_version,
            "Release anchor version does not match the previous source version")
    return anchor


def release_notes(root, base_sha, release):
    anchor = release_anchor(root, base_sha, release)
    require(run(root, "git-cliff", "--version").decode().strip() == "git-cliff 2.13.1",
            "Expected pinned git-cliff 2.13.1")
    args = ["git-cliff", f"{anchor}..{base_sha}", "--offline", "--no-exec",
            "--config", str(root / "cliff.toml"), "--ignore-tags", ".*", "--strip", "all"]
    for path in (f"src/plugins/{release.plugin}/**", "src/harnesses/**", "tools/buildkit/**",
                 "src/marketplace.yaml"):
        args += ["--include-path", path]
    notes = run(root, *args).decode().strip()
    return notes + "\n" if notes else "No shipped changes since the previous release.\n"


def registry_overlay(installed, generated):
    if isinstance(installed, dict) and isinstance(generated, dict):
        return {**installed, **{key: registry_overlay(installed.get(key), value)
                               for key, value in generated.items()}}
    return generated


def replace_registry_entry(raw, rendered, plugin):
    """Splice only the chosen JSON entry; leave every other entry and metadata byte alone."""
    decoder = json.JSONDecoder()
    text = raw.decode()
    original = json.loads(text)
    new = json.loads(rendered)
    entries = original["plugins"]
    require(len({e["name"] for e in entries}) == len(entries), "Duplicate installed registry plugin")
    selected = [e for e in new["plugins"] if e["name"] == plugin]
    require(len(selected) <= 1, "Duplicate generated registry plugin")
    position = text.index("{") + 1
    while True:
        position = re.compile(r"\s*").match(text, position).end()
        key, end = decoder.raw_decode(text, position)
        position = re.compile(r"\s*:\s*").match(text, end).end()
        if key == "plugins":
            start = position
            break
        _, position = decoder.raw_decode(text, position)
        position = re.compile(r"\s*,\s*").match(text, position).end()
    require(text[start] == "[", "Registry plugins must be an array")
    spans = []
    position = start + 1
    for entry in entries:
        position = re.compile(r"[\s,]*").match(text, position).end()
        _, end = decoder.raw_decode(text, position)
        spans.append((position, end))
        position = end
    chosen = next((i for i, e in enumerate(entries) if e["name"] == plugin), None)
    replacement = None
    if selected:
        replacement = registry_overlay(entries[chosen] if chosen is not None else {}, selected[0])
        replacement = json.dumps(replacement, indent=2, ensure_ascii=False).replace("\n", "\n    ")
    if chosen is not None:
        left, right = spans[chosen]
        if replacement is None:
            if chosen + 1 < len(spans):
                right = spans[chosen + 1][0]
            elif chosen:
                left = spans[chosen - 1][1]
            replacement = ""
        return (text[:left] + replacement + text[right:]).encode()
    if replacement is None:
        return raw
    position = spans[-1][1] if spans else start + 1
    return (text[:position] + (",\n    " if spans else "\n    ") + replacement + text[position:]).encode()


def changelog_offset(raw):
    match = re.search(rb"(?m)^## ", raw)
    require(match is not None, "CHANGELOG.md must contain an existing second-level section")
    return match.start()


def render_release(work, base_sha, release) -> dict[str, bytes]:
    sys.path.insert(0, str(ROOT / "tools/buildkit/src"))
    from buildkit.build import build
    from buildkit.native import runtime_pins

    source = work / release.source
    source.write_bytes(replace_version(source.read_bytes(), release.target_version))
    update_readmes(work, release)
    changelog = work / "CHANGELOG.md"
    old = changelog.read_bytes()
    offset = changelog_offset(old)
    section = f"## {release.tag}\n\n".encode() + release_notes(work, base_sha, release).encode() + b"\n"
    changelog.write_bytes(old[:offset] + section + old[offset:])
    with tempfile.TemporaryDirectory(prefix="nilpath-render-") as directory:
        output = Path(directory)
        result = build(work, out_root=output, native={release.plugin})
        artifacts = result.artifacts.get(release.plugin, {})
        if release.plugin == "nstack":
            require(artifacts, "Missing nstack runtime artifacts")
            runtime_pins(artifacts)
        for client in CLIENTS:
            relative = f"dist/{client}/plugins/{release.plugin}"
            target = work / relative
            if target.exists():
                shutil.rmtree(target)
            if (output / relative).exists():
                shutil.copytree(output / relative, target)
        for registry in REGISTRIES:
            target = work / registry
            target.write_bytes(replace_registry_entry(target.read_bytes(), (output / registry).read_bytes(), release.plugin))
    return artifacts


def pages(root, repo, path, key=None):
    result = []
    for page in range(1, 101):
        data = gh_api(root, repo, f"{path}{'&' if '?' in path else '?'}per_page=100&page={page}")
        batch = data[key] if key else data
        require(isinstance(batch, list) and len(batch) <= 100, "Invalid or incomplete API page")
        result.extend(batch)
        if key and len(result) >= data["total_count"]:
            require(len(result) == data["total_count"], "API result count changed")
            return result
        if len(batch) < 100:
            require(not key, "Incomplete API result list")
            return result
    raise ReleaseError("API pagination limit exceeded")


def timestamp(value):
    require(isinstance(value, str), "Missing live timestamp")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    require(parsed.tzinfo is not None, "Timestamp must include a timezone")
    return parsed


def branch_creation(root, repo, branch, head, actor, *, pr=None):
    ref = "refs/heads/" + branch
    activities = pages(root, repo, f"activity?ref={quote(ref, safe='')}&direction=desc")
    cutoff = timestamp(pr["merged_at"]) if pr and pr["merged"] else None
    relevant = []
    for item in activities:
        require(item["ref"] == ref, "Activity belongs to another branch")
        when = timestamp(item["timestamp"])
        if cutoff is None or when <= cutoff:
            relevant.append((when, item))
    creations = [(when, item) for when, item in relevant if item["activity_type"] == "branch_creation"]
    require(creations, "Missing App branch creation evidence")
    created, creation = max(creations, key=lambda entry: entry[0])
    require(creation["actor"]["login"] == actor and creation["actor"]["type"] == "Bot"
            and creation["before"] == "0" * 40 and creation["after"] == head,
            "Branch must be created by the configured App from zeros to the exact head")
    require(not any(item is not creation and when >= created
                    and item["activity_type"] in {"push", "force_push", "branch_creation", "branch_deletion"}
                    for when, item in relevant),
            "Release branch changed after creation, including a same-SHA push")
    if pr:
        require(created <= timestamp(pr["created_at"]), "App branch creation must predate the PR")
    return created


def require_unpublished(root, repo, tag):
    require(gh_api(root, repo, "git/ref/tags/" + quote(tag, safe=""), missing=True) is None,
            f"Tag {tag} already exists. Nothing was overwritten.")
    require(not any(item["tag_name"] == tag for item in pages(root, repo, "releases")),
            "Target release already exists. Nothing was overwritten.")


def expected_tree(root, base_sha, release):
    with worktree(root, base_sha) as work:
        artifacts = render_release(work, base_sha, release)
        git(work, "add", "--all")
        return git(work, "write-tree"), artifacts


def verify_tree(root, base_sha, head_sha, release):
    tree, artifacts = expected_tree(root, base_sha, release)
    require(git(root, "rev-parse", f"{head_sha}^{{tree}}") == tree,
            "Release is not prepared yet or differs from the exact protected render")
    return artifacts


def prepare_release(base_sha, head_sha, check_only=True, *, root=ROOT, head_ref=None):
    require(check_only, "Preparation pushes were removed. Use the protected dispatch.")
    release = release_request(root, base_sha, head_sha)
    require(head_ref is None or head_ref == release.branch, "Invalid release branch")
    verify_tree(root, base_sha, head_sha, release)
    return release


def app_pr(pr, repo, actor, release):
    require(pr["user"]["login"] == actor and pr["user"]["type"] == "Bot",
            "Release PR must be authored by the configured App")
    require(not pr["draft"] and pr["base"]["ref"] == "main"
            and pr["head"]["ref"] == release.branch
            and pr["base"]["repo"]["full_name"] == repo
            and pr["head"]["repo"]["full_name"] == repo, "Invalid App release PR")


def app_commit(root, repo, head, base, actor):
    require(SHA.fullmatch(head) and SHA.fullmatch(base), "Expected full commit SHAs")
    data = gh_api(root, repo, f"commits/{head}")
    require([parent["sha"] for parent in data["parents"]] == [base],
            "Expected one prepared App commit on the original protected base")
    require(all(data.get(key) and data[key]["login"] == actor and data[key]["type"] == "Bot"
                for key in ("author", "committer")), "Prepared commit must identify the configured App")
    return data


def open_release_pr(plugin, bump, base_sha, actor, user_id, *, root=ROOT):
    require(SHA.fullmatch(base_sha), "Expected the original dispatch base SHA")
    require(isinstance(plugin, str) and NAME.fullmatch(plugin), "Invalid PLUGIN")
    require(re.fullmatch(r"[a-z0-9-]+\[bot\]", actor) and str(user_id).isdigit(), "Invalid App identity")
    previous = version_field(blob(root, base_sha, f"src/plugins/{plugin}/plugin.yaml"))
    release = ReleaseBump(plugin, previous, bump_version(previous, bump))
    repo = repository(root)
    tree, _ = expected_tree(root, base_sha, release)
    history = pages(root, repo, f"pulls?state=all&head={quote(repo.split('/')[0] + ':' + release.branch, safe='')}&base=main")
    history = [gh_api(root, repo, f"pulls/{pr['number']}") for pr in history]
    prs = [pr for pr in history if pr["state"] == "open" or pr["merged"]]
    require(len(prs) <= 1, "Conflicting release PRs. Retire the old request explicitly.")
    remote = git(root, "ls-remote", "--heads", "origin", f"refs/heads/{release.branch}")
    if prs:
        pr = prs[0]
        app_pr(pr, repo, actor, release)
        head = pr["head"]["sha"]
        app_commit(root, repo, head, base_sha, actor)
        branch_creation(root, repo, release.branch, head, actor, pr=pr)
        git(root, "fetch", "--no-tags", "origin", head)
        require(git(root, "rev-parse", head + "^{tree}") == tree, "Conflicting release tree")
        if not pr["merged"]:
            require(remote.split()[0] == head if remote else False, "Release branch changed or disappeared")
            require(gh_api(root, repo, "git/ref/heads/main")["object"]["sha"] == base_sha,
                    "main advanced. Retire this stale request and dispatch a fresh release.")
            require_unpublished(root, repo, release.tag)
        return pr["html_url"]
    require(not remote or all(pr["head"]["sha"] != remote.split()[0] for pr in history),
            "Closed request branch must be explicitly retired before a fresh dispatch")
    require_unpublished(root, repo, release.tag)
    require(gh_api(root, repo, "git/ref/heads/main")["object"]["sha"] == base_sha,
            "main advanced. Dispatch a fresh request from main.")
    if remote:
        head = remote.split()[0]
        app_commit(root, repo, head, base_sha, actor)
        git(root, "fetch", "--no-tags", "origin", head)
        require(git(root, "rev-parse", head + "^{tree}") == tree, "Conflicting release branch")
    else:
        head = run(root, "git", "-c", f"user.name={actor}", "-c",
                   f"user.email={user_id}+{actor}@users.noreply.github.com",
                   "commit-tree", tree, "-p", base_sha,
                   input=f"chore({plugin}): release v{release.target_version}\n".encode()).decode().strip()
        require(gh_api(root, repo, "git/ref/heads/main")["object"]["sha"] == base_sha,
                "main advanced before push. Dispatch a fresh request.")
        git(root, "-c", "core.hooksPath=/dev/null", "push", "origin",
            f"--force-with-lease=refs/heads/{release.branch}:", f"{head}:refs/heads/{release.branch}")
    require(gh_api(root, repo, "git/ref/heads/main")["object"]["sha"] == base_sha,
            "main advanced after push. Retire the stale branch before a fresh dispatch.")
    app_commit(root, repo, head, base_sha, actor)
    remote = git(root, "ls-remote", "--heads", "origin", f"refs/heads/{release.branch}")
    require(remote and remote.split()[0] == head, "Release branch changed before opening the PR")
    branch_creation(root, repo, release.branch, head, actor)
    require_unpublished(root, repo, release.tag)
    pr = gh_api(root, repo, "pulls", title=f"chore({plugin}): release v{release.target_version}",
                head=release.branch, base="main", draft=False,
                body=f"Release {release.tag}.\n\nProtected base `{base_sha}`. Prepared head `{head}`.\n"
                     "Review the complete output. One eligible human approval authorizes squash and publication.")
    app_pr(pr, repo, actor, release)
    require(pr["head"]["sha"] == head and pr["base"]["sha"] == base_sha
            and pr["state"] == "open" and not pr["merged"], "PR revision changed while opening")
    return pr["html_url"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-sha", required=True)
    parser.add_argument("--head-sha")
    parser.add_argument("--head-ref")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--plugin")
    parser.add_argument("--bump", choices=("major", "minor", "patch"))
    parser.add_argument("--open", action="store_true")
    parser.add_argument("--native-go-version", action="store_true",
                        help="Print the selected runtime's protected-base compiler pin, if any")
    args = parser.parse_args()
    try:
        if args.open:
            url = open_release_pr(args.plugin, args.bump, args.base_sha,
                                  os.environ["RELEASE_APP_BOT"], os.environ["RELEASE_APP_USER_ID"])
            print(url)
            if os.environ.get("GITHUB_STEP_SUMMARY"):
                with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as summary:
                    summary.write(f"Prepared release PR {url}\n")
            return
        if args.native_go_version:
            if args.plugin:
                previous = version_field(blob(ROOT, args.base_sha, f"src/plugins/{args.plugin}/plugin.yaml"))
                release = ReleaseBump(args.plugin, previous, bump_version(previous, args.bump))
            else:
                release = release_request(ROOT, args.base_sha, args.head_sha)
            require(args.head_ref is None or args.head_ref == release.branch, "Invalid release branch")
            module = f"src/plugins/{release.plugin}/runtime/go.mod"
            if git(ROOT, "ls-tree", args.base_sha, "--", module):
                sys.path.insert(0, str(ROOT / "tools/buildkit/src"))
                from buildkit.native import go_version
                print(go_version(blob(ROOT, args.base_sha, module).decode()))
            return
        release = prepare_release(args.base_sha, args.head_sha, args.check, head_ref=args.head_ref)
        print(f"Validated {release.tag}")
    except (ReleaseError, OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
