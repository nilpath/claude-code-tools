"""Behavior of nstack's draft pull request publisher.

Uses a real local git repository with a bare "origin" remote and a fake `gh`
executable on PATH that records every call, so no network or GitHub account
is involved.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest

from .native_preview import native_plugin_dir, seed_runtime

pytestmark = pytest.mark.native_compiler
ORACLE = Path(__file__).parent / "fixtures/python/publish"

FAKE_GH = r'''#!/bin/sh
set -eu
printf '%s\0' "$#" "$@" >> "$FAKE_GH_LOG"
number=${FAKE_GH_NUMBER:-1}
url="https://example.invalid/acme/demo/pull/$number"
case "$1 $2" in
    'auth status') exit "${FAKE_GH_AUTH_EXIT:-0}" ;;
    'pr list')
        if [ "${9:-}" = "--limit" ]; then
            printf '%s\n' "$FAKE_GH_MORE"
        elif [ -f "$FAKE_GH_CREATED" ]; then
            printf '[{"number":%s,"isCrossRepository":false}]\n' "$number"
        else
            printf '%s\n' "${FAKE_GH_LIST:-[]}"
        fi ;;
    'pr create')
        : > "$FAKE_GH_CREATED"
        if [ -n "${FAKE_GH_CREATE_EXIT:-}" ]; then
            printf 'could not create pull request\n' >&2
            exit "$FAKE_GH_CREATE_EXIT"
        fi
        printf '%s\n' "${FAKE_GH_CREATE_OUTPUT-$url}" ;;
    'pr view')
        [ "$3" = "$number" ]
        if [ -n "${FAKE_GH_STALE_ONCE:-}" ] && [ ! -f "$FAKE_GH_VIEWED" ]; then
            head=stale
        else
            head=${FAKE_GH_HEAD:-$(git --git-dir="$FAKE_ORIGIN" rev-parse refs/heads/nstack/demo)}
        fi
        : > "$FAKE_GH_VIEWED"
        printf '{"number":%s,"url":"%s","isDraft":%s,"headRefOid":"%s","baseRefName":"%s","state":"%s"}\n' \
            "$number" "$url" "${FAKE_GH_DRAFT:-true}" "$head" "${FAKE_GH_BASE:-main}" "${FAKE_GH_STATE:-OPEN}" ;;
    *) exit 99 ;;
esac
'''


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def origin_git(repo, *args: str) -> str:
    # Bare repositories are addressed explicitly so safe.bareRepository=explicit is respected.
    return git(repo["tmp"], f"--git-dir={repo['origin']}", *args)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    for key in list(os.environ):
        if key.startswith(("GIT_", "GH_", "GITHUB_")):
            monkeypatch.delenv(key)
    home = tmp_path / "home"
    home.mkdir()
    for key, value in {
        "HOME": str(home), "XDG_CONFIG_HOME": str(home), "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_ALLOW_PROTOCOL": "file", "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C",
        "GIT_AUTHOR_DATE": "2024-01-02T03:04:05Z", "GIT_COMMITTER_DATE": "2024-01-02T03:04:05Z",
    }.items():
        monkeypatch.setenv(key, value)
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "--bare", "-b", "main", str(origin)], check=True, capture_output=True)
    work = tmp_path / "work"
    work.mkdir()
    git(work, "init", "-b", "main")
    git(work, "config", "user.email", "test@example.invalid")
    git(work, "config", "user.name", "Test")
    (work / "README.md").write_text("demo\n")
    git(work, "add", "README.md")
    git(work, "commit", "-m", "Initial commit")
    git(work, "remote", "add", "origin", str(origin))
    git(work, "push", "-u", "origin", "main")

    bin_dir = tmp_path / "fixture tools"
    bin_dir.mkdir()
    seed_runtime(home, bin_dir)
    for tool in ("git", "uname"):
        (bin_dir / tool).symlink_to(shutil.which(tool))
    gh = bin_dir / "gh"
    gh.write_text(FAKE_GH)
    gh.chmod(0o755)
    body = tmp_path / "body.md"
    body.write_text("## Summary\nDemo change.\n")
    log = tmp_path / "events"
    hook = origin / "hooks/post-receive"
    hook.write_text("#!/bin/sh\nwhile read -r old new ref; do\n"
                    f"  printf '%s\\0' 3 push \"$ref\" \"$new\" >> {shlex.quote(str(log))}\ndone\n")
    hook.chmod(0o755)
    env = {
        "HOME": str(home), "PATH": str(bin_dir), "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0", "GIT_ALLOW_PROTOCOL": "file", "LC_ALL": "C",
        "FAKE_GH_LOG": str(log), "FAKE_GH_CREATED": str(tmp_path / "created"),
        "FAKE_GH_VIEWED": str(tmp_path / "viewed"), "FAKE_ORIGIN": str(origin),
        "NSTACK_PUBLISH_RETRY_DELAY": "0",
        "NSTACK_PUBLISH_ATTEMPTS": "2",
    }
    return {"work": work, "origin": origin, "env": env, "body": body, "tmp": tmp_path}


def feature_commit(repo, branch="nstack/demo"):
    work = repo["work"]
    git(work, "switch", "-c", branch)
    (work / "feature.txt").write_text("feature\n")
    git(work, "add", "feature.txt")
    git(work, "commit", "-m", "Add feature")


def invoke(repo, args, client="copilot"):
    helper = native_plugin_dir(client) / "bin/nstack"
    return subprocess.run(
        [str(helper), "publish-draft", *args], cwd=repo["work"], env=repo["env"],
        capture_output=True, text=True, timeout=10,
    )


def publish(repo, *extra, base="main") -> tuple[int, dict]:
    proc = invoke(repo, ["--base", base, "--title", "Demo", "--body-file", str(repo["body"]), *extra])
    assert proc.stderr == ""
    return proc.returncode, json.loads(proc.stdout)


def events(repo) -> list[list[str]]:
    log = Path(repo["env"]["FAKE_GH_LOG"])
    fields = iter(log.read_bytes().decode().split("\0")[:-1] if log.exists() else [])
    return [[next(fields) for _ in range(int(count))] for count in fields]


def gh_calls(repo) -> list[list[str]]:
    return [e for e in events(repo) if e[0] != "push"]


@pytest.mark.parametrize(("client", "name", "settings"), [
    ("claude", "create", {}), ("copilot", "create", {}), ("codex", "create", {}),
    ("copilot", "existing", {"FAKE_GH_DRAFT": "false", "FAKE_GH_BASE": "release/\u00e9tape-\U0001f6a7",
                             "FAKE_GH_LIST": '[{"number":1,"isCrossRepository":false}]'}),
    ("copilot", "auth", {"FAKE_GH_AUTH_EXIT": "1"}),
    ("copilot", "stale", {"FAKE_GH_HEAD": "0" * 40}),
])
def test_installed_publication_matches_python_trace(repo, client, name, settings):
    feature_commit(repo)
    repo["env"].update(settings)
    head = git(repo["work"], "rev-parse", "HEAD")
    proc = invoke(repo, ["--base", "main", "--title", "Demo", "--body-file", str(repo["body"])], client)
    assert {
        "status": proc.returncode, "stdout": proc.stdout.replace(head, "$HEAD"), "stderr": proc.stderr,
        "events": [[v.replace(head, "$HEAD").replace(str(repo["body"]), "$BODY") for v in event]
                   for event in events(repo)],
    } == json.loads((ORACLE / f"{name}.json").read_text())
    refs = origin_git(repo, "for-each-ref", "--format=%(objectname)", "refs/heads/nstack/demo")
    assert refs == ("" if name == "auth" else head)


def test_reuses_an_existing_open_pull_request(repo):
    feature_commit(repo)
    publish(repo)
    (repo["work"] / "feature.txt").write_text("feature v2\n")
    git(repo["work"], "commit", "-am", "Refine feature")
    code, data = publish(repo)
    assert code == 0, data
    assert data["action"] == "existing"
    assert data["number"] == 1
    assert data["head_sha"] == git(repo["work"], "rev-parse", "HEAD")
    assert sum(1 for c in gh_calls(repo) if c[:2] == ["pr", "create"]) == 1


def test_refuses_to_publish_from_the_base_branch(repo):
    code, data = publish(repo)
    assert code == 1
    assert data["error"]["code"] == "on_base_branch"
    assert gh_calls(repo) == []


def test_refuses_when_there_is_nothing_to_publish(repo):
    git(repo["work"], "switch", "-c", "nstack/empty")
    code, data = publish(repo)
    assert (code, data["error"]["code"]) == (1, "nothing_to_publish")
    assert events(repo) == []


@pytest.mark.parametrize("reason", ["detached_head", "unknown_base", "unknown_remote", "missing_body", "unreadable_body", "gh_missing"])
def test_preflight_has_no_remote_side_effects(repo, reason):
    feature_commit(repo)
    args = []
    if reason == "detached_head":
        git(repo["work"], "switch", "--detach")
    elif reason == "unknown_base":
        args = ["--base=unknown"]
    elif reason == "unknown_remote":
        args = ["--remote=unknown"]
    elif reason == "missing_body":
        repo["body"].unlink()
    elif reason == "unreadable_body":
        repo["body"].chmod(0)
        if os.access(repo["body"], os.R_OK):
            pytest.skip("fixture user can read a mode-000 file")
    elif reason == "gh_missing":
        (Path(repo["env"]["PATH"]) / "gh").unlink()
    code, data = publish(repo, *args)
    assert (code, data["error"]["code"]) == (1, "missing_body" if reason == "unreadable_body" else reason)
    assert events(repo) == []
    assert origin_git(repo, "for-each-ref", "--format=%(refname)", "refs/heads") == "refs/heads/main"


def test_rejected_push_is_not_forced(repo):
    feature_commit(repo)
    publish(repo)
    other = repo["tmp"] / "other"
    subprocess.run(["git", "clone", "-b", "nstack/demo", str(repo["origin"]), str(other)], check=True, capture_output=True)
    git(other, "config", "user.email", "other@example.invalid")
    git(other, "config", "user.name", "Other")
    (other / "other.txt").write_text("other\n")
    git(other, "add", "other.txt")
    git(other, "commit", "-m", "Someone else's commit")
    git(other, "push")
    remote_head = origin_git(repo, "rev-parse", "nstack/demo")
    (repo["work"] / "feature.txt").write_text("diverged\n")
    git(repo["work"], "commit", "-am", "Diverge")
    code, data = publish(repo)
    assert data["error"]["code"] == "push_rejected"
    assert origin_git(repo, "rev-parse", "nstack/demo") == remote_head


@pytest.mark.parametrize(("setting", "code"), [
    ({"FAKE_GH_CREATE_EXIT": "1"}, "pr_create_failed"),
    ({"FAKE_GH_CREATE_OUTPUT": ""}, "verification_failed"),
])
def test_lost_create_receipt_is_never_retried(repo, setting, code):
    feature_commit(repo)
    repo["env"].update(setting)
    rc, data = publish(repo)
    assert (rc, data["error"]["code"], data["error"]["branch"]) == (1, code, "nstack/demo")
    assert Path(repo["env"]["FAKE_GH_CREATED"]).is_file()
    assert [c[:2] for c in gh_calls(repo)] == [["auth", "status"], ["pr", "list"], ["pr", "create"]]


def test_stale_then_exact_head_only_retries_the_read(repo):
    feature_commit(repo)
    repo["env"]["FAKE_GH_STALE_ONCE"] = "1"
    code, data = publish(repo)
    assert code == 0 and data["head_sha"] == git(repo["work"], "rev-parse", "HEAD")
    assert [c[:2] for c in gh_calls(repo)] == [
        ["auth", "status"], ["pr", "list"], ["pr", "create"], ["pr", "view"], ["pr", "view"],
    ]


@pytest.mark.parametrize(("settings", "message"), [
    ({"FAKE_GH_DRAFT": "false"}, "not a draft"), ({"FAKE_GH_STATE": "CLOSED"}, "state is CLOSED"),
])
def test_verification_observes_but_never_repairs_the_pr(repo, settings, message):
    feature_commit(repo)
    repo["env"].update(settings)
    code, data = publish(repo)
    assert (code, data["error"]["code"]) == (1, "verification_failed")
    assert message in data["error"]["message"]
    assert [c[:2] for c in gh_calls(repo)] == [["auth", "status"], ["pr", "list"], ["pr", "create"], ["pr", "view"]]


def test_reports_uncommitted_changes_left_behind(repo):
    feature_commit(repo)
    (repo["work"] / "README.md").write_text("local edit\n")
    code, data = publish(repo)
    assert code == 0, data
    assert data["uncommitted_changes_left"] is True
    assert (repo["work"] / "README.md").read_text() == "local edit\n"
    assert origin_git(repo, "show", "refs/heads/nstack/demo:README.md") == "demo"


def test_ignores_a_fork_pull_request_that_reuses_the_branch_name(repo):
    feature_commit(repo)
    repo["env"].update(FAKE_GH_LIST='[{"number":1,"isCrossRepository":true}]', FAKE_GH_NUMBER="2")
    code, data = publish(repo)
    assert code == 0, data
    assert data["action"] == "created"
    assert data["number"] == 2
    assert data["is_draft"] is True
    view = next(c for c in gh_calls(repo) if c[:2] == ["pr", "view"])
    assert view[2] == "2"


def test_multiple_qualifying_prs_stop_before_create_or_view(repo):
    feature_commit(repo)
    repo["env"]["FAKE_GH_LIST"] = json.dumps([
        {"number": 1, "isCrossRepository": False}, {"number": 2, "isCrossRepository": False},
    ])
    code, data = publish(repo)
    assert (code, data["error"]["code"]) == (1, "ambiguous_pr")
    assert [c[:2] for c in gh_calls(repo)] == [["auth", "status"], ["pr", "list"]]


def test_full_fork_list_cannot_hide_a_qualifying_pr(repo):
    feature_commit(repo)
    forks = [{"number": n, "isCrossRepository": True} for n in range(2, 32)]
    repo["env"].update(FAKE_GH_LIST=json.dumps(forks),
                       FAKE_GH_MORE=json.dumps(forks + [{"number": 1, "isCrossRepository": False}]))
    code, data = publish(repo)
    assert code == 0 and data["action"] == "existing"
    assert [c[:2] for c in gh_calls(repo)] == [["auth", "status"], ["pr", "list"], ["pr", "list"], ["pr", "view"]]


def test_unusable_gh_is_a_process_failure_before_push(repo):
    feature_commit(repo)
    (Path(repo["env"]["PATH"]) / "gh").write_text("#!/nonexistent-fixture-interpreter\n")
    proc = invoke(repo, ["--base", "main", "--title", "Demo", "--body-file", str(repo["body"])])
    assert proc.returncode == 1 and not proc.stdout and "gh" in proc.stderr
    assert events(repo) == []


@pytest.mark.parametrize("reply", ["null", "not-json", '[{"number":1}]'])
def test_indeterminate_list_is_not_permission_to_create(repo, reply):
    feature_commit(repo)
    repo["env"]["FAKE_GH_LIST"] = reply
    proc = invoke(repo, ["--base", "main", "--title", "Demo", "--body-file", str(repo["body"])])
    assert proc.returncode == 1 and not proc.stdout and proc.stderr
    assert [c[:2] for c in gh_calls(repo)] == [["auth", "status"], ["pr", "list"]]


def test_only_the_selected_branch_and_remote_are_pushed(repo):
    feature_commit(repo)
    work = repo["work"]
    second = repo["tmp"] / "second.git"
    git(work, "init", "--bare", "-b", "main", str(second))
    git(work, "remote", "add", "second", str(second))
    git(work, "config", "push.followTags", "true")
    git(work, "tag", "-a", "fixture", "-m", "This tag must not be sent")
    repo["env"]["FAKE_ORIGIN"] = str(second)
    code, data = publish(repo, "--remote", "second")
    assert code == 0, data
    assert git(work, f"--git-dir={second}", "for-each-ref", "--format=%(refname)") == "refs/heads/nstack/demo"
    assert origin_git(repo, "for-each-ref", "--format=%(refname)") == "refs/heads/main"
