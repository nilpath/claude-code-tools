"""Reconcile a live App release from protected code, never from candidate artifacts."""

from __future__ import annotations

import argparse
from dataclasses import dataclass, replace
from hashlib import sha256
from http.client import HTTPSConnection
import json
import os
from pathlib import Path
import subprocess
import time
from urllib.parse import quote

from open_release import ROOT, SHA, ReleaseError, gh_api, git, repository, require
from prepare_release import (
    app_commit, app_pr, branch_creation, pages, release_request, require_unpublished, timestamp, verify_tree,
)
from tag_release import existing_release, tag_release


@dataclass(frozen=True)
class ReleaseIdentity:
    number: int
    base: str
    head: str
    actor: str
    merge: str | None = None


class Waiting(ReleaseError):
    pass


def reviewed(root, repo, identity, pr):
    pushed = branch_creation(root, repo, pr["head"]["ref"], identity.head, identity.actor, pr=pr)
    latest = {}
    decisions = []
    for review in pages(root, repo, f"pulls/{identity.number}/reviews"):
        state = review["state"]
        if state in {"PENDING", "COMMENTED"}:
            continue
        require(state in {"APPROVED", "CHANGES_REQUESTED", "DISMISSED"}, "Unknown review state")
        decisions.append(review)
    for review in sorted(decisions, key=lambda item: (timestamp(item["submitted_at"]), item["id"])):
        latest[review["user"]["login"]] = review
    approvals = []
    for login, review in latest.items():
        if review["user"]["type"] != "User" or login == identity.actor:
            continue
        permission = gh_api(root, repo, f"collaborators/{quote(login, safe='')}/permission")
        if review["state"] == "CHANGES_REQUESTED":
            if permission["permission"] in {"admin", "maintain", "write"}:
                raise Waiting("A current eligible review requests changes")
            continue
        if permission.get("role_name") not in {"maintain", "admin"}:
            continue
        if review["state"] != "APPROVED" or review["commit_id"] != identity.head:
            continue
        submitted = timestamp(review["submitted_at"])
        if (submitted <= pushed or submitted < timestamp(pr["created_at"])
                or (pr["merged"] and submitted >= timestamp(pr["merged_at"]))):
            continue
        approvals.append(login)
    if not approvals:
        raise Waiting("Waiting for an eligible human approval of the final push")
    return sorted(approvals)


def ci_ready(root, repo, identity, pr):
    workflow = gh_api(root, repo, "actions/workflows/ci.yml")
    require(workflow["path"] == ".github/workflows/ci.yml" and workflow["state"] == "active",
            "Required CI workflow identity changed")
    runs = pages(root, repo, f"actions/workflows/{workflow['id']}/runs?event=pull_request"
                 f"&head_sha={identity.head}", "workflow_runs")
    merged = timestamp(pr["merged_at"]) if pr["merged"] else None
    eligible = [
        item for item in runs
        if item["workflow_id"] == workflow["id"] and item["event"] == "pull_request"
        and item["head_sha"] == identity.head and item["head_branch"] == pr["head"]["ref"]
        and item["head_repository"]["full_name"] == repo
        and (merged is None or timestamp(item["created_at"]) < merged)
    ]
    if not eligible:
        raise Waiting("Waiting for exact-head PR CI")
    current = max(eligible, key=lambda item: (timestamp(item["created_at"]), item["id"]))
    associations = current["pull_requests"]
    if associations:
        require(len(associations) == 1 and associations[0]["number"] == identity.number
                and associations[0]["head"]["sha"] == identity.head
                and associations[0]["base"]["ref"] == "main"
                and associations[0]["base"]["sha"] == identity.base,
                "CI belongs to a different PR revision or protected base")
    else:
        candidates = pages(root, repo, "pulls?state=all&base=main&head="
                           + quote(repo.split("/")[0] + ":" + pr["head"]["ref"], safe=""))
        matches = [item for item in candidates if item["head"]["sha"] == identity.head
                   and item["head"]["repo"]["full_name"] == repo
                   and item["user"]["login"] == identity.actor]
        require(len(matches) == 1 and matches[0]["number"] == identity.number,
                "CI without association must identify one live App release")
    latest_attempt = current["run_attempt"]
    require(type(latest_attempt) is int and 1 <= latest_attempt <= 100, "Unsupported CI attempt count")
    while merged and timestamp(current["run_started_at"]) >= merged:
        attempt = current["run_attempt"] - 1
        if attempt < 1:
            raise Waiting("Latest exact-head CI did not start before merge")
        previous = gh_api(root, repo, f"actions/runs/{current['id']}/attempts/{attempt}")
        require(previous["id"] == current["id"] and previous["run_attempt"] == attempt
                and previous["head_sha"] == identity.head and previous["workflow_id"] == workflow["id"],
                "Historical CI attempt identity changed")
        current = previous
    if current["status"] != "completed" or current["conclusion"] != "success":
        raise Waiting("Latest exact-head CI is not a successful pre-merge run")
    if current["run_attempt"] == latest_attempt:
        jobs = pages(root, repo, f"actions/runs/{current['id']}/jobs?filter=all", "jobs")
    else:
        jobs = [
            job for attempt in range(1, current["run_attempt"] + 1)
            for job in pages(root, repo, f"actions/runs/{current['id']}/attempts/{attempt}/jobs", "jobs")
        ]
    required = {"pr-title", "test-static", "exact-release / verify"}
    for name in required:
        matches = [job for job in jobs if job["name"] == name]
        effective = max(matches, key=lambda job: job["id"]) if matches else None
        if (effective is None or effective["status"] != "completed"
                or effective["conclusion"] != "success" or effective["run_id"] != current["id"]
                or (merged and timestamp(effective["completed_at"]) >= merged)):
            raise Waiting(f"Waiting for trusted CI job {name}")
    rules = gh_api(root, repo, "rules/branches/main")
    policies = [rule["parameters"] for rule in rules if rule["type"] == "required_status_checks"]
    contexts = [check for policy in policies for check in policy["required_status_checks"]]
    require({"pr-title", "test-static"} <= {check["context"] for check in contexts},
            "Required CI policy changed")
    require(any(policy["strict_required_status_checks_policy"] is True for policy in policies),
            "Required CI must enforce strict protected-base freshness")
    require(any(rule["type"] == "pull_request" and rule["parameters"]["require_last_push_approval"] is True
                and rule["parameters"]["required_approving_review_count"] >= 1 for rule in rules),
            "Required review policy must require approval of the latest push")
    require(all(check["context"] in {*required, "release-ready"}
                and check.get("integration_id") == 15368 for check in contexts),
            "Unknown required check or producer. Stop and review release policy.")
    return current["id"]


def pr_snapshot(pr):
    return (
        pr["number"], pr["state"], pr["draft"], pr["created_at"], pr["merged"],
        pr["user"]["login"], pr["user"]["type"],
        pr["head"]["sha"], pr["head"]["ref"], pr["head"]["repo"]["full_name"],
        pr["base"]["ref"], pr["base"]["repo"]["full_name"],
        (pr["merge_commit_sha"], pr["merged_at"], pr["merged_by"]["login"], pr["merged_by"]["type"])
        if pr["merged"] else pr["base"]["sha"],
    )


def live_revision(root, repo, identity):
    pr = gh_api(root, repo, f"pulls/{identity.number}")
    require(pr["head"]["sha"] == identity.head, "Release head changed. Dispatch a fresh request.")
    app_commit(root, repo, identity.head, identity.base, identity.actor)
    main = gh_api(root, repo, "git/ref/heads/main")["object"]["sha"]
    require(SHA.fullmatch(main), "Invalid main SHA")
    git(root, "fetch", "--no-tags", "origin", identity.head, main)
    require(git(root, "show", "-s", "--format=%P", identity.head) == identity.base,
            "Prepared parent differs from the resolved protected base")
    require(git(root, "merge-base", identity.base, main) == identity.base,
            "Base is not protected main history")
    if pr["merged"]:
        require(identity.merge == pr["merge_commit_sha"] and SHA.fullmatch(identity.merge or ""),
                "Merge identity changed")
        require(pr["merged_by"]["login"] == identity.actor and pr["merged_by"]["type"] == "Bot",
                "Only the App's squash may be published")
        git(root, "fetch", "--no-tags", "origin", identity.merge, main)
        require(git(root, "show", "-s", "--format=%P", identity.merge) == identity.base,
                "Squash must have exactly the original protected parent")
        require(git(root, "rev-parse", identity.merge + "^{tree}")
                == git(root, "rev-parse", identity.head + "^{tree}"), "Squash differs from the approved tree")
        require(git(root, "merge-base", identity.merge, main) == identity.merge,
                "Squash is not on protected main")
    else:
        require(identity.merge is None and pr["state"] == "open", "Release PR is not open")
        require(pr["base"]["sha"] == identity.base and main == identity.base,
                "main advanced. Retire this stale request and dispatch a fresh release.")
    return pr, main


def authorize(root, repo, identity, release):
    pr, main = live_revision(root, repo, identity)
    app_pr(pr, repo, identity.actor, release)
    if not pr["merged"]:
        require_unpublished(root, repo, release.tag)
    ci = ci_ready(root, repo, identity, pr)
    approvals = reviewed(root, repo, identity, pr)
    current = gh_api(root, repo, f"pulls/{identity.number}")
    require(pr_snapshot(current) == pr_snapshot(pr), "PR changed during authorization. Re-run reconciliation.")
    require(gh_api(root, repo, "git/ref/heads/main")["object"]["sha"] == main,
            "main changed during authorization. Re-run reconciliation.")
    print(json.dumps({"pr": identity.number, "base": identity.base, "head": identity.head,
                      "actor": identity.actor, "merge": identity.merge,
                      "approvals": approvals, "ci": ci, "decision": "eligible"}))
    return pr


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
    result = subprocess.run(
        ["curl", "-q", "--proto", "=https", "--location", "--fail", "--silent",
         "--max-time", "30", "--max-filesize", str(size), url],
        env={}, capture_output=True,
    )
    require(result.returncode == 0, f"Anonymous download failed for {url}: curl {result.returncode}")
    require(sha256(result.stdout).hexdigest() == digest, f"Public runtime digest mismatch: {url}")


def reconcile(number, *, base_sha, head_sha, root=ROOT, actor=None, app_token=None):
    actor = actor or os.environ["RELEASE_APP_BOT"]
    repo = repository(root)
    pr = gh_api(root, repo, f"pulls/{number}")
    require(isinstance(base_sha, str) and isinstance(head_sha, str)
            and SHA.fullmatch(base_sha) and SHA.fullmatch(head_sha), "Expected resolved base and head SHAs")
    identity = ReleaseIdentity(number, base_sha, head_sha, actor,
                               pr["merge_commit_sha"] if pr["merged"] else None)
    pr, _ = live_revision(root, repo, identity)
    release = release_request(root, identity.base, identity.head)
    app_pr(pr, repo, actor, release)
    branch_creation(root, repo, pr["head"]["ref"], identity.head, actor, pr=pr)

    def validate():
        try:
            return authorize(root, repo, identity, release)
        except Waiting as exc:
            if identity.merge:
                raise ReleaseError(f"Release is already squashed but publication is blocked. {exc}") from exc
            raise

    if not identity.merge and release.plugin == "nstack":
        validate()
    artifacts = verify_tree(root, identity.base, identity.head, release)
    if not identity.merge:
        if release.plugin == "nstack":
            from buildkit.native import runtime_pins

            key, pins = runtime_pins(artifacts)
            tag = f"nstack-runtime-{key}"
            names = {f"nstack-{target}": target for target in pins}
            ref_path = "git/ref/tags/" + tag
            found = existing_release(root, repo, tag)
            ref = gh_api(root, repo, ref_path, missing=True)
            if ref is None:
                require(found is None, f"Missing tag for existing runtime {tag}")
                validate()
                ref = gh_api(root, repo, "git/refs", ref="refs/tags/" + tag, sha=identity.base)
            target_sha = ref["object"]["sha"]
            require(ref["object"]["type"] == "commit" and SHA.fullmatch(target_sha)
                    and git(root, "merge-base", target_sha, identity.base) == target_sha,
                    f"Runtime tag {tag} is not on protected history")
            if found is None:
                require(target_sha == identity.base, f"Conflicting runtime tag {tag}")
                validate()
                found = gh_api(root, repo, "releases", tag_name=tag, target_commitish=identity.base,
                               name=tag, body="", draft=True, prerelease=True, make_latest="false")
                require(found["draft"] is True, "Expected a runtime draft")
            else:
                print(json.dumps({"pr": number, "tag": tag, "decision": "resume" if found["draft"] else "reuse"}))
            path = f"releases/{int(found['id'])}"

            def check_runtime(current):
                require(current["tag_name"] == current["name"] == tag and current["prerelease"] is True
                        and current["target_commitish"] == target_sha and current.get("body") in (None, "")
                        and (current["draft"] is False or (current["draft"] is True
                                                          and target_sha == identity.base)),
                        f"Conflicting runtime release {tag}")
                require(gh_api(root, repo, ref_path)["object"] == ref["object"],
                        f"Runtime tag changed: {tag}")
                missing = set(names)
                for asset in current["assets"]:
                    name = asset["name"]
                    require(name in missing and asset["state"] == "uploaded"
                            and asset.get("digest") == "sha256:" + pins[names[name]],
                            f"Unexpected or corrupt runtime asset: {name}")
                    missing.remove(name)
                return missing

            missing = check_runtime(found)
            if found["draft"]:
                for name in sorted(missing):
                    validate()
                    current = gh_api(root, repo, path)
                    require(name in check_runtime(current) and current["draft"], "Runtime draft changed")
                    upload_asset(repo, found["id"], name, artifacts[names[name]])
                validate()
                current = gh_api(root, repo, path)
                require(not check_runtime(current) and current["draft"], "Incomplete or changed runtime draft")
                gh_api(root, repo, path, method="PATCH", draft=False, make_latest="false")

            def check_public():
                current = gh_api(root, repo, path)
                require(not check_runtime(current) and not current["draft"], "Incomplete public runtime release")

            check_public()
            for name, target in names.items():
                url = f"https://github.com/{repo}/releases/download/{tag}/{name}"
                verify_download(url, pins[target], len(artifacts[target]))
                print(json.dumps({"pr": number, "url": url, "sha256": pins[target], "decision": "verified"}))
            check_public()
        validate()
        gh_api(root, repo, f"statuses/{identity.head}", state="success", context="release-ready",
               description="Exact App release approved with passing protected CI")
        token = app_token or os.environ.get("RELEASE_APP_TOKEN")
        require(token, "Expected an App token for squash")
        for attempt in range(3):
            validate()
            try:
                gh_api(root, repo, f"pulls/{number}/merge", method="PUT", token=token,
                       sha=identity.head, merge_method="squash")
            except ReleaseError:
                current = gh_api(root, repo, f"pulls/{number}")
                if not current["merged"]:
                    if attempt == 2:
                        raise
                    time.sleep(2)
                    continue
            current = gh_api(root, repo, f"pulls/{number}")
            if current["merged"]:
                identity = replace(identity, merge=current["merge_commit_sha"])
                break
            if attempt == 2:
                raise ReleaseError("Squash was rejected. Re-run after resolving normal repository rules.")
            time.sleep(2)
    return tag_release(number, identity.merge, root=root, validate=validate)


def resolve_event(event, event_name, *, root=ROOT, actor=None):
    actor = actor or os.environ["RELEASE_APP_BOT"]
    repo = repository(root)
    if event_name == "workflow_run":
        hint = event["workflow_run"]
        source = gh_api(root, repo, f"actions/runs/{int(hint['id'])}")
        allowed = {"pull_request": "ci.yml", "pull_request_review": "release-review.yml"}
        if (source["event"] not in allowed or source["head_repository"]["full_name"] != repo
                or not source["head_branch"].startswith("release/")):
            return None
        workflow = gh_api(root, repo, "actions/workflows/" + allowed[source["event"]])
        require(source["workflow_id"] == workflow["id"]
                and workflow["path"] == ".github/workflows/" + allowed[source["event"]]
                and source["status"] == "completed"
                and source["head_repository"]["full_name"] == repo,
                "Untrusted wake workflow or repository")
        head, branch = source["head_sha"], source["head_branch"]
        require(SHA.fullmatch(head), "Wake has no exact head SHA")
        associations = source["pull_requests"]
        if associations:
            candidates = [gh_api(root, repo, f"pulls/{item['number']}") for item in associations]
        else:
            candidates = pages(root, repo, f"pulls?state=all&base=main&head="
                               + quote(repo.split("/")[0] + ":" + branch, safe=""))
            candidates = [gh_api(root, repo, f"pulls/{item['number']}") for item in candidates]
        matches = [pr for pr in candidates if pr["head"]["sha"] == head
                   and pr["head"]["ref"] == branch and pr["head"]["repo"]["full_name"] == repo
                   and pr["base"]["repo"]["full_name"] == repo and pr["base"]["ref"] == "main"
                   and pr["user"]["login"] == actor and pr["user"]["type"] == "Bot"]
        require(len(matches) == 1, "Wake must resolve one same-repository App PR at its exact head")
        pr = matches[0]
        if pr["state"] == "closed" and not pr["merged"]:
            return None
    else:
        require(event_name == "pull_request_target" and event["action"] == "closed",
                "Unsupported release wake")
        pr = gh_api(root, repo, f"pulls/{int(event['pull_request']['number'])}")
        if not pr["merged"] or not pr["head"]["ref"].startswith("release/"):
            return None
        require(pr["head"]["sha"] == event["pull_request"]["head"]["sha"],
                "Closed-event head changed")
    head = pr["head"]["sha"]
    git(root, "fetch", "--no-tags", "origin", head)
    parents = git(root, "show", "-s", "--format=%P", head).split()
    require(len(parents) == 1, "Expected one prepared App commit")
    base = parents[0]
    release = release_request(root, base, head)
    app_pr(pr, repo, actor, release)
    app_commit(root, repo, head, base, actor)
    branch_creation(root, repo, pr["head"]["ref"], head, actor, pr=pr)
    git(root, "fetch", "--no-tags", "origin", "refs/heads/main:refs/remotes/origin/main")
    require(git(root, "merge-base", base, "origin/main") == base, "Base is not protected main history")
    return {"pr": str(pr["number"]), "base": base, "head": head,
            "merged": str(pr["merged"]).lower()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pr", type=int)
    parser.add_argument("--base-sha")
    parser.add_argument("--head-sha")
    parser.add_argument("--resolve-event", action="store_true")
    args = parser.parse_args()
    try:
        if args.resolve_event:
            result = resolve_event(json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text()),
                                   os.environ["GITHUB_EVENT_NAME"])
            if result:
                with open(os.environ["GITHUB_OUTPUT"], "a") as output:
                    output.writelines(f"{key}={value}\n" for key, value in result.items())
            print(json.dumps(result or {"decision": "no release"}))
        else:
            require(args.pr is not None, "A release PR identity is required")
            print(reconcile(args.pr, base_sha=args.base_sha, head_sha=args.head_sha))
    except Waiting as exc:
        print(json.dumps({"pr": args.pr, "decision": "waiting", "reason": str(exc)}))
    except (ReleaseError, OSError, ValueError, KeyError, TypeError) as exc:
        parser.exit(1, f"{exc}\nNo approval is inferred from a merge. Re-run this job by PR identity after resolving it.\n")


if __name__ == "__main__":
    main()
