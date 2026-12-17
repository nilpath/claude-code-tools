"""Tag and publish only the exact, live-authorized release."""

from __future__ import annotations

from urllib.parse import quote

from open_release import ROOT, SHA, ReleaseError, blob, gh_api, git, repository, require
from prepare_release import changelog_offset, pages, release_request


def existing_release(root, repo, tag):
    matches = [release for release in pages(root, repo, "releases") if release["tag_name"] == tag]
    require(len(matches) <= 1, f"Multiple releases use tag {tag}; inspect them before retrying")
    return matches[0] if matches else None


def tag_release(pr_number, merge_sha, *, root=ROOT, validate=None):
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

    def verify_release(found):
        require(found["tag_name"] == release.tag and found["target_commitish"] == merge_sha
                and found["name"] == release.tag and found["body"] == notes
                and found["prerelease"] is False and found.get("assets") == [],
                "Conflicting or edited release. No release text or assets will be overwritten.")

    def verify_tag(ref):
        obj = ref["object"]
        for _ in range(10):
            if obj["type"] != "tag":
                break
            obj = gh_api(root, repo, f"git/tags/{obj['sha']}")["object"]
        require(obj["type"] == "commit" and obj["sha"] == merge_sha,
                f"Tag {release.tag} already points elsewhere. It will not be moved.")

    found = existing_release(root, repo, release.tag)
    if found is not None:
        verify_release(found)
    existing = gh_api(root, repo, tag_path, missing=True)
    if existing is None:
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
    if found["draft"]:
        current = gh_api(root, repo, f"releases/{found['id']}")
        verify_release(current)
        if current["draft"]:
            validate()
            verify_tag(gh_api(root, repo, tag_path))
            current = gh_api(root, repo, f"releases/{found['id']}")
            verify_release(current)
            found = (gh_api(root, repo, f"releases/{found['id']}", method="PATCH", draft=False)
                     if current["draft"] else current)
        else:
            found = current
        verify_release(found)
        require(not found["draft"], "Publication did not complete. Re-run this release job.")
    return found["html_url"]
