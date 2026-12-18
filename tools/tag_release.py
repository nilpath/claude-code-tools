"""Tag and publish only the exact, live-authorized release."""

from __future__ import annotations

from hashlib import sha256
from http.client import HTTPSConnection
import json
import os
import subprocess
import time
from urllib.parse import quote

from open_release import ROOT, SHA, ReleaseError, blob, gh_api, git, repository, require, write_release_summary
from prepare_release import changelog_offset, pages, release_request


def existing_release(root, repo, tag):
    matches = [release for release in pages(root, repo, "releases") if release["tag_name"] == tag]
    require(len(matches) <= 1, f"Multiple releases use tag {tag}; inspect them before retrying")
    return matches[0] if matches else None


def upload_asset(repo, release_id, name, content):
    connection = HTTPSConnection("uploads.github.com", timeout=60)
    try:
        connection.request("POST", f"/repos/{repo}/releases/{release_id}/assets?name={name}",
                           body=content, headers={
                               "Authorization": "Bearer " + os.environ["GH_TOKEN"],
                               "Content-Type": "application/octet-stream",
                               "User-Agent": "nilpath-release",
                           })
        response = connection.getresponse()
        require(response.status == 201, f"Upload failed for {name}: HTTP {response.status}")
    finally:
        connection.close()


def verify_download(url, digest, size):
    deadline = time.monotonic() + 60
    while (remaining := deadline - time.monotonic()) > 0.001:
        result = subprocess.run(
            ["curl", "-q", "--proto", "=https", "--proto-redir", "=https", "--location",
             "--fail", "--silent", "--max-time", f"{min(30, remaining):.3f}",
             "--max-filesize", str(size), url],
            env={}, capture_output=True,
        )
        if result.returncode == 0:
            require(sha256(result.stdout).hexdigest() == digest, f"Public runtime digest mismatch: {url}")
            return
        time.sleep(max(0, min(2, deadline - time.monotonic())))
    raise ReleaseError(f"Anonymous download failed for {url}. Re-run this release job.")


def tag_release(pr_number, merge_sha, *, artifacts: dict[str, bytes], resume=False, root=ROOT, validate=None):
    require(validate is not None, "Publication requires the reconciler's live authorization")
    validate()
    require(SHA.fullmatch(merge_sha), "Expected an exact merge commit SHA")
    repo = repository(root)
    pr = gh_api(root, repo, f"pulls/{pr_number}")
    require(pr["merged"] and pr["merge_commit_sha"] == merge_sha, "PR does not identify this merged commit")
    require(pr["base"]["ref"] == "main"
            and pr["base"]["repo"]["full_name"] == repo and pr["head"]["repo"]["full_name"] == repo,
            "Expected a same-repository release merged to main")
    git(root, "fetch", "--no-tags", "origin", merge_sha, pr["head"]["sha"])
    parents = git(root, "show", "-s", "--format=%P", merge_sha).split()
    require(len(parents) == 1, "Expected a squash merge with one parent")
    base = parents[0]
    require(git(root, "rev-parse", f"{merge_sha}^{{tree}}")
            == git(root, "rev-parse", pr["head"]["sha"] + "^{tree}"), "Merge differs from the reviewed PR tree")
    release = release_request(root, base, merge_sha)
    require(pr["head"]["ref"] == release.branch, "Not a release request branch")
    old = blob(root, base, "CHANGELOG.md")
    reviewed = blob(root, merge_sha, "CHANGELOG.md")
    offset = changelog_offset(old)
    prefix = old[:offset] + f"## {release.tag}\n\n".encode()
    suffix = old[offset:]
    require(reviewed.startswith(prefix) and reviewed.endswith(suffix), "Missing reviewed release notes or changed changelog history")
    notes = reviewed[len(prefix):len(reviewed) - len(suffix)].decode().strip()
    require(notes, "Empty reviewed release notes")
    tag_path = "git/ref/tags/" + quote(release.tag, safe="")
    require(bool(artifacts) == (release.plugin == "nstack"), "Unexpected or missing runtime artifacts")
    pins = {}
    if release.plugin == "nstack":
        from buildkit.native import runtime_pins

        pins = runtime_pins(artifacts)
    names = {f"nstack-{target}": target for target in pins}

    def verify_release(found, *, allow_starter=False):
        require(isinstance(found, dict) and type(found.get("id")) is int and found["id"] > 0
                and found.get("tag_name") == release.tag and found.get("target_commitish") == merge_sha
                and found.get("name") == release.tag and found.get("body") == notes
                and found.get("prerelease") is False and isinstance(found.get("draft"), bool)
                and isinstance(found.get("assets"), list),
                "Conflicting or edited release. No release text or assets will be overwritten.")
        missing = set(names)
        ids = set()
        for asset in found["assets"]:
            require(isinstance(asset, dict) and isinstance(asset.get("name"), str)
                    and asset["name"] in missing and type(asset.get("id")) is int
                    and asset["id"] > 0 and asset["id"] not in ids
                    and asset.get("label") in (None, "") and type(asset.get("size")) is int,
                    "Unexpected or corrupt runtime asset metadata")
            name = asset["name"]
            if allow_starter and found["draft"] and asset.get("state") == "starter":
                require(asset["size"] == 0 and asset.get("digest") is None,
                        f"Unexpected or corrupt runtime placeholder: {name}")
                allow_starter = False
            else:
                require(asset.get("state") == "uploaded" and asset["size"] == len(artifacts[names[name]])
                        and asset.get("digest") == "sha256:" + pins[names[name]],
                        f"Unexpected or corrupt runtime asset: {name}")
            missing.remove(name)
            ids.add(asset["id"])
        require(found["draft"] or not missing, "Incomplete published release. Assets will not be changed.")
        return missing

    def verify_tag(ref):
        obj = ref["object"]
        for _ in range(10):
            if obj["type"] != "tag":
                break
            obj = gh_api(root, repo, f"git/tags/{obj['sha']}")["object"]
        require(obj["type"] == "commit" and obj["sha"] == merge_sha,
                f"Tag {release.tag} already points elsewhere. It will not be moved.")

    found = existing_release(root, repo, release.tag)
    starter = None
    if found is not None:
        verify_release(found, allow_starter=resume)
        starter = next((asset for asset in found["assets"] if asset["state"] == "starter"), None)
    existing = gh_api(root, repo, tag_path, missing=True)
    if existing is None:
        require(found is None, "Existing release has no matching tag")
        validate()
        try:
            gh_api(root, repo, "git/refs", ref="refs/tags/" + release.tag, sha=merge_sha)
        except ReleaseError:
            existing = gh_api(root, repo, tag_path, missing=True)
            if existing is None:
                raise
    verify_tag(existing or gh_api(root, repo, tag_path))
    if found is None:
        validate()
        verify_tag(gh_api(root, repo, tag_path))
        try:
            found = gh_api(root, repo, "releases", tag_name=release.tag, target_commitish=merge_sha,
                           name=release.tag, body=notes, draft=True, prerelease=False)
        except ReleaseError:
            found = existing_release(root, repo, release.tag)
            if found is None:
                raise
        verify_release(found)
    path = f"releases/{found['id']}"

    def read_release(*, allow_starter=False):
        current = gh_api(root, repo, path)
        missing = verify_release(current, allow_starter=allow_starter)
        require(current["id"] == found["id"], "Release identity changed")
        return current, missing

    if starter is not None:
        asset_path = f"releases/assets/{starter['id']}"
        asset = gh_api(root, repo, asset_path)
        require(json.dumps(asset, sort_keys=True) == json.dumps(starter, sort_keys=True),
                "Runtime placeholder changed")
        validate()
        verify_tag(gh_api(root, repo, tag_path))
        current, _ = read_release(allow_starter=True)
        require(current["draft"] and current["assets"] == found["assets"], "Release draft changed")
        gh_api(root, repo, asset_path, method="DELETE")

    published = False
    if found["draft"]:
        current, missing = read_release()
        if starter is not None:
            require(current["draft"] and starter["name"] in missing, "Runtime placeholder was not removed")
        for name in sorted(missing):
            validate()
            verify_tag(gh_api(root, repo, tag_path))
            current, remaining = read_release()
            require(name in remaining and current["draft"], "Release draft changed")
            upload_asset(repo, found["id"], name, artifacts[names[name]])
        validate()
        verify_tag(gh_api(root, repo, tag_path))
        current, remaining = read_release()
        require(not remaining, "Incomplete draft. Re-run this release job.")
        if current["draft"]:
            gh_api(root, repo, path, method="PATCH", draft=False)
            published = True

    def public_release():
        verify_tag(gh_api(root, repo, tag_path))
        current, _ = read_release()
        require(not current["draft"], "Publication did not complete. Re-run this release job.")
        return current

    found = public_release()
    for name, target in names.items():
        url = f"https://github.com/{repo}/releases/download/{release.tag}/{name}"
        verify_download(url, pins[target], len(artifacts[target]))
        print(json.dumps({"pr": pr_number, "url": url, "sha256": pins[target], "decision": "verified"}))
    if names:
        public_release()
    outcome = "Published and verified" if published else "Verified existing release"
    summary = (
        f"### {outcome} · PR #{pr_number}\n\n"
        f"[{release.tag}](https://github.com/{repo}/releases/tag/{release.tag}) · Squash `{merge_sha}`"
    )
    if names:
        summary += f"\n\n{len(names)} runtime downloads verified."
    write_release_summary(summary)
    return found["html_url"]
