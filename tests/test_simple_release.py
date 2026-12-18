import json
from copy import deepcopy
from hashlib import sha256
import os
from pathlib import Path
import shutil
import subprocess
import sys
from urllib.parse import quote, unquote

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import open_release as opening
import prepare_release as preparing
import tag_release as tagging
import reconcile_release as reconciling
from buildkit.build import build
from buildkit.native import NATIVE_TARGETS
from native_fixture import add_runtime

IDENTITIES = {}


@pytest.fixture(autouse=True)
def isolate_release_summaries(monkeypatch):
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)


def command(root, *args):
    return subprocess.check_output(args, cwd=root, text=True).strip()


def commit(root, message):
    command(root, "git", "add", "--all")
    command(root, "git", "commit", "-qm", message)
    return command(root, "git", "rev-parse", "HEAD")


def write(root, path, text):
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text)


def check_ci_release(root, base, head):
    return subprocess.run(
        [sys.executable, str(root / "tools/prepare_release.py"),
         "--base-sha", base, "--head-sha", head, "--check"],
        cwd=root, env={**os.environ, "PYTHONPATH": str(ROOT / "tools/buildkit/src")},
        capture_output=True, text=True,
    )


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    command(root, "git", "init", "-q", "-b", "main")
    command(root, "git", "config", "user.name", "Tester")
    command(root, "git", "config", "user.email", "test@example.com")
    shutil.copytree(ROOT / "src/harnesses", root / "src/harnesses")
    shutil.copy(ROOT / "src/marketplace.yaml", root / "src/marketplace.yaml")
    marketplace = root / "src/marketplace.yaml"
    marketplace.write_text(marketplace.read_text() + "  description: Test fixture.\n")
    shutil.copy(ROOT / "cliff.toml", root / "cliff.toml")
    shutil.copy(ROOT / ".gitignore", root / ".gitignore")
    for path in ("open_release.py", "prepare_release.py", "tag_release.py", "reconcile_release.py"):
        write(root, f"tools/{path}", (ROOT / "tools" / path).read_text())
    for plugin, version in (("alpha", "1.2.3"), ("beta", "0.4.8")):
        write(root, f"src/plugins/{plugin}/plugin.yaml", f"name: {plugin}\nversion: {version}\n")
        write(root, f"src/plugins/{plugin}/README.md", f"# {plugin}\n\nVersion: **{version}**\n\nHistorical 0.0.1.\n")
        write(root, f"src/plugins/{plugin}/skills/one/SKILL.md.j2",
              "---\nname: one\ndescription: A test skill.\ntargets: [claude, copilot, codex]\n---\n\nOriginal content.\n")
    write(root, "README.md", "| **alpha** | 1.2.3 | A |\n| **beta** | 0.4.8 | B |\nHistory 0.0.1.\n")
    write(root, "CHANGELOG.md", "# Historical notes\n\n## [Unreleased]\n\nKeep these exact bytes.\n")
    initial = commit(root, "feat: initialize")
    write(root, ".release/baselines.toml", f'[baseline]\nalpha = "{initial}"\nbeta = "{initial}"\n')
    build(root)
    commit(root, "ci: install release tools")
    remote = tmp_path / "origin.git"
    command(tmp_path, "git", "init", "--bare", "-q", str(remote))
    command(root, "git", "remote", "add", "origin", str(remote))
    command(root, "git", "push", "-q", "origin", "main")
    yield root
    for line in command(root, "git", "worktree", "list", "--porcelain").splitlines():
        if line.startswith("worktree ") and line != f"worktree {root}":
            work = Path(line.removeprefix("worktree "))
            command(root, "git", "worktree", "remove", str(work))
            work.parent.rmdir()


def request(root):
    base = command(root, "git", "rev-parse", "HEAD")
    command(root, "git", "push", "-q", "origin", "HEAD:main")
    command(root, "git", "checkout", "-qb", "release/alpha-v1.2.4")
    write(root, "src/plugins/alpha/plugin.yaml", "name: alpha\nversion: 1.2.4\n")
    head = commit(root, "chore(alpha): release v1.2.4")
    command(root, "git", "push", "-q", "origin", "HEAD:refs/heads/release/alpha-v1.2.4")
    return base, head


class GitHub:
    def __init__(self, root, base, head):
        self.root = root
        self.main = base
        self.pr = {
            "number": 7, "html_url": "https://example.test/pr/7", "draft": False,
            "user": {"login": "release-app[bot]", "type": "Bot"},
            "state": "open", "merged": False, "merge_commit_sha": None, "merged_at": None,
            "created_at": "2026-12-17T10:00:30Z",
            "base": {"sha": base, "ref": "main", "repo": {"full_name": "nilpath/test"}},
            "head": {"sha": head, "ref": "release/alpha-v1.2.4", "repo": {"full_name": "nilpath/test"}},
        }
        self.created = head is not None
        self.commit_actor = "release-app[bot]"
        self.pushed_at = "2026-12-17T10:00:00Z"
        self.activities = None
        self.activity_head = head
        self.activity_actor = "release-app[bot]"
        self.reviews = None
        self.ci_conclusion = "success"
        self.ci_jobs = ["pr-title", "test-static", "exact-release / verify"]
        self.ci_runs = None
        self.jobs = None
        self.attempts = {}
        self.attempt_jobs = {}
        self.permissions = {"maintainer": {"permission": "write", "role_name": "maintain"}}
        self.source = None
        self.rules = [{"type": "required_status_checks", "parameters": {
            "strict_required_status_checks_policy": True,
            "required_status_checks": [{"context": name, "integration_id": 15368}
                                       for name in ("pr-title", "test-static", "release-ready")],
        }}, {"type": "pull_request", "parameters": {
            "require_last_push_approval": True, "required_approving_review_count": 1,
        }}]
        self.tags = {}
        self.releases = {}
        self.writes = []
        self.fail_release = False
        self.fail_publish = False
        self.fail_merge = False
        self.before = lambda path, fields: None

    def api(self, root, repo, path, *, missing=False, method=None, token=None, **fields):
        return deepcopy(self.respond(root, repo, path, missing=missing, method=method, token=token, **fields))

    def respond(self, root, repo, path, *, missing=False, method=None, token=None, **fields):
        assert repo == "nilpath/test"
        self.before(path, fields)
        if fields or method == "DELETE":
            self.writes.append((path, fields))
        if path.startswith("pulls?"):
            return [self.pr] if self.created else []
        if path == "pulls/7":
            return self.pr
        if path == "pulls":
            self.created = True
            self.pr.update(state="open", merged=False)
            self.pr["head"]["sha"] = command(root, "git", "ls-remote", "origin", self.pr["head"]["ref"]).split()[0]
            IDENTITIES[root] = self.pr["base"]["sha"], self.pr["head"]["sha"]
            return self.pr
        if path.startswith("activity?"):
            branch = quote(self.pr["head"]["ref"], safe="")
            assert path.startswith(f"activity?ref=refs%2Fheads%2F{branch}&direction=desc&per_page=100&page=")
            activities = self.activities if self.activities is not None else [self.creation()]
            offset = (int(path.rpartition("=")[2]) - 1) * 100
            return activities[offset:offset + 100]
        if path.startswith("commits/"):
            sha = path.split("/")[1]
            user = {"login": self.commit_actor, "type": "Bot"}
            return {"parents": [{"sha": parent} for parent in command(root, "git", "show", "-s", "--format=%P", sha).split()],
                    "author": user, "committer": user}
        if path.startswith("pulls/7/reviews?"):
            return self.reviews if self.reviews is not None else [{
                "id": 1, "user": {"login": "maintainer", "type": "User"}, "state": "APPROVED",
                "commit_id": self.pr["head"]["sha"], "submitted_at": "2026-12-17T10:01:00Z",
            }]
        if path.startswith("collaborators/"):
            return self.permissions.get(path.split("/")[1], {"permission": "write", "role_name": "write"})
        if path == "rules/branches/main":
            return self.rules
        if path == "actions/workflows/ci.yml":
            return {"id": 11, "path": ".github/workflows/ci.yml", "state": "active"}
        if path == "actions/workflows/release-review.yml":
            return {"id": 12, "path": ".github/workflows/release-review.yml", "state": "active"}
        if path.startswith("actions/workflows/11/runs?"):
            runs = self.ci_runs if self.ci_runs is not None else [self.ci_run()]
            return {"total_count": len(runs), "workflow_runs": runs}
        if path == "actions/runs/50":
            return self.source or self.ci_run()
        if path.startswith("actions/runs/50/attempts/"):
            attempt = int(path.split("/")[4])
            if "/jobs?" in path:
                jobs = self.attempt_jobs[attempt]
                return {"total_count": len(jobs), "jobs": jobs}
            return self.attempts[attempt]
        if path.startswith("actions/runs/50/jobs?filter=all&"):
            jobs = self.jobs if self.jobs is not None else [
                {"id": index, "name": name, "run_id": 50, "status": "completed", "conclusion": "success",
                 "started_at": "2026-12-17T10:01:00Z", "completed_at": "2026-12-17T10:02:00Z"}
                for index, name in enumerate(self.ci_jobs, 100)
            ]
            return {"total_count": len(jobs), "jobs": jobs}
        if path.startswith("statuses/"):
            return fields
        if path == "pulls/7/merge":
            assert token == "app-token"
            assert method == "PUT"
            if self.fail_merge:
                raise opening.ReleaseError("Normal rules reject squash")
            assert fields == {"sha": self.pr["head"]["sha"], "merge_method": "squash"}
            tree = command(root, "git", "rev-parse", self.pr["head"]["sha"] + "^{tree}")
            merge = command(root, "git", "commit-tree", tree, "-p", self.main, "-m", "chore(alpha): release v1.2.4")
            command(root, "git", "push", "-q", "origin", f"{merge}:refs/heads/main")
            self.pr.update(merged=True, state="closed", merge_commit_sha=merge,
                           merged_at="2026-12-17T10:03:00Z",
                           merged_by={"login": "release-app[bot]", "type": "Bot"})
            self.main = merge
            return {"merged": True, "sha": merge}
        if path == "git/ref/heads/main":
            return {"object": {"sha": self.main}}
        if path.startswith("git/ref/tags/"):
            return self.tags.get(unquote(path.removeprefix("git/ref/tags/")))
        if path == "git/refs":
            self.tags[fields["ref"].removeprefix("refs/tags/")] = {
                "object": {"type": "commit", "sha": fields["sha"]},
            }
            return self.tags[fields["ref"].removeprefix("refs/tags/")]
        if path.startswith("releases/tags/"):
            release = self.releases.get("alpha/v1.2.4")
            return release if release is not None and not release["draft"] else None
        if path.startswith("releases?per_page=100&page="):
            offset = (int(path.rpartition("=")[2]) - 1) * 100
            return list(self.releases.values())[offset:offset + 100]
        if path == "releases":
            if self.fail_release:
                raise opening.ReleaseError("Draft creation failed")
            self.releases[fields["tag_name"]] = {
                **fields, "id": 90 + len(self.releases), "assets": [], "html_url": "https://example.test/draft",
            }
            return self.releases[fields["tag_name"]]
        if path.startswith("releases/assets/"):
            for release in self.releases.values():
                for asset in release["assets"]:
                    if path == f"releases/assets/{asset['id']}":
                        if method == "DELETE":
                            assert release["draft"] and asset["state"] == "starter" and asset["size"] == 0
                            release["assets"].remove(asset)
                            return None
                        return asset
            raise AssertionError(path)
        if path.startswith("releases/"):
            if fields and self.fail_publish:
                raise opening.ReleaseError("Publication failed")
            found = next(item for item in self.releases.values() if path == f"releases/{item.get('id')}")
            found.update(fields)
            return found
        raise AssertionError((path, fields))

    def ci_run(self):
        return {"id": 50, "run_number": 10, "run_attempt": 1, "workflow_id": 11,
                "event": "pull_request", "head_sha": self.pr["head"]["sha"],
                "head_branch": self.pr["head"]["ref"], "head_repository": {"full_name": "nilpath/test"},
                "status": "completed", "conclusion": self.ci_conclusion,
                "created_at": "2026-12-17T10:00:40Z",
                "run_started_at": "2026-12-17T10:00:40Z",
                "updated_at": "2026-12-17T10:02:00Z", "pull_requests": [{
                    "number": 7, "head": {"sha": self.pr["head"]["sha"]},
                    "base": {"ref": "main", "sha": self.pr["base"]["sha"]},
                }]}

    def creation(self):
        remote = command(self.root, "git", "ls-remote", "origin", self.pr["head"]["ref"])
        if self.activity_head is None:
            self.activity_head = remote.split()[0] if remote else self.pr["head"]["sha"]
        return {
            "ref": "refs/heads/" + self.pr["head"]["ref"], "activity_type": "branch_creation",
            "actor": {"login": self.activity_actor, "type": "Bot"}, "timestamp": self.pushed_at,
            "before": "0" * 40, "after": self.activity_head,
        }


def connect(monkeypatch, root, base, head):
    gh = GitHub(root, base, head)
    IDENTITIES[root] = base, head
    for module in (preparing, tagging, reconciling):
        monkeypatch.setattr(module, "repository", lambda root: "nilpath/test")
        monkeypatch.setattr(module, "gh_api", gh.api)
    original_git = preparing.git

    def push_activity(root, *args):
        result = original_git(root, *args)
        if "push" in args:
            gh.activity_head = command(root, "git", "ls-remote", "origin", gh.pr["head"]["ref"]).split()[0]
        return result

    monkeypatch.setattr(preparing, "git", push_activity)
    monkeypatch.setattr(reconciling.time, "sleep", lambda seconds: None)
    return gh


def prepared(monkeypatch, root):
    base = command(root, "git", "rev-parse", "HEAD")
    command(root, "git", "push", "-q", "origin", "HEAD:main")
    gh = connect(monkeypatch, root, base, None)
    assert preparing.open_release_pr("alpha", "patch", base, "release-app[bot]", 1234, root=root) == "https://example.test/pr/7"
    return base, gh.pr["head"]["sha"], gh


def release(root):
    base, head = IDENTITIES[root]
    return reconciling.reconcile(7, base_sha=base, head_sha=head, root=root,
                                actor="release-app[bot]", app_token="app-token")


@pytest.mark.parametrize("version,bump,expected", [
    ("0.0.7", "major", "1.0.0"), ("0.0.7", "minor", "0.1.0"),
    ("0.0.7", "patch", "0.0.8"), ("1.9.9", "major", "2.0.0"),
    ("1.9.9", "minor", "1.10.0"), ("1.9.9", "patch", "1.9.10"),
])
def test_semantic_bumps(version, bump, expected):
    assert opening.bump_version(version, bump) == expected


@pytest.mark.parametrize("version,bump", [
    ("01.2.3", "patch"), ("1.2.3-rc1", "patch"), ("1.2", "patch"), ("1.2.3", "auto"),
])
def test_invalid_bumps(version, bump):
    with pytest.raises(opening.ReleaseError):
        opening.bump_version(version, bump)


def fake_open_gh(monkeypatch):
    original = opening.run
    calls = []

    def run(root, *args, **kwargs):
        if args[:3] == ("gh", "workflow", "run"):
            calls.append(args)
            return b""
        return original(root, *args, **kwargs)

    monkeypatch.setattr(opening, "repository", lambda root: "nilpath/test")
    monkeypatch.setattr(opening, "run", run)
    return calls


def test_open_dispatches_main_without_changing_checkout(repo, monkeypatch):
    calls = fake_open_gh(monkeypatch)
    write(repo, "staged.txt", "keep staged\n")
    command(repo, "git", "add", "staged.txt")
    write(repo, "src/plugins/alpha/plugin.yaml", "Uncommitted local version work\n")
    write(repo, "untracked.txt", "keep untracked\n")
    before = command(repo, "git", "status", "--porcelain")
    index = (repo / ".git/index").read_bytes()
    head = command(repo, "git", "rev-parse", "HEAD")
    assert "Dispatched Prepare release on main for alpha (patch)" in opening.open_release("alpha", "patch", repo)
    assert command(repo, "git", "status", "--porcelain") == before
    assert (repo / ".git/index").read_bytes() == index
    assert command(repo, "git", "rev-parse", "HEAD") == head
    assert command(repo, "git", "branch", "--show-current") == "main"
    assert (repo / "src/plugins/alpha/plugin.yaml").read_text() == "Uncommitted local version work\n"
    assert calls == [("gh", "workflow", "run", "release.yml", "--repo", "nilpath/test",
                      "--ref", "main", "-f", "plugin=alpha", "-f", "bump=patch")]
    assert command(repo, "git", "branch", "--list", "release/*") == ""
    assert command(repo, "git", "worktree", "list", "--porcelain").count("worktree ") == 1


def test_open_requires_deployed_main(repo, monkeypatch):
    fake_open_gh(monkeypatch)
    command(repo, "git", "rm", "tools/reconcile_release.py")
    commit(repo, "chore: older deployment")
    command(repo, "git", "push", "-q", "origin", "main")
    with pytest.raises(opening.ReleaseError, match="does not support"):
        opening.open_release("alpha", "patch", repo)
    assert command(repo, "git", "branch", "--list", "release/*") == ""


def test_dispatch_refuses_conflicting_remote_branch(repo, monkeypatch):
    base = command(repo, "git", "rev-parse", "HEAD")
    ref = "refs/heads/release/alpha-v1.2.4"
    gh = connect(monkeypatch, repo, base, None)
    command(repo, "git", "push", "-q", "origin", f"{base}:{ref}")
    with pytest.raises(opening.ReleaseError, match="prepared App commit"):
        preparing.open_release_pr("alpha", "patch", base, "release-app[bot]", 1234, root=repo)
    assert command(repo, "git", "ls-remote", "origin", ref).split()[0] == base
    assert gh.writes == []


def test_existing_target_tag_blocks_dispatch(repo, monkeypatch):
    base = command(repo, "git", "rev-parse", "HEAD")
    gh = connect(monkeypatch, repo, base, None)
    command(repo, "git", "tag", "alpha/v1.2.3")
    command(repo, "git", "tag", "alpha/v1.2.4")
    command(repo, "git", "push", "-q", "origin", "refs/tags/alpha/v1.2.4")
    command(repo, "git", "tag", "-d", "alpha/v1.2.4")
    gh.tags["alpha/v1.2.4"] = {"object": {"type": "commit", "sha": base}}
    with pytest.raises(opening.ReleaseError, match="Tag alpha/v1.2.4 already exists"):
        preparing.open_release_pr("alpha", "patch", base, "release-app[bot]", 1234, root=repo)
    assert gh.writes == []


def test_prepare_scopes_output_preserves_registry_and_history(repo, monkeypatch):
    write(repo, "src/plugins/beta/skills/one/SKILL.md.j2",
          "---\nname: one\ndescription: Changed beta.\ntargets: [claude]\n---\n\nUnreleased beta content.\n")
    write(repo, "dist/copilot/plugins/beta/executable", "installed beta\n")
    (repo / "dist/copilot/plugins/beta/executable").chmod(0o755)
    for registry in preparing.REGISTRIES:
        path = repo / registry
        data = json.loads(path.read_text())
        data["custom"] = {"marketplace": "keep"}
        next(e for e in data["plugins"] if e["name"] == "beta")["unknown"] = [9, 8, 7]
        path.write_text(json.dumps(data, indent=2) + "\n")
    commit(repo, "feat(beta): pending beta-only change")
    base, head, gh = prepared(monkeypatch, repo)
    before = command(repo, "git", "ls-tree", "-r", base, "--", "dist")
    after = command(repo, "git", "ls-tree", "-r", head, "--", "dist")
    assert [l for l in before.splitlines() if "/beta/" in l] == [l for l in after.splitlines() if "/beta/" in l]
    assert "100755" in next(l for l in after.splitlines() if "/beta/executable" in l)
    assert opening.blob(repo, head, "dist/claude/plugins/alpha/README.md") == b"# alpha\n\nVersion: **1.2.4**\n\nHistorical 0.0.1.\n"
    assert opening.blob(repo, head, "README.md") == b"| **alpha** | 1.2.4 | A |\n| **beta** | 0.4.8 | B |\nHistory 0.0.1.\n"
    for registry in preparing.REGISTRIES:
        old = opening.blob(repo, base, registry)
        new = opening.blob(repo, head, registry)
        a, b = json.loads(old), json.loads(new)
        assert a["custom"] == b["custom"] == {"marketplace": "keep"}
        assert [e for e in a["plugins"] if e["name"] == "beta"] == [e for e in b["plugins"] if e["name"] == "beta"]
        assert [e["name"] for e in b["plugins"]] == ["alpha", "beta"]
        assert new[new.index(b'"name": "beta"'):] == old[old.index(b'"name": "beta"'):]
    assert opening.blob(repo, head, "CHANGELOG.md") == (
        b"# Historical notes\n\n## alpha/v1.2.4\n\nNo shipped changes since the previous release.\n\n"
        b"## [Unreleased]\n\nKeep these exact bytes.\n"
    )
    assert preparing.prepare_release(base, head, True, root=repo).tag == "alpha/v1.2.4"
    before_retry = command(repo, "git", "ls-remote", "origin", gh.pr["head"]["ref"])
    preparing.prepare_release(base, head, True, root=repo)
    assert command(repo, "git", "ls-remote", "origin", gh.pr["head"]["ref"]) == before_retry


@pytest.mark.native_compiler
def test_native_exact_independent_tree_and_tamper_rejection(repo, monkeypatch):
    add_runtime(repo, "alpha")
    for client in preparing.CLIENTS:
        for target in NATIVE_TARGETS:
            write(repo, f"dist/{client}/plugins/alpha/bin/nstack-{target}", "old runtime")
    pending = add_runtime(repo, "beta")
    (pending / "cmd/nstack/main.go").write_text("This pending plugin must not compile.\n")
    write(repo, "src/plugins/alpha/runtime/Makefile", "all:\n\tfalse\n")
    commit(repo, "build: add disposable protected runtime")
    base, request_head = request(repo)
    release = preparing.release_request(repo, base, request_head)
    monkeypatch.setenv("GOFLAGS", "-this-ambient-flag-must-not-be-used")
    monkeypatch.setenv("GOTOOLCHAIN", "go0.0.0")
    monkeypatch.setenv("GOEXPERIMENT", "not-a-go-experiment")
    with preparing.worktree(repo, base) as independent:
        preparing.render_release(independent, base, release)
        command(independent, "git", "add", "--all")
        expected = command(independent, "git", "write-tree")
    candidate = command(repo, "git", "commit-tree", expected, "-p", request_head,
                        "-m", "chore(alpha): independently prepared fixture")
    gh = connect(monkeypatch, repo, base, candidate)
    command(repo, "git", "push", "-q", "origin", f"{candidate}:refs/heads/{release.branch}")
    assert preparing.prepare_release(base, candidate, True, root=repo) == release
    assert preparing.prepare_release(base, candidate, True, root=repo) == release
    checked = check_ci_release(repo, base, candidate)
    assert checked.returncode == 0, checked.stderr
    assert checked.stdout == "Validated alpha/v1.2.4\n"
    assert command(repo, "git", "rev-parse", f"{candidate}^{{tree}}") == expected
    for client in preparing.CLIENTS:
        paths = command(repo, "git", "ls-tree", "-r", candidate, "--",
                        f"dist/{client}/plugins/alpha/bin").splitlines()
        assert len(paths) == 1
        assert paths[0].startswith("100755 blob ") and paths[0].endswith("/bin/nstack")
    assert command(repo, "git", "ls-tree", "-r", candidate, "--", "dist/claude/plugins/beta") == command(
        repo, "git", "ls-tree", "-r", base, "--", "dist/claude/plugins/beta")
    for registry in preparing.REGISTRIES:
        entries = json.loads(opening.blob(repo, candidate, registry))["plugins"]
        assert [entry["name"] for entry in entries] == ["alpha", "beta"]
        if registry == ".claude-plugin/marketplace.json":
            assert [entry["version"] for entry in entries] == ["1.2.4", "0.4.8"]
    command(repo, "git", "checkout", "--detach", "-q", candidate)
    binary = repo / "dist/claude/plugins/alpha/bin/nstack"
    original = binary.read_bytes()
    for tamper in ("byte", "mode"):
        binary.write_bytes(original if tamper == "mode" else original[:-1] + bytes([original[-1] ^ 1]))
        binary.chmod(0o644 if tamper == "mode" else 0o755)
        invalid = commit(repo, f"test: {tamper} mismatch")
        with pytest.raises(opening.ReleaseError, match="exact protected render"):
            preparing.prepare_release(base, invalid, True, root=repo)
        command(repo, "git", "checkout", "--detach", "-q", candidate)
    assert command(repo, "git", "ls-remote", "origin", gh.pr["head"]["ref"]).split()[0] == candidate


def test_unrelated_release_never_needs_go(repo, monkeypatch, tmp_path):
    pending = add_runtime(repo, "beta")
    (pending / "go.mod").write_text("not even a valid pending module\n")
    for client in preparing.CLIENTS:
        path = repo / f"dist/{client}/plugins/beta/bin/nstack-linux-amd64"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"previously promoted bytes\x00\n")
        path.chmod(0o755)
    commit(repo, "build(beta): pending runtime with old promoted executable")
    tools = tmp_path / "release tools without Go"
    tools.mkdir()
    for tool in ("git", "git-cliff"):
        path = tools / tool
        path.write_text(f'#!/bin/sh\nexec "{shutil.which(tool)}" "$@"\n')
        path.chmod(0o755)
    monkeypatch.setenv("PATH", str(tools))
    assert shutil.which("go") is None
    base, head, gh = prepared(monkeypatch, repo)
    for client in preparing.CLIENTS:
        path = f"dist/{client}/plugins/beta"
        assert command(repo, "git", "ls-tree", "-r", base, "--", path) == command(
            repo, "git", "ls-tree", "-r", head, "--", path)
    assert preparing.prepare_release(base, head, True, root=repo).tag == "alpha/v1.2.4"
    checked = check_ci_release(repo, base, head)
    assert checked.returncode == 0, checked.stderr
    assert checked.stdout == "Validated alpha/v1.2.4\n"
    from buildkit.validate import validate_sources
    assert validate_sources(repo) == []
    output = tmp_path / "non-native CI render"
    build(repo, out_root=output, native=set())
    assert (output / "dist/copilot/plugins/alpha/skills/one/SKILL.md").read_text().endswith(
        "\nOriginal content.\n")
    assert not list(output.glob("dist/*/plugins/*/bin"))
    gh.releases["beta/v0.4.7"] = {"tag_name": "beta/v0.4.7", "draft": True, "body": "Historical draft"}
    assert release(repo) == "https://example.test/draft"
    assert gh.releases["beta/v0.4.7"] == {
        "tag_name": "beta/v0.4.7", "draft": True, "body": "Historical draft",
    }


def test_native_provisioning_reads_only_protected_selected_module(repo):
    add_runtime(repo, "alpha")
    commit(repo, "build(alpha): protected native fixture")
    base, head = request(repo)
    args = [sys.executable, str(repo / "tools/prepare_release.py"),
            "--base-sha", base, "--head-sha", head, "--native-go-version"]
    environment = {**os.environ, "PYTHONPATH": str(ROOT / "tools/buildkit/src")}
    valid = subprocess.run(args, cwd=repo, env=environment, capture_output=True, text=True)
    assert valid.returncode == 0, valid.stderr
    assert valid.stdout == (ROOT / "tests/fixtures/native/runtime/go.mod").read_text().split("go ")[1].strip() + "\n"
    write(repo, "src/plugins/alpha/runtime/go.mod", "module candidate\n\ngo 9.9.9\n")
    invalid_head = commit(repo, "test: candidate compiler substitution")
    invalid = subprocess.run([*args[:], "--head-ref", "release/alpha-v1.2.4"],
                             cwd=repo, env=environment, capture_output=True, text=True)
    assert invalid.returncode == 0
    assert invalid.stdout == valid.stdout
    rejected = subprocess.run([sys.executable, str(repo / "tools/prepare_release.py"),
                               "--base-sha", base, "--head-sha", invalid_head, "--native-go-version"],
                              cwd=repo, env=environment, capture_output=True, text=True)
    assert rejected.returncode == 1
    assert "unrelated edits or executable candidate code" in rejected.stderr


def test_prepare_handles_selected_deletions_and_client_omission(repo, monkeypatch):
    write(repo, "src/plugins/alpha/skills/one/SKILL.md.j2",
          "---\nname: one\ndescription: Claude only.\ntargets: [claude]\n---\n\nNow Claude only.\n")
    write(repo, "dist/claude/plugins/alpha/obsolete.txt", "remove this\n")
    commit(repo, "refactor(alpha): support Claude only")
    base, head, _ = prepared(monkeypatch, repo)
    paths = command(repo, "git", "ls-tree", "-r", "--name-only", head).splitlines()
    assert "dist/claude/plugins/alpha/.claude-plugin/plugin.json" in paths
    assert not any(p.startswith(("dist/copilot/plugins/alpha/", "dist/codex/plugins/alpha/")) or p.endswith("/obsolete.txt") for p in paths)
    for registry in preparing.REGISTRIES[1:]:
        assert [e["name"] for e in json.loads(opening.blob(repo, head, registry))["plugins"]] == ["beta"]
    assert command(repo, "git", "ls-tree", "-r", head, "--", "dist/copilot/plugins/beta") == command(repo, "git", "ls-tree", "-r", base, "--", "dist/copilot/plugins/beta")


def test_registry_splice_preserves_unknown_fields_and_metadata_bytes():
    raw = b'{"plugins":[{"name":"beta","unknown":[3,2,1]}, {"name":"alpha","policy":{"custom":true,"authentication":"OLD"},"custom":9}], "metadata": {"version":"unchanged", "custom":7}}\n'
    rendered = b'{"metadata":{"version":"must not ship"},"plugins":[{"name":"alpha","policy":{"authentication":"NEW"},"version":"1.2.4"}]}'
    result = preparing.replace_registry_entry(raw, rendered, "alpha")
    assert result.startswith(b'{"plugins":[{"name":"beta","unknown":[3,2,1]}, ')
    assert result.endswith(b'], "metadata": {"version":"unchanged", "custom":7}}\n')
    assert json.loads(result)["plugins"] == [
        {"name": "beta", "unknown": [3, 2, 1]},
        {"name": "alpha", "policy": {"custom": True, "authentication": "NEW"}, "custom": 9, "version": "1.2.4"},
    ]


@pytest.mark.parametrize("names", [["alpha", "beta"], ["beta", "alpha"], ["beta", "alpha", "gamma"], ["alpha"]])
def test_registry_selected_entry_deletion(names):
    raw = json.dumps({"plugins": [{"name": name, "unknown": 7} for name in names], "metadata": "keep"}).encode()
    result = preparing.replace_registry_entry(raw, b'{"plugins":[]}', "alpha")
    assert json.loads(result) == {"plugins": [{"name": name, "unknown": 7} for name in names if name != "alpha"], "metadata": "keep"}
    assert result.endswith(b', "metadata": "keep"}')


@pytest.mark.parametrize("raw", [b'{"plugins":[],"metadata":7}', b'{"plugins":[{"name":"beta","unknown":9}],"metadata":7}'])
def test_registry_adds_newly_supported_client_without_reordering_others(raw):
    result = preparing.replace_registry_entry(raw, b'{"plugins":[{"name":"alpha","version":"1.2.4"}]}', "alpha")
    assert result.endswith(b'],"metadata":7}')
    assert json.loads(result)["plugins"][-1] == {"name": "alpha", "version": "1.2.4"}
    if b"beta" in raw:
        assert result.startswith(b'{"plugins":[{"name":"beta","unknown":9},')


@pytest.mark.parametrize("path,content", [
    ("src/plugins/alpha/plugin.yaml", "name: replaced\nversion: 1.2.4\n"),
    ("src/plugins/beta/plugin.yaml", "name: beta\nversion: 0.4.9\n"),
    ("tools/evil.py", "raise RuntimeError('must never execute')\n"),
    ("tools/buildkit/src/buildkit/build.py", "raise RuntimeError('must never execute')\n"),
    ("src/plugins/alpha/runtime/cmd/nstack/main.go", "candidate code must never compile\n"),
    ("src/plugins/alpha/runtime/Makefile", "all:\n\tfalse\n"),
    (".github/workflows/release.yml", "candidate workflow must never execute\n"),
    ("dist/claude/plugins/alpha/evil.py", "raise RuntimeError('must never execute')\n"),
    ("README.md", "unrelated README rewrite\n"),
    ("src/plugins/alpha/plugin.yaml", "name: alpha\nversion: 1.2.9\n"),
])
def test_rejects_invalid_candidate_requests(repo, monkeypatch, path, content):
    base, _ = request(repo)
    write(repo, path, content)
    head = commit(repo, "chore: invalid release input")
    gh = connect(monkeypatch, repo, base, head)
    remote_before = command(repo, "git", "ls-remote", "origin", gh.pr["head"]["ref"])
    with pytest.raises(opening.ReleaseError):
        preparing.prepare_release(base, head, True, root=repo)
    assert command(repo, "git", "ls-remote", "origin", gh.pr["head"]["ref"]) == remote_before


def test_unprepared_request_fails_exact_check(repo):
    base, head = request(repo)
    with pytest.raises(opening.ReleaseError, match="not prepared yet"):
        preparing.prepare_release(base, head, True, root=repo)


def test_unprepared_release_fails_cli_check(repo):
    base, head = request(repo)
    checked = check_ci_release(repo, base, head)
    assert checked.returncode == 1
    assert "Release is not prepared yet" in checked.stderr


def test_shared_preview_renders_pending_runtime_without_go(tmp_path):
    shutil.copytree(ROOT / "src", tmp_path / "src")
    write(tmp_path, "tests/paths.py", (ROOT / "tests/paths.py").read_text())
    write(tmp_path, "src/plugins/nstack/runtime/go.mod", "module pending\n\ngo 1.27.1\n")
    write(tmp_path, "src/plugins/nstack/runtime/cmd/nstack/main.go", "must not compile\n")
    code = (
        "import runpy; p = runpy.run_path('tests/paths.py'); "
        "print((p['CLAUDE_PLUGINS_DIR'] / 'nstack/.claude-plugin/plugin.json').read_text())"
    )
    environment = {
        **os.environ, "PATH": str(tmp_path / "no tools"),
        "PYTHONPATH": str(ROOT / "tools/buildkit/src"),
    }
    result = subprocess.run([sys.executable, "-c", code], cwd=tmp_path,
                            env=environment, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["name"] == "nstack"


def test_nstack_release_without_runtime_fails_exact_check(repo):
    shutil.copytree(repo / "src/plugins/alpha", repo / "src/plugins/nstack")
    write(repo, "src/plugins/nstack/plugin.yaml", "name: nstack\nversion: 1.2.3\n")
    readme = repo / "README.md"
    readme.write_text(readme.read_text() + "| **nstack** | 1.2.3 | N |\n")
    build(repo)
    anchor = commit(repo, "build: add non-native nstack release fixture")
    baseline = repo / ".release/baselines.toml"
    baseline.write_text(baseline.read_text() + f'nstack = "{anchor}"\n')
    base = commit(repo, "build: anchor non-native nstack release fixture")
    command(repo, "git", "checkout", "-qb", "release/nstack-v1.2.4")
    write(repo, "src/plugins/nstack/plugin.yaml", "name: nstack\nversion: 1.2.4\n")
    head = commit(repo, "chore(nstack): release v1.2.4")
    checked = check_ci_release(repo, base, head)
    assert checked.returncode and "Missing nstack runtime artifacts" in checked.stderr


@pytest.mark.parametrize("readme", [None, "# Missing plugin table\n"])
def test_missing_root_version_field_fails_before_pushing(repo, monkeypatch, readme):
    if readme is None:
        (repo / "README.md").unlink()
    else:
        write(repo, "README.md", readme)
    commit(repo, "docs: remove version row")
    base, head = request(repo)
    connect(monkeypatch, repo, base, head)
    with pytest.raises(opening.ReleaseError, match="README.md"):
        preparing.prepare_release(base, head, True, root=repo)
    assert command(repo, "git", "ls-remote", "origin", "release/alpha-v1.2.4").split()[0] == head


@pytest.mark.parametrize("path", ["src/plugins/alpha/plugin.yaml", "dist/claude/plugins/alpha/README.md"])
def test_rejects_candidate_mode_changes(repo, monkeypatch, path):
    base, _ = request(repo)
    (repo / path).chmod(0o755)
    head = commit(repo, "chore: unexpected executable mode")
    connect(monkeypatch, repo, base, head)
    with pytest.raises(opening.ReleaseError, match="exact protected render"):
        preparing.prepare_release(base, head, True, root=repo)
    assert command(repo, "git", "show", f"{head}:src/plugins/alpha/plugin.yaml") == "name: alpha\nversion: 1.2.4"


def test_exact_check_cli_and_branch_boundary(repo, monkeypatch):
    base, head, _ = prepared(monkeypatch, repo)
    args = [sys.executable, str(repo / "tools/prepare_release.py"),
            "--base-sha", base, "--head-sha", head, "--check"]
    environment = {**os.environ, "PYTHONPATH": str(ROOT / "tools/buildkit/src")}
    valid = subprocess.run([*args, "--head-ref", "release/alpha-v1.2.4"], env=environment,
                           cwd=repo, capture_output=True, text=True)
    assert valid.returncode == 0, valid.stderr
    assert valid.stdout == "Validated alpha/v1.2.4\n"
    invalid = subprocess.run([*args, "--head-ref", "release/wrong"], env=environment,
                             cwd=repo, capture_output=True, text=True)
    assert invalid.returncode == 1
    assert invalid.stderr == "Invalid release branch\n"
    assert command(repo, "git", "status", "--porcelain") == ""


@pytest.mark.parametrize("stale", ["base", "head", "main"])
def test_stale_writes_fail_without_pushing(repo, monkeypatch, stale):
    _, head, gh = prepared(monkeypatch, repo)
    gh.writes.clear()
    if stale == "main":
        gh.main = "a" * 40
    else:
        gh.pr[stale]["sha"] = "a" * 40
    with pytest.raises(opening.ReleaseError, match="changed|advanced|fetch.*failed"):
        release(repo)
    assert command(repo, "git", "ls-remote", "origin", gh.pr["head"]["ref"]).split()[0] == head
    assert gh.writes == []


def test_preparation_retry_after_push_succeeded_but_response_failed(repo, monkeypatch):
    base = command(repo, "git", "rev-parse", "HEAD")
    gh = connect(monkeypatch, repo, base, None)
    original = preparing.git
    pushes = []

    def lost_response(root, *args):
        result = original(root, *args)
        if "push" in args:
            pushes.append(args)
            raise opening.ReleaseError("Lost successful push response")
        return result

    monkeypatch.setattr(preparing, "git", lost_response)
    with pytest.raises(opening.ReleaseError, match="Lost successful push"):
        preparing.open_release_pr("alpha", "patch", base, "release-app[bot]", 1234, root=repo)
    pushed = command(repo, "git", "ls-remote", "origin", gh.pr["head"]["ref"]).split()[0]
    assert preparing.open_release_pr("alpha", "patch", base, "release-app[bot]", 1234, root=repo) == "https://example.test/pr/7"
    assert gh.pr["head"]["sha"] == pushed
    assert len(pushes) == 1
    assert command(repo, "git", "show", "-s", "--format=%P", pushed) == base


def test_main_change_during_render_is_rejected(repo, monkeypatch):
    base = command(repo, "git", "rev-parse", "HEAD")
    gh = connect(monkeypatch, repo, base, None)
    render = preparing.render_release

    def racing_render(*args):
        render(*args)
        gh.main = "b" * 40

    monkeypatch.setattr(preparing, "render_release", racing_render)
    with pytest.raises(opening.ReleaseError, match="main advanced"):
        preparing.open_release_pr("alpha", "patch", base, "release-app[bot]", 1234, root=repo)
    assert command(repo, "git", "ls-remote", "origin", gh.pr["head"]["ref"]) == ""
    assert gh.writes == []


def test_remote_head_change_after_final_check_is_rejected(repo, monkeypatch):
    base = command(repo, "git", "rev-parse", "HEAD")
    gh = connect(monkeypatch, repo, base, None)
    original = preparing.git
    ref = f"refs/heads/{gh.pr['head']['ref']}"

    def concurrent_rewind(root, *args):
        if "push" in args:
            command(repo, "git", "--git-dir", str(repo.parent / "origin.git"),
                    "update-ref", ref, base, "0" * 40)
        return original(root, *args)

    monkeypatch.setattr(preparing, "git", concurrent_rewind)
    with pytest.raises(opening.ReleaseError, match="push.*failed"):
        preparing.open_release_pr("alpha", "patch", base, "release-app[bot]", 1234, root=repo)
    assert command(repo, "git", "ls-remote", "origin", ref).split()[0] == base
    assert gh.writes == []


def test_notes_include_plugin_and_shared_changes_not_other_plugin(repo, monkeypatch):
    for path, body, message in (
        ("src/plugins/alpha/README.md", "# alpha\n\nVersion: **1.2.3**\n\nAlpha feature.\n", "feat(alpha): alpha feature"),
        ("src/plugins/beta/README.md", "# beta\n\nBeta feature.\n", "feat(beta): beta feature"),
        ("src/harnesses/shared-note.txt", "A shared change\n", "fix: shared rendering"),
    ):
        write(repo, path, body)
        commit(repo, message)
    _, head, _ = prepared(monkeypatch, repo)
    notes = opening.blob(repo, head, "CHANGELOG.md").decode().split("## [Unreleased]")[0]
    assert "Alpha feature" in notes
    assert "Shared rendering" in notes
    assert "Beta feature" not in notes


@pytest.mark.parametrize("history", ["missing", "inconsistent", "previous-tag"])
def test_release_anchor_history(repo, monkeypatch, history):
    if history == "missing":
        (repo / ".release/baselines.toml").unlink()
        commit(repo, "chore: missing baseline")
    elif history == "inconsistent":
        command(repo, "git", "tag", "alpha/v1.1.0")
    else:
        command(repo, "git", "tag", "alpha/v1.2.3")
        write(repo, ".release/baselines.toml", '[baseline]\nalpha = "invalid"\n')
        commit(repo, "chore: prefer previous tag")
    base, head = request(repo)
    connect(monkeypatch, repo, base, head)
    if history == "previous-tag":
        rendered, _ = preparing.expected_tree(repo, base, preparing.release_request(repo, base, head))
        assert opening.blob(repo, rendered, "CHANGELOG.md").startswith(b"# Historical notes\n\n## alpha/v1.2.4\n")
    else:
        with pytest.raises(opening.ReleaseError):
            preparing.prepare_release(base, head, True, root=repo)
        assert command(repo, "git", "ls-remote", "origin", "release/alpha-v1.2.4").split()[0] == head


@pytest.fixture
def runtime_release(repo, monkeypatch):
    shutil.copytree(repo / "src/plugins/alpha", repo / "src/plugins/nstack")
    write(repo, "src/plugins/nstack/plugin.yaml", "name: nstack\nversion: 1.2.3\n")
    readme = repo / "README.md"
    readme.write_text(readme.read_text() + "| **nstack** | 1.2.3 | N |\n")
    add_runtime(repo, "nstack")
    artifacts = {target: target.encode() for target in NATIVE_TARGETS}
    monkeypatch.setattr("buildkit.build.compile_native", lambda source, schedules: artifacts)
    build(repo)
    anchor = commit(repo, "build: add native nstack")
    baseline = repo / ".release/baselines.toml"
    baseline.write_text(baseline.read_text() + f'nstack = "{anchor}"\n')
    base = commit(repo, "build: anchor nstack")
    command(repo, "git", "push", "-q", "origin", "HEAD:main")
    gh = connect(monkeypatch, repo, base, None)
    gh.pr["head"]["ref"] = "release/nstack-v1.2.4"
    preparing.open_release_pr("nstack", "patch", base, "release-app[bot]", 1234, root=repo)
    gh.writes.clear()
    tag = "nstack/v1.2.4"
    uploaded = {}
    downloads = []

    def upload(repository, release_id, name, content):
        draft = gh.releases[tag]
        assert gh.pr["merged"] and gh.tags[tag]["object"]["sha"] == gh.pr["merge_commit_sha"]
        assert repository == "nilpath/test" and release_id == draft["id"] and draft["draft"]
        assert name not in uploaded
        target = name.removeprefix("nstack-")
        assert content == artifacts[target]
        launcher = opening.blob(repo, gh.pr["head"]["sha"], "dist/copilot/plugins/nstack/bin/nstack")
        assert tag.encode() in launcher
        assert f"{target}) digest={sha256(content).hexdigest()}".encode() in launcher
        uploaded[name] = content
        draft["assets"].append({"id": len(uploaded), "name": name, "state": "uploaded",
                                "size": len(content), "digest": "sha256:" + sha256(content).hexdigest()})

    def download(url, digest, size):
        assert not gh.releases[tag]["draft"]
        assert url.startswith(f"https://github.com/nilpath/test/releases/download/{tag}/")
        content = uploaded[url.rsplit("/", 1)[1]]
        assert len(content) == size and sha256(content).hexdigest() == digest
        downloads.append(url)

    monkeypatch.setattr(tagging, "upload_asset", upload)
    monkeypatch.setattr(tagging, "verify_download", download)
    return gh, tag, uploaded, downloads


@pytest.fixture
def interrupted_upload(repo, runtime_release, monkeypatch):
    gh, tag, uploaded, downloads = runtime_release
    upload = tagging.upload_asset

    def fail_second(repository, release_id, name, content):
        if uploaded:
            gh.releases[tag]["assets"].append({
                "name": name, "id": 5021, "state": "starter", "size": 0, "digest": None, "label": None,
            })
            raise opening.ReleaseError(f"Upload failed for {name}: HTTP 502")
        upload(repository, release_id, name, content)

    with monkeypatch.context() as patch:
        patch.setattr(tagging, "upload_asset", fail_second)
        with pytest.raises(opening.ReleaseError, match="HTTP 502"):
            release(repo)
    assert not any(path.startswith("releases/assets/") for path, _ in gh.writes)
    assert gh.releases[tag]["draft"] and len(uploaded) == 1 and not downloads
    gh.writes.clear()
    return runtime_release


def test_rerun_replaces_only_the_empty_starter(repo, interrupted_upload, monkeypatch, tmp_path):
    summary = tmp_path / "summary"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    gh, tag, uploaded, downloads = interrupted_upload
    draft = gh.releases[tag]
    original = deepcopy(draft["assets"][0])
    release(repo)
    assert gh.writes == [("releases/assets/5021", {}), ("releases/90", {"draft": False})]
    assert draft["assets"][0] == original
    assert len(uploaded) == len(downloads) == 4 and not draft["draft"]
    assert "Published and verified" in summary.read_text()
    assert "4 runtime downloads verified" in summary.read_text()


@pytest.mark.parametrize("change", [
    "unknown", "duplicate", "duplicate-id", "nonempty", "digest", "label", "bool-size", "bad-id",
    "edited", "published", "other-conflict", "other-starter", "approval", "tag",
])
def test_conflict_blocks_starter_cleanup(repo, interrupted_upload, change):
    gh, tag, uploaded, downloads = interrupted_upload
    draft = gh.releases[tag]
    valid, starter = draft["assets"]
    changes = {
        "unknown": {"name": "other"}, "duplicate": {"name": valid["name"]},
        "duplicate-id": {"id": valid["id"]}, "nonempty": {"size": 1},
        "digest": {"digest": "sha256:" + "0" * 64}, "label": {"label": "edited"},
        "bool-size": {"size": False}, "bad-id": {"id": "5021"},
    }
    if change in changes:
        starter.update(changes[change])
    elif change == "edited":
        draft["body"] = "edited"
    elif change == "published":
        draft["draft"] = False
    elif change == "other-conflict":
        draft["assets"].append({**valid, "id": 3, "name": "nstack-linux-arm64"})
    elif change == "other-starter":
        draft["assets"].append({**starter, "id": 3, "name": "nstack-linux-arm64"})
    elif change == "approval":
        gh.reviews = []
    else:
        gh.tags[tag]["object"]["sha"] = gh.pr["head"]["sha"]
    with pytest.raises(opening.ReleaseError):
        release(repo)
    assert not gh.writes and len(uploaded) == 1 and not downloads


@pytest.mark.parametrize("change", ["id", "asset", "replacement", "published", "edited", "uploaded",
                                    "revoked", "retagged"])
def test_stale_starter_snapshot_blocks_delete(repo, interrupted_upload, monkeypatch, change):
    gh, tag, uploaded, downloads = interrupted_upload

    def changed(root, repo_name, path, **kwargs):
        current = gh.api(root, repo_name, path, **kwargs)
        if path == "releases/assets/5021":
            if change == "asset":
                current["size"] = 1
            elif change == "revoked":
                gh.reviews = []
            elif change == "retagged":
                gh.tags[tag]["object"]["sha"] = gh.pr["head"]["sha"]
        if path == "releases/90":
            if change == "id":
                current["id"] += 1
            elif change == "published":
                current["draft"] = False
            elif change == "edited":
                current["body"] = "changed"
            elif change == "replacement":
                current["assets"][1]["id"] += 1
            elif change == "uploaded":
                asset = current["assets"][1]
                content = asset["name"].removeprefix("nstack-").encode()
                asset.update(state="uploaded", size=len(content), digest="sha256:" + sha256(content).hexdigest())
        return current

    monkeypatch.setattr(tagging, "gh_api", changed)
    with pytest.raises(opening.ReleaseError):
        release(repo)
    assert not gh.writes and len(uploaded) == 1 and not downloads


def test_cleanup_rechecks_draft_before_upload(repo, interrupted_upload):
    gh, tag, uploaded, downloads = interrupted_upload

    def edit_after_delete(path, fields):
        if path == "releases/90" and gh.writes:
            gh.releases[tag]["body"] = "changed"

    gh.before = edit_after_delete
    with pytest.raises(opening.ReleaseError, match="Conflicting"):
        release(repo)
    assert gh.writes == [("releases/assets/5021", {})] and len(uploaded) == 1 and not downloads


def test_runtime_retry_resumes_partial_draft_and_rechecks_public_assets(repo, runtime_release, monkeypatch, tmp_path):
    summary = tmp_path / "summary"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    gh, tag, uploaded, downloads = runtime_release
    gh.reviews = []
    with pytest.raises(reconciling.Waiting):
        release(repo)
    assert not gh.writes
    gh.reviews = None
    upload = tagging.upload_asset

    def interrupt(*args):
        if len(uploaded) == 2:
            raise opening.ReleaseError("Upload interrupted")
        upload(*args)

    with monkeypatch.context() as patch:
        patch.setattr(tagging, "upload_asset", interrupt)
        with pytest.raises(opening.ReleaseError, match="Upload interrupted"):
            release(repo)
    assert gh.releases[tag]["draft"] and len(uploaded) == 2
    assert gh.pr["merged"] and not gh.releases[tag]["prerelease"]
    assert gh.tags[tag]["object"]["sha"] == gh.pr["merge_commit_sha"]
    gh.fail_publish = True
    with pytest.raises(opening.ReleaseError, match="Publication failed"):
        release(repo)
    assert gh.releases[tag]["draft"] and len(uploaded) == 4
    gh.fail_publish = False
    with monkeypatch.context() as patch:
        def inaccessible(*args):
            raise opening.ReleaseError("Not public")
        patch.setattr(tagging, "verify_download", inaccessible)
        with pytest.raises(opening.ReleaseError, match="Not public"):
            release(repo)
    assert set(gh.releases) == set(gh.tags) == {tag}
    assert not gh.releases[tag]["draft"]
    assert not summary.exists()
    writes = list(gh.writes)
    release(repo)
    release(repo)
    assert summary.read_text().count("Verified existing release") == 2
    assert gh.writes == writes and len(downloads) == 8 and len(set(downloads)) == 4


@pytest.mark.parametrize("change", ["body", "digest", "duplicate", "unknown", "incomplete", "tag", "published"])
def test_runtime_retry_rejects_conflicts(repo, runtime_release, change):
    gh, tag, _, downloads = runtime_release
    gh.fail_publish = True
    with pytest.raises(opening.ReleaseError, match="Publication failed"):
        release(repo)
    gh.fail_publish = False
    draft = gh.releases[tag]
    assets = draft["assets"]
    if change == "body":
        draft["body"] = "edited"
    elif change == "digest":
        assets[0]["digest"] = "sha256:" + "0" * 64
    elif change == "duplicate":
        assets.append(assets[0])
    elif change == "unknown":
        assets[0]["name"] = "other"
    elif change == "incomplete":
        assets[0]["state"] = "starter"
    elif change == "tag":
        gh.tags[tag]["object"]["sha"] = gh.pr["head"]["sha"]
    else:
        draft["draft"] = False
        assets.pop()
    gh.writes.clear()
    with pytest.raises(opening.ReleaseError, match="Conflicting|corrupt|elsewhere|Incomplete"):
        release(repo)
    assert not gh.writes and not downloads


def test_missing_upload_receipt_blocks_publication(repo, runtime_release, monkeypatch):
    gh, tag, uploaded, downloads = runtime_release
    monkeypatch.setattr(tagging, "upload_asset", lambda *args: None)
    with pytest.raises(opening.ReleaseError, match="Incomplete draft"):
        release(repo)
    assert gh.releases[tag]["draft"] and not downloads and not uploaded


def test_empty_rebuild_blocks_readiness_and_recovery(repo, runtime_release, monkeypatch):
    gh, tag, uploaded, downloads = runtime_release
    with monkeypatch.context() as patch:
        patch.setattr(reconciling, "verify_tree", lambda *args: {})
        with pytest.raises(opening.ReleaseError, match="missing runtime"):
            release(repo)
    assert not gh.writes
    gh.fail_release = True
    with pytest.raises(opening.ReleaseError, match="Draft creation failed"):
        release(repo)
    assert gh.pr["merged"]
    gh.writes.clear()
    monkeypatch.setattr(reconciling, "verify_tree", lambda *args: {})
    with pytest.raises(opening.ReleaseError, match="missing runtime"):
        release(repo)
    assert not gh.writes and not uploaded and not downloads


def test_runtime_rechecks_authority_between_uploads(repo, runtime_release, monkeypatch):
    gh, tag, uploaded, downloads = runtime_release
    upload = tagging.upload_asset

    def revoke(*args):
        upload(*args)
        gh.reviews = []

    monkeypatch.setattr(tagging, "upload_asset", revoke)
    with pytest.raises(opening.ReleaseError, match="publication is blocked"):
        release(repo)
    assert len(uploaded) == 1 and gh.releases[tag]["draft"] and not downloads


@pytest.mark.parametrize("status,body", [(0, b"correct"), (0, b"corrupt"), (22, b"correct")])
def test_runtime_download_requires_anonymous_https_and_exact_digest(monkeypatch, status, body):
    url = "https://github.com/nilpath/test/releases/download/nstack/v1.2.4/nstack-linux-arm64"
    attempts = []
    clock = [0]
    monkeypatch.setattr(tagging.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(tagging.time, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds))

    def curl(args, *, env, capture_output):
        assert args[:2] == ["curl", "-q"] and not env and capture_output
        assert args[args.index("--proto") + 1] == "=https" and args[-1] == url
        assert "--location" in args and "--fail" in args
        attempts.append(float(args[args.index("--max-time") + 1]))
        return subprocess.CompletedProcess(args, 22 if len(attempts) == 1 else status, body)

    monkeypatch.setattr(subprocess, "run", curl)
    digest = sha256(b"correct").hexdigest()
    if status or body != b"correct":
        with pytest.raises(opening.ReleaseError, match="download failed|digest mismatch"):
            tagging.verify_download(url, digest, 7)
    else:
        tagging.verify_download(url, digest, 7)
    assert (clock[0], len(attempts), attempts[-1]) == ((60, 30, 2) if status else (2, 2, 30))


def merged_release(repo, monkeypatch):
    base, head, gh = prepared(monkeypatch, repo)
    command(repo, "git", "checkout", "-q", "main")
    command(repo, "git", "merge", "--squash", head)
    merge = commit(repo, "chore(alpha): release v1.2.4")
    command(repo, "git", "push", "-q", "origin", "main")
    gh.pr.update(merged=True, state="closed", merge_commit_sha=merge,
                 merged_at="2026-12-17T10:03:00Z",
                 merged_by={"login": "release-app[bot]", "type": "Bot"})
    write(repo, "later.txt", "Later main change\n")
    later = commit(repo, "docs: advance main")
    command(repo, "git", "push", "-q", "origin", "main")
    gh.main = later
    gh.writes.clear()
    return base, head, merge, gh


@pytest.mark.parametrize("draft", [True, False])
def test_tag_exact_merge_sha_and_retry_preserves_release_text(repo, monkeypatch, draft):
    _, _, merge, gh = merged_release(repo, monkeypatch)
    for index in range(100):
        gh.releases[f"other/v{index}"] = {"tag_name": f"other/v{index}", "draft": True}
    assert release(repo) == "https://example.test/draft"
    assert gh.tags["alpha/v1.2.4"]["object"]["sha"] == merge
    assert gh.releases["alpha/v1.2.4"]["target_commitish"] == merge
    assert gh.releases["alpha/v1.2.4"]["draft"] is False
    assert gh.releases["alpha/v1.2.4"]["body"] == "No shipped changes since the previous release."
    gh.releases["alpha/v1.2.4"].update(body="Human edited text", draft=draft)
    writes = len(gh.writes)
    with pytest.raises(opening.ReleaseError, match="Conflicting or edited release"):
        release(repo)
    assert len(gh.writes) == writes
    assert gh.releases["alpha/v1.2.4"]["body"] == "Human edited text"
    assert gh.releases["alpha/v1.2.4"]["draft"] is draft


def test_tag_conflict_does_not_move_tag(repo, monkeypatch):
    _, _, merge, gh = merged_release(repo, monkeypatch)
    gh.tags["alpha/v1.2.4"] = {"object": {"type": "commit", "sha": gh.main}}
    with pytest.raises(opening.ReleaseError, match="will not be moved"):
        release(repo)
    assert gh.writes == []
    assert gh.tags["alpha/v1.2.4"]["object"]["sha"] == gh.main


def test_tag_partial_failure_retries_draft_only(repo, monkeypatch):
    _, _, merge, gh = merged_release(repo, monkeypatch)
    gh.fail_release = True
    with pytest.raises(opening.ReleaseError, match="Draft creation failed"):
        release(repo)
    assert gh.tags["alpha/v1.2.4"]["object"]["sha"] == merge
    gh.fail_release = False
    assert release(repo) == "https://example.test/draft"
    assert len([p for p, _ in gh.writes if p == "git/refs"]) == 1


def test_draft_creation_recovers_lost_success_response(repo, monkeypatch):
    _, _, merge, gh = merged_release(repo, monkeypatch)

    def lost_response(root, repo_name, path, **kwargs):
        result = gh.api(root, repo_name, path, **kwargs)
        if path == "releases":
            raise opening.ReleaseError("Lost successful draft response")
        return result

    monkeypatch.setattr(tagging, "gh_api", lost_response)
    assert release(repo) == "https://example.test/draft"
    assert release(repo) == "https://example.test/draft"
    assert len([p for p, _ in gh.writes if p == "releases"]) == 1


def test_tag_rejects_latest_main_and_changed_reviewed_tree(repo, monkeypatch):
    _, _, merge, gh = merged_release(repo, monkeypatch)
    with pytest.raises(opening.ReleaseError, match="head changed"):
        reconciling.reconcile(7, base_sha=IDENTITIES[repo][0], head_sha=gh.main,
                              root=repo, actor="release-app[bot]")
    gh.pr["head"]["sha"] = gh.main
    with pytest.raises(opening.ReleaseError):
        release(repo)
    assert gh.writes == []


@pytest.mark.parametrize("order", ["review-first", "ci-first"])
def test_last_eligible_event_releases_once_without_a_waiting_runner(repo, monkeypatch, order, tmp_path):
    summary = tmp_path / "summary"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    base, head, gh = prepared(monkeypatch, repo)
    gh.writes.clear()
    if order == "review-first":
        gh.ci_conclusion = None
    else:
        gh.reviews = []
    with pytest.raises(opening.ReleaseError):
        release(repo)
    assert gh.writes == []
    gh.ci_conclusion, gh.reviews = "success", None
    assert release(repo) == "https://example.test/draft"
    merge = gh.pr["merge_commit_sha"]
    assert command(repo, "git", "show", "-s", "--format=%P", merge) == base
    assert command(repo, "git", "rev-parse", merge + "^{tree}") == command(repo, "git", "rev-parse", head + "^{tree}")
    assert gh.tags["alpha/v1.2.4"]["object"]["sha"] == merge
    assert gh.releases["alpha/v1.2.4"]["draft"] is False
    effects = deepcopy(gh.writes)
    assert "Published and verified" in summary.read_text()
    assert "https://github.com/nilpath/test/releases/tag/alpha/v1.2.4" in summary.read_text()
    assert merge in summary.read_text()
    assert "runtime downloads" not in summary.read_text()
    summary.unlink()
    assert release(repo) == "https://example.test/draft"
    assert "Verified existing release" in summary.read_text()
    assert "Published and verified" not in summary.read_text()
    assert gh.writes == effects
    assert [path for path, _ in gh.writes] == [
        f"statuses/{head}", "pulls/7/merge", "git/refs", "releases", "releases/90",
    ]


@pytest.mark.parametrize("review_case", [
    "none", "wrong-head", "dismissed", "blocking", "old-blocking", "bot",
    "before-push", "missing-push-time", "author",
])
def test_review_state_cannot_authorize_a_release(repo, monkeypatch, review_case):
    _, head, gh = prepared(monkeypatch, repo)
    gh.writes.clear()
    approval = {
        "id": 1, "state": "APPROVED", "commit_id": head,
        "user": {"login": "maintainer", "type": "User"}, "submitted_at": "2026-12-17T10:01:00Z",
    }
    gh.reviews = [approval]
    if review_case == "none":
        gh.reviews = []
    elif review_case == "wrong-head":
        approval["commit_id"] = "a" * 40
    elif review_case == "dismissed":
        approval["state"] = "DISMISSED"
    elif review_case in {"blocking", "old-blocking"}:
        gh.reviews.append({**approval, "id": 2, "state": "CHANGES_REQUESTED",
                           "commit_id": head if review_case == "blocking" else "a" * 40,
                           "user": {"login": "other", "type": "User"}})
    elif review_case == "bot":
        approval["user"]["type"] = "Bot"
    elif review_case == "before-push":
        gh.pushed_at = "2026-12-17T10:02:00Z"
    elif review_case == "missing-push-time":
        gh.pushed_at = None
    elif review_case == "author":
        approval["user"]["login"] = "release-app[bot]"
    with pytest.raises(opening.ReleaseError):
        release(repo)
    assert gh.writes == []
    assert gh.pr["merged"] is False


@pytest.mark.parametrize("access", [
    {"permission": "read", "role_name": "read"},
    {"permission": "write", "role_name": "write"},
    {"permission": "write", "role_name": "custom"},
    {"permission": "admin"},
])
def test_release_approval_requires_an_explicit_maintain_or_admin_role(repo, monkeypatch, access):
    _, _, gh = prepared(monkeypatch, repo)
    gh.permissions["maintainer"] = access
    gh.writes.clear()
    with pytest.raises(opening.ReleaseError, match="approval"):
        release(repo)
    assert gh.writes == []


def test_latest_review_supersedes_blocking_but_a_comment_does_not_dismiss_approval(repo, monkeypatch):
    _, head, gh = prepared(monkeypatch, repo)
    gh.permissions["maintainer"] = {"permission": "admin", "role_name": "admin"}
    gh.reviews = [
        {"id": 1, "state": "CHANGES_REQUESTED", "commit_id": head,
         "user": {"login": "maintainer", "type": "User"}, "submitted_at": "2026-12-17T10:00:00Z"},
        {"id": 2, "state": "APPROVED", "commit_id": head,
         "user": {"login": "maintainer", "type": "User"}, "submitted_at": "2026-12-17T10:01:00Z"},
        {"id": 3, "state": "COMMENTED", "commit_id": head,
         "user": {"login": "maintainer", "type": "User"}, "submitted_at": "2026-12-17T10:02:00Z"},
    ]
    assert release(repo) == "https://example.test/draft"
    assert gh.releases["alpha/v1.2.4"]["draft"] is False


@pytest.mark.parametrize("failure", [
    "failed", "cancelled", "pending", "no-exact-job", "wrong-workflow", "wrong-event",
    "wrong-head", "fork", "missing-required", "other-required", "wrong-producer",
])
def test_only_current_exact_ci_with_known_provenance_can_release(repo, monkeypatch, failure):
    _, head, gh = prepared(monkeypatch, repo)
    gh.writes.clear()
    if failure in {"failed", "cancelled", "pending"}:
        gh.ci_conclusion = {"failed": "failure", "cancelled": "cancelled", "pending": None}[failure]
    elif failure == "no-exact-job":
        gh.ci_jobs.remove("exact-release / verify")
    elif failure == "missing-required":
        gh.ci_jobs.remove("test-static")
    elif failure == "other-required":
        gh.rules[0]["parameters"]["required_status_checks"].append({"context": "new-rule", "integration_id": 15368})
    elif failure == "wrong-producer":
        gh.rules[0]["parameters"]["required_status_checks"][0]["integration_id"] = 99
    else:
        original = gh.ci_run

        def incorrect_run():
            value = original()
            if failure == "wrong-workflow":
                value["workflow_id"] = 90
            elif failure == "wrong-event":
                value["event"] = "workflow_dispatch"
            elif failure == "wrong-head":
                value["head_sha"] = "a" * 40
            elif failure == "fork":
                value["head_repository"]["full_name"] = "fork/test"
            return value

        monkeypatch.setattr(gh, "ci_run", incorrect_run)
    with pytest.raises(opening.ReleaseError):
        release(repo)
    assert gh.writes == []
    assert gh.pr["head"]["sha"] == head


@pytest.mark.parametrize("case", ["author", "draft", "fork", "commit-actor", "tag", "draft-release"])
def test_conflicting_release_authority_has_no_effect(repo, monkeypatch, case):
    base, head, gh = prepared(monkeypatch, repo)
    gh.writes.clear()
    if case == "author":
        gh.pr["user"] = {"login": "maintainer", "type": "User"}
    elif case == "draft":
        gh.pr["draft"] = True
    elif case == "fork":
        gh.pr["head"]["repo"]["full_name"] = "fork/test"
    elif case == "commit-actor":
        gh.commit_actor = "other-app[bot]"
    elif case == "tag":
        gh.tags["alpha/v1.2.4"] = {"object": {"type": "commit", "sha": base}}
    elif case == "draft-release":
        gh.releases["alpha/v1.2.4"] = {"tag_name": "alpha/v1.2.4", "draft": True, "body": "Different"}
    with pytest.raises(opening.ReleaseError):
        release(repo)
    assert gh.writes == []
    assert command(repo, "git", "ls-remote", "origin", gh.pr["head"]["ref"]).split()[0] == head


@pytest.mark.parametrize("stage", ["statuses", "merge", "tag", "draft", "publish-check"])
def test_review_is_revalidated_before_each_next_effect(repo, monkeypatch, stage):
    _, head, gh = prepared(monkeypatch, repo)
    gh.writes.clear()
    target = {
        "statuses": f"statuses/{head}", "merge": "pulls/7/merge",
        "tag": "git/refs", "draft": "releases", "publish-check": "releases/90",
    }[stage]

    def revoke(path, fields):
        if path == target:
            gh.reviews = []

    gh.before = revoke
    with pytest.raises(opening.ReleaseError):
        release(repo)
    paths = [path for path, _ in gh.writes]
    expected = [f"statuses/{head}", "pulls/7/merge", "git/refs", "releases"]
    assert paths == expected[:{"statuses": 1, "merge": 2, "tag": 3, "draft": 4, "publish-check": 4}[stage]]


@pytest.mark.parametrize("interruption", ["merge-response", "publish", "publish-response"])
def test_failure_replay_uses_the_original_squash_and_does_not_bump_again(repo, monkeypatch, interruption):
    base, head, gh = prepared(monkeypatch, repo)
    original = gh.api
    lost = False

    def interrupted(root, repo_name, path, **kwargs):
        nonlocal lost
        if interruption == "publish":
            gh.fail_publish = not lost
        result = original(root, repo_name, path, **kwargs)
        if not lost and ((interruption == "merge-response" and path == "pulls/7/merge")
                         or (interruption == "publish-response" and path == "releases/90" and kwargs.get("draft") is False)):
            lost = True
            raise opening.ReleaseError("Lost successful response")
        return result

    for module in (reconciling, tagging):
        monkeypatch.setattr(module, "gh_api", interrupted)
    if interruption == "merge-response":
        assert release(repo) == "https://example.test/draft"
    else:
        with pytest.raises(opening.ReleaseError):
            release(repo)
        lost = True
    merge = gh.pr["merge_commit_sha"]
    command(repo, "git", "checkout", "--detach", "-q", merge)
    write(repo, "later.txt", "An unrelated later commit\n")
    later = commit(repo, "docs: advance protected main")
    command(repo, "git", "push", "-q", "origin", f"{later}:refs/heads/main")
    gh.main = later
    assert release(repo) == "https://example.test/draft"
    assert gh.tags["alpha/v1.2.4"]["object"]["sha"] == merge
    assert gh.releases["alpha/v1.2.4"]["target_commitish"] == merge
    assert command(repo, "git", "show", "-s", "--format=%P", merge) == base
    command(repo, "git", "tag", "alpha/v1.2.4", merge)
    assert preparing.open_release_pr("alpha", "patch", base, "release-app[bot]", 1234, root=repo) == "https://example.test/pr/7"
    assert gh.pr["head"]["sha"] == head
    assert [path for path, _ in gh.writes].count("pulls/7/merge") == 1


@pytest.mark.parametrize("case", ["missing", "dismissed", "after-merge", "non-app-merge"])
def test_merged_recovery_never_infers_human_approval(repo, monkeypatch, case):
    _, head, _, gh = merged_release(repo, monkeypatch)
    if case == "missing":
        gh.reviews = []
    elif case == "dismissed":
        gh.reviews = [{"id": 1, "state": "DISMISSED", "user": {"login": "maintainer", "type": "User"},
                       "submitted_at": "2026-12-17T10:01:00Z"}]
    elif case == "after-merge":
        gh.reviews = [{"id": 1, "state": "APPROVED", "commit_id": head,
                       "user": {"login": "maintainer", "type": "User"}, "submitted_at": "2026-12-17T10:04:00Z"}]
    else:
        gh.pr["merged_by"] = {"login": "maintainer", "type": "User"}
    with pytest.raises(opening.ReleaseError):
        release(repo)
    assert gh.writes == []
    assert gh.tags == {}


@pytest.mark.parametrize("source_event,associated", [
    ("pull_request", True), ("pull_request", False),
    ("pull_request_review", True), ("pull_request_review", False),
])
def test_wake_resolves_live_same_repo_exact_head_even_without_association(repo, monkeypatch, source_event, associated):
    base, head, gh = prepared(monkeypatch, repo)
    gh.source = gh.ci_run()
    gh.source.update(event=source_event, workflow_id=11 if source_event == "pull_request" else 12,
                     pull_requests=[{"number": 7}] if associated else [])
    gh.writes.clear()
    assert reconciling.resolve_event({"workflow_run": {"id": 50}}, "workflow_run",
                                    root=repo, actor="release-app[bot]") == {
        "pr": "7", "base": base, "head": head, "merged": "false",
    }
    assert gh.writes == []


@pytest.mark.parametrize("case", ["workflow", "head", "actor", "ambiguous"])
def test_wake_does_not_trust_names_or_stale_associations(repo, monkeypatch, case):
    _, _, gh = prepared(monkeypatch, repo)
    gh.source = gh.ci_run()
    if case == "workflow":
        gh.source["workflow_id"] = 99
    elif case == "head":
        gh.source["head_sha"] = "a" * 40
    elif case == "actor":
        gh.pr["user"]["login"] = "other-app[bot]"
    else:
        gh.source["pull_requests"] = [{"number": 7}, {"number": 7}]
    gh.writes.clear()
    with pytest.raises(opening.ReleaseError):
        reconciling.resolve_event({"workflow_run": {"id": 50}}, "workflow_run",
                                 root=repo, actor="release-app[bot]")
    assert gh.writes == []


def test_closed_event_recovers_the_same_identity_after_main_advances(repo, monkeypatch):
    base, head, _, gh = merged_release(repo, monkeypatch)
    assert reconciling.resolve_event({"action": "closed", "pull_request": {"number": 7, "head": {"sha": head}}},
                                    "pull_request_target", root=repo, actor="release-app[bot]") == {
        "pr": "7", "base": base, "head": head, "merged": "true",
    }
    assert release(repo) == "https://example.test/draft"
    assert gh.releases["alpha/v1.2.4"]["draft"] is False


def test_fresh_dispatch_requires_closing_and_retiring_a_stale_branch(repo, monkeypatch):
    base, head, gh = prepared(monkeypatch, repo)
    write(repo, "later.txt", "New protected source\n")
    fresh_base = commit(repo, "docs: advance main before approval")
    command(repo, "git", "push", "-q", "origin", f"{fresh_base}:refs/heads/main")
    gh.main = fresh_base
    with pytest.raises(opening.ReleaseError):
        preparing.open_release_pr("alpha", "patch", fresh_base, "release-app[bot]", 1234, root=repo)
    gh.pr["state"] = "closed"
    with pytest.raises(opening.ReleaseError, match="explicitly retired"):
        preparing.open_release_pr("alpha", "patch", fresh_base, "release-app[bot]", 1234, root=repo)
    command(repo, "git", "push", "-q", "origin", ":refs/heads/release/alpha-v1.2.4")
    gh.pr["base"]["sha"] = fresh_base
    assert preparing.open_release_pr("alpha", "patch", fresh_base, "release-app[bot]", 1234, root=repo) == "https://example.test/pr/7"
    assert command(repo, "git", "show", "-s", "--format=%P", gh.pr["head"]["sha"]) == fresh_base
    assert gh.pr["head"]["sha"] != head
    assert gh.pr["state"] == "open"


def test_dispatch_recovers_a_lost_pr_creation_response_without_another_commit(repo, monkeypatch):
    base = command(repo, "git", "rev-parse", "HEAD")
    gh = connect(monkeypatch, repo, base, None)

    def interrupted(root, repo_name, path, **kwargs):
        result = gh.api(root, repo_name, path, **kwargs)
        if path == "pulls":
            raise opening.ReleaseError("Lost PR response")
        return result

    monkeypatch.setattr(preparing, "gh_api", interrupted)
    with pytest.raises(opening.ReleaseError, match="Lost PR response"):
        preparing.open_release_pr("alpha", "patch", base, "release-app[bot]", 1234, root=repo)
    head = gh.pr["head"]["sha"]
    assert preparing.open_release_pr("alpha", "patch", base, "release-app[bot]", 1234, root=repo) == "https://example.test/pr/7"
    assert gh.pr["head"]["sha"] == head
    assert [path for path, _ in gh.writes] == ["pulls"]


@pytest.mark.parametrize("case", ["wrong-pr", "wrong-base", "old-success", "absent-association"])
def test_ci_association_and_latest_attempt_are_not_substituted(repo, monkeypatch, case):
    _, head, gh = prepared(monkeypatch, repo)
    original = gh.api

    def ci_responses(root, repo_name, path, **kwargs):
        data = original(root, repo_name, path, **kwargs)
        if path.startswith("actions/workflows/11/runs?"):
            current = data["workflow_runs"][0]
            if case == "wrong-pr":
                current["pull_requests"][0]["number"] = 8
            elif case == "wrong-base":
                current["pull_requests"][0]["base"]["sha"] = "a" * 40
            elif case == "old-success":
                data["total_count"] = 2
                data["workflow_runs"].append({**current, "id": 51, "run_number": 11, "conclusion": "failure"})
            else:
                current["pull_requests"] = []
        return data

    monkeypatch.setattr(reconciling, "gh_api", ci_responses)
    monkeypatch.setattr(preparing, "gh_api", ci_responses)
    gh.writes.clear()
    if case == "absent-association":
        assert release(repo) == "https://example.test/draft"
        assert gh.releases["alpha/v1.2.4"]["draft"] is False
    else:
        with pytest.raises(opening.ReleaseError):
            release(repo)
        assert gh.writes == []
        assert gh.pr["head"]["sha"] == head


@pytest.mark.parametrize("case", [
    "missing", "actor", "actor-type", "before", "after", "after-pr", "missing-time",
    "push", "same-sha", "force-push", "delete", "recreate",
])
def test_branch_activity_not_commit_author_controls_release_authority(repo, monkeypatch, case):
    base, head, gh = prepared(monkeypatch, repo)
    creation = gh.creation()
    gh.activities = [creation]
    gh.writes.clear()
    if case == "missing":
        gh.activities = []
    elif case == "actor":
        creation["actor"]["login"] = "maintainer"
    elif case == "actor-type":
        creation["actor"]["type"] = "User"
    elif case in {"before", "after"}:
        creation[case] = base
    elif case == "after-pr":
        creation["timestamp"] = "2026-12-17T10:00:31Z"
    elif case == "missing-time":
        creation["timestamp"] = None
    else:
        kind = {"push": "push", "same-sha": "push", "force-push": "force_push",
                "delete": "branch_deletion", "recreate": "branch_creation"}[case]
        gh.activities.insert(0, {
            **deepcopy(creation), "activity_type": kind, "timestamp": "2026-12-17T10:00:20Z",
            "before": head, "after": head if case == "same-sha" else base,
        })
    with pytest.raises(opening.ReleaseError):
        release(repo)
    assert gh.writes == []
    assert gh.pr["merged"] is False


def test_branch_adoption_checks_actual_actor_before_opening_pr(repo, monkeypatch):
    base = command(repo, "git", "rev-parse", "HEAD")
    gh = connect(monkeypatch, repo, base, None)
    original = preparing.git

    def interrupted(root, *args):
        result = original(root, *args)
        if "push" in args:
            raise opening.ReleaseError("Lost push response")
        return result

    monkeypatch.setattr(preparing, "git", interrupted)
    with pytest.raises(opening.ReleaseError, match="Lost push response"):
        preparing.open_release_pr("alpha", "patch", base, "release-app[bot]", 1234, root=repo)
    gh.activity_actor = "forged-app[bot]"
    with pytest.raises(opening.ReleaseError, match="created by the configured App"):
        preparing.open_release_pr("alpha", "patch", base, "release-app[bot]", 1234, root=repo)
    assert gh.writes == []
    assert gh.created is False
    gh.activity_actor = "release-app[bot]"
    assert preparing.open_release_pr("alpha", "patch", base, "release-app[bot]", 1234, root=repo) == "https://example.test/pr/7"


def test_dispatch_checks_observed_creation_before_opening_initial_pr(repo, monkeypatch):
    base = command(repo, "git", "rev-parse", "HEAD")
    gh = connect(monkeypatch, repo, base, None)
    gh.activity_actor = "forged-app[bot]"
    with pytest.raises(opening.ReleaseError, match="created by the configured App"):
        preparing.open_release_pr("alpha", "patch", base, "release-app[bot]", 1234, root=repo)
    assert gh.writes == []
    assert gh.created is False
    gh.activity_actor = "release-app[bot]"
    assert preparing.open_release_pr("alpha", "patch", base, "release-app[bot]", 1234, root=repo) == "https://example.test/pr/7"


def test_activity_pages_keep_original_identity_after_postmerge_branch_reuse(repo, monkeypatch):
    base, head, merge, gh = merged_release(repo, monkeypatch)
    creation = gh.creation()
    gh.activities = [
        {**deepcopy(creation), "activity_type": "push", "timestamp": "2026-12-17T10:05:00Z",
         "before": base, "after": gh.main},
        {**deepcopy(creation), "timestamp": "2026-12-17T10:04:00Z", "after": base},
        {**deepcopy(creation), "activity_type": "branch_deletion", "timestamp": "2026-12-17T10:03:01Z",
         "before": head, "after": "0" * 40},
    ] + [
        {**deepcopy(creation), "activity_type": "pr_merge", "timestamp": "2026-12-17T10:03:00Z"}
        for _ in range(98)
    ] + [creation]
    command(repo, "git", "push", "-q", "origin", ":refs/heads/release/alpha-v1.2.4")
    assert release(repo) == "https://example.test/draft"
    assert gh.tags["alpha/v1.2.4"]["object"]["sha"] == merge


@pytest.mark.parametrize("case", ["pending-id", "ineligible-blocker", "same-push-time", "same-merge-time"])
def test_review_submission_chronology_and_eligibility(repo, monkeypatch, case):
    if case == "same-merge-time":
        _, head, _, gh = merged_release(repo, monkeypatch)
    else:
        _, head, gh = prepared(monkeypatch, repo)
    gh.writes.clear()
    approval = {
        "id": 1, "state": "APPROVED", "commit_id": head,
        "user": {"login": "maintainer", "type": "User"}, "submitted_at": "2026-12-17T10:01:00Z",
    }
    gh.reviews = [approval]
    if case == "pending-id":
        gh.reviews.append({**deepcopy(approval), "id": 2, "state": "CHANGES_REQUESTED",
                           "submitted_at": "2026-12-17T10:00:40Z"})
    elif case == "ineligible-blocker":
        gh.reviews.append({**deepcopy(approval), "id": 2, "state": "CHANGES_REQUESTED",
                           "user": {"login": "outsider", "type": "User"}})
        gh.permissions["outsider"] = {"permission": "read", "role_name": "read"}
    else:
        approval["submitted_at"] = gh.pushed_at if case == "same-push-time" else gh.pr["merged_at"]
    if case.startswith("same-"):
        with pytest.raises(opening.ReleaseError, match="approval"):
            release(repo)
        assert gh.writes == []
    else:
        assert release(repo) == "https://example.test/draft"


@pytest.mark.parametrize("case", ["changed-head", "changed-base", "unprotected-parent"])
def test_resolved_revision_is_bound_before_rendering(repo, monkeypatch, case):
    base, head, gh = prepared(monkeypatch, repo)
    write(repo, "tools/executable-candidate.txt", "This newly observed parent must never render.\n")
    new_base = commit(repo, "test: untrusted parent")
    tree = command(repo, "git", "rev-parse", head + "^{tree}")
    new_head = command(repo, "git", "commit-tree", tree, "-p", new_base, "-m", "New candidate")
    command(repo, "git", "push", "-q", "origin", f"{new_head}:refs/heads/changed")
    gh.pr["head"]["sha"] = new_head
    gh.pr["base"]["sha"] = new_base
    gh.writes.clear()
    if case != "unprotected-parent":
        command(repo, "git", "push", "-q", "origin", f"{new_base}:refs/heads/main")
        gh.main = new_base
    if case == "changed-base":
        IDENTITIES[repo] = base, new_head
    elif case == "unprotected-parent":
        IDENTITIES[repo] = new_base, new_head
    monkeypatch.setattr(preparing, "render_release", lambda *args: pytest.fail("Rendered an unbound revision"))
    with pytest.raises(opening.ReleaseError, match="head changed|prepared App commit|protected main history"):
        release(repo)
    assert gh.writes == []


def test_volatile_open_pr_mergeability_does_not_invalidate_authorization(repo, monkeypatch):
    _, _, gh = prepared(monkeypatch, repo)
    counter = 0

    def volatile(path, fields):
        nonlocal counter
        if path == "pulls/7" and not gh.pr["merged"]:
            counter += 1
            gh.pr.update(mergeable=counter % 2 == 0, mergeable_state="unknown",
                         merge_commit_sha=f"{counter:040x}", updated_at=f"volatile-{counter}")

    gh.before = volatile
    assert release(repo) == "https://example.test/draft"


@pytest.mark.parametrize("case", ["updated-at", "postmerge-run", "postmerge-job", "failed-run", "failed-latest-job", "partial-rerun"])
def test_premerge_ci_uses_creation_and_effective_job_completion(repo, monkeypatch, case):
    _, _, merge, gh = merged_release(repo, monkeypatch)
    current = gh.ci_run()
    current["pull_requests"] = []
    current["updated_at"] = "2026-12-17T10:06:00Z"
    gh.ci_runs = [current]
    gh.jobs = gh.api(repo, "nilpath/test", "actions/runs/50/jobs?filter=all&per_page=100&page=1")["jobs"]
    if case in {"postmerge-run", "failed-run"}:
        gh.ci_runs.append({**deepcopy(current), "id": 51, "run_number": 11, "conclusion": "failure",
                           "created_at": "2026-12-17T10:04:00Z" if case == "postmerge-run" else "2026-12-17T10:01:00Z"})
    elif case == "postmerge-job":
        gh.jobs[0]["completed_at"] = "2026-12-17T10:04:00Z"
    elif case in {"failed-latest-job", "partial-rerun"}:
        gh.jobs.append({**gh.jobs[0], "id": 200,
                        "conclusion": "failure" if case == "failed-latest-job" else "success"})
        current["run_attempt"] = 2
        gh.jobs[0]["conclusion"] = "failure"
    if case in {"postmerge-job", "failed-run", "failed-latest-job"}:
        with pytest.raises(opening.ReleaseError, match="already squashed but publication is blocked"):
            release(repo)
        assert gh.writes == []
    else:
        assert release(repo) == "https://example.test/draft"
        assert gh.tags["alpha/v1.2.4"]["object"]["sha"] == merge


@pytest.mark.parametrize("original_result,rerun_result", [
    ("success", "success"), ("success", "failure"), ("failure", "success"), ("in-progress", "success"),
])
def test_postmerge_rerun_cannot_replace_the_latest_premerge_ci_attempt(
    repo, monkeypatch, original_result, rerun_result,
):
    _, _, merge, gh = merged_release(repo, monkeypatch)
    original = gh.ci_run()
    original["pull_requests"] = []
    original["conclusion"] = None if original_result == "in-progress" else original_result
    original["status"] = "in_progress" if original_result == "in-progress" else "completed"
    gh.attempts[1] = original
    gh.attempt_jobs[1] = gh.api(repo, "nilpath/test", "actions/runs/50/jobs?filter=all&per_page=100&page=1")["jobs"]
    gh.ci_runs = [{
        **deepcopy(original), "status": "completed", "conclusion": rerun_result, "run_attempt": 2,
        "run_started_at": "2026-12-17T10:04:00Z", "updated_at": "2026-12-17T10:06:00Z",
    }]
    gh.jobs = [{**job, "id": job["id"] + 100, "completed_at": "2026-12-17T10:05:00Z"}
               for job in gh.attempt_jobs[1]]
    if original_result == "success":
        assert release(repo) == "https://example.test/draft"
        assert gh.tags["alpha/v1.2.4"]["object"]["sha"] == merge
    else:
        with pytest.raises(opening.ReleaseError, match="already squashed but publication is blocked"):
            release(repo)
        assert gh.writes == []


@pytest.mark.parametrize("case", ["not-strict", "no-last-push", "no-review", "unbound-producer", "exact-required"])
def test_release_requires_live_ruleset_contract(repo, monkeypatch, case):
    _, _, gh = prepared(monkeypatch, repo)
    gh.writes.clear()
    if case == "not-strict":
        gh.rules[0]["parameters"]["strict_required_status_checks_policy"] = False
    elif case == "no-last-push":
        gh.rules[1]["parameters"]["require_last_push_approval"] = False
    elif case == "no-review":
        gh.rules[1]["parameters"]["required_approving_review_count"] = 0
    elif case == "unbound-producer":
        gh.rules[0]["parameters"]["required_status_checks"][0]["integration_id"] = None
    else:
        gh.rules[0]["parameters"]["required_status_checks"].append({
            "context": "exact-release / verify", "integration_id": 15368,
        })
    if case == "exact-required":
        assert release(repo) == "https://example.test/draft"
    else:
        with pytest.raises(opening.ReleaseError):
            release(repo)
        assert gh.writes == []


@pytest.mark.parametrize("case", ["fork", "main-push", "manual", "feature", "closed-unmerged"])
def test_irrelevant_wakes_are_noops(repo, monkeypatch, case):
    _, _, gh = prepared(monkeypatch, repo)
    gh.source = gh.ci_run()
    if case == "fork":
        gh.source["head_repository"]["full_name"] = "fork/test"
    elif case == "main-push":
        gh.source.update(event="push", head_branch="main")
    elif case == "manual":
        gh.source["event"] = "workflow_dispatch"
    elif case == "feature":
        gh.source["head_branch"] = "feature/ordinary"
    else:
        gh.pr["state"] = "closed"
    gh.writes.clear()
    assert reconciling.resolve_event({"workflow_run": {"id": 50}}, "workflow_run",
                                    root=repo, actor="release-app[bot]") is None
    assert gh.writes == []


def test_retired_request_retry_adopts_only_the_new_app_head_after_interrupted_push(repo, monkeypatch):
    base, old_head, gh = prepared(monkeypatch, repo)
    gh.pr["state"] = "closed"
    command(repo, "git", "push", "-q", "origin", ":refs/heads/release/alpha-v1.2.4")
    write(repo, "later.txt", "A fresh protected request\n")
    fresh_base = commit(repo, "docs: fresh base")
    command(repo, "git", "push", "-q", "origin", "HEAD:main")
    gh.main = fresh_base
    original = preparing.git
    pushes = []

    def interrupted(root, *args):
        result = original(root, *args)
        if "push" in args:
            pushes.append(args)
            gh.activity_head = None
            gh.activities = [gh.creation()]
            raise opening.ReleaseError("Lost fresh push response")
        return result

    monkeypatch.setattr(preparing, "git", interrupted)
    with pytest.raises(opening.ReleaseError, match="Lost fresh push response"):
        preparing.open_release_pr("alpha", "patch", fresh_base, "release-app[bot]", 1234, root=repo)
    new_head = command(repo, "git", "ls-remote", "origin", gh.pr["head"]["ref"]).split()[0]
    assert new_head != old_head
    gh.pr["base"]["sha"] = fresh_base
    assert preparing.open_release_pr("alpha", "patch", fresh_base, "release-app[bot]", 1234, root=repo) == "https://example.test/pr/7"
    assert gh.pr["head"]["sha"] == new_head
    assert len(pushes) == 1
    assert command(repo, "git", "show", "-s", "--format=%P", new_head) == fresh_base


def test_existing_release_draft_prevents_branch_or_pr_creation(repo, monkeypatch):
    base = command(repo, "git", "rev-parse", "HEAD")
    gh = connect(monkeypatch, repo, base, None)
    gh.releases["alpha/v1.2.4"] = {"tag_name": "alpha/v1.2.4", "draft": True}
    with pytest.raises(opening.ReleaseError, match="Target release already exists"):
        preparing.open_release_pr("alpha", "patch", base, "release-app[bot]", 1234, root=repo)
    assert command(repo, "git", "ls-remote", "origin", gh.pr["head"]["ref"]) == ""
    assert gh.writes == []


@pytest.mark.parametrize("merged", [False, True])
def test_reconcile_cli_only_waits_successfully_before_squash(repo, monkeypatch, capsys, merged, tmp_path):
    summary = tmp_path / "summary"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    if merged:
        base, head, _, gh = merged_release(repo, monkeypatch)
    else:
        base, head, gh = prepared(monkeypatch, repo)
    gh.reviews = []
    gh.writes.clear()
    original = reconciling.reconcile
    monkeypatch.setattr(reconciling, "reconcile", lambda number, **kwargs: original(
        number, root=repo, actor="release-app[bot]", **kwargs,
    ))
    monkeypatch.setattr(sys, "argv", [
        "reconcile_release.py", "--pr", "7", "--base-sha", base, "--head-sha", head,
    ])
    if merged:
        with pytest.raises(SystemExit) as failure:
            reconciling.main()
        assert failure.value.code == 1
        assert "already squashed but publication is blocked" in capsys.readouterr().err
        assert "Failed" in summary.read_text()
    else:
        reconciling.main()
        assert "Waiting for an eligible human approval of the final push" in summary.read_text()
        assert json.loads(capsys.readouterr().out.splitlines()[-1]) == {
            "pr": 7, "decision": "waiting", "reason": "Waiting for an eligible human approval of the final push",
        }
    assert gh.writes == []


def test_summary_is_optional_and_warns_on_write_failure(monkeypatch, tmp_path, capsys):
    opening.write_release_summary("Waiting")
    assert not capsys.readouterr().err
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path))
    opening.write_release_summary("Published and verified")
    assert "warning" in capsys.readouterr().err


def test_release_draft_race_is_rejected_before_pr_creation(repo, monkeypatch):
    base = command(repo, "git", "rev-parse", "HEAD")
    gh = connect(monkeypatch, repo, base, None)
    original = preparing.git

    def competing_draft(root, *args):
        result = original(root, *args)
        if "push" in args:
            gh.releases["alpha/v1.2.4"] = {"tag_name": "alpha/v1.2.4", "draft": True}
        return result

    monkeypatch.setattr(preparing, "git", competing_draft)
    with pytest.raises(opening.ReleaseError, match="Target release already exists"):
        preparing.open_release_pr("alpha", "patch", base, "release-app[bot]", 1234, root=repo)
    assert gh.writes == []
    assert gh.created is False
