from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest
import yaml

from tools.ci_suites import PLUGINS, SUITES, affected

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github/workflows"


@pytest.mark.parametrize("paths,expected", [
    (["src/plugins/nstack/hooks/hook.py"], {"nstack"}),
    (["tests/plugins/git-tools/test_review.py"], {"git-tools"}),
    (["src/plugins/authoring-tools/plugin.yaml", "dist/copilot/plugins/authoring-tools/plugin.json",
      ".github/plugin/marketplace.json", "README.md", "CHANGELOG.md"], {"authoring-tools"}),
    (["src/plugins/documentation/plugin.yaml"], {"documentation", "engineering-workflow"}),
    (["src/plugins/git-tools/skills/gh-pr-review/SKILL.md.j2"], {"git-tools", "engineering-workflow"}),
    ([".github/workflows/ci-nstack.yml", "tools/buildkit/tests/test_buildkit.py"], {"nstack", "buildkit"}),
    (["tools/prepare_release.py"], {"buildkit"}),
    ([".github/workflows/release-readiness.yml", ".github/workflows/release-publish.yml"], {"buildkit"}),
    (["tools/buildkit/src/buildkit/build.py"], SUITES),
    (["src/harnesses/copilot.yaml"], SUITES),
    (["tests/conftest.py"], SUITES),
    (["unknown shared input"], SUITES),
])
def test_affected_suites(paths, expected):
    assert affected(paths) == expected


def test_cross_plugin_move_selects_both_sides(tmp_path):
    def git(*args):
        return subprocess.check_output(["git", "-c", "user.name=Fixture", "-c", "user.email=ci@example.test",
                                        *args], cwd=tmp_path, text=True).strip()

    git("init", "-q")
    old = tmp_path / "tests/plugins/nstack/test_old.py"
    new = tmp_path / "tests/plugins/authoring-tools/test_new.py"
    old.parent.mkdir(parents=True)
    new.parent.mkdir(parents=True)
    old.write_text("test selection\n")
    git("add", ".")
    git("commit", "-qm", "base")
    base = git("rev-parse", "HEAD")
    old.rename(new)
    git("add", "-A")
    git("commit", "-qm", "move across plugins")
    output = subprocess.check_output(
        [sys.executable, ROOT / "tools/ci_suites.py"], cwd=tmp_path, text=True,
        env={**os.environ, "PR_BASE": base},
    )
    assert json.loads(output.removeprefix("suites=")) == ["authoring-tools", "nstack"]


def test_every_plugin_has_a_routed_suite():
    jobs = yaml.safe_load((WORKFLOWS / "ci.yml").read_text())["jobs"]
    assert PLUGINS == {p.parent.name for p in (ROOT / "src/plugins").glob("*/plugin.yaml")}
    assert set(jobs["test-static"]["needs"]) == {"changes", "common"} | SUITES
    for suite in SUITES:
        job = jobs[suite]
        assert job["if"] == f"contains(fromJSON(needs.changes.outputs.suites), '{suite}')"
        workflow = yaml.safe_load((ROOT / job["uses"]).read_text())
        if suite in PLUGINS:
            assert list((ROOT / "tests/plugins" / suite).glob("test_*.py"))
            assert any(f"pytest tests/plugins/{suite}/" in step.get("run", "")
                       for step in workflow["jobs"]["test"]["steps"])


@pytest.mark.parametrize("common,selected,unselected,passes", [
    ("success", "success", "skipped", True),
    ("failure", "success", "skipped", False),
    ("success", "failure", "skipped", False),
    ("success", "skipped", "skipped", False),
    ("success", "cancelled", "skipped", False),
])
def test_required_check_honors_suite_results(common, selected, unselected, passes):
    gate = yaml.safe_load((WORKFLOWS / "ci.yml").read_text())["jobs"]["test-static"]
    assert gate["if"] == "always()"
    jobs = {
        "changes": {"result": "success", "outputs": {"suites": '["nstack"]'}},
        "common": {"result": common}, "nstack": {"result": selected}, "git-tools": {"result": unselected},
    }
    result = subprocess.run([sys.executable, "-c", gate["steps"][0]["run"]],
                            env={**os.environ, "JOBS": json.dumps(jobs)}, capture_output=True)
    assert (result.returncode == 0) == passes, result.stderr


def test_generated_output_still_requires_exact_release_verification(tmp_path):
    jobs = yaml.safe_load((WORKFLOWS / "ci.yml").read_text())["jobs"]
    title = jobs["pr-title"]
    assert title["needs"] == "exact-release"
    guard = next(step for step in title["steps"] if step.get("name") == "Check generated files")
    assert guard["env"]["EXACT_RELEASE"] == "${{ needs.exact-release.result }}"
    (tmp_path / "trusted/tools").mkdir(parents=True)
    (tmp_path / "trusted/tools/check_generated.sh").symlink_to(ROOT / "tools/check_generated.sh")
    repo = tmp_path / "candidate"
    subprocess.run(["git", "init", "-q", repo], check=True)
    commit = ["git", "-c", "user.name=Fixture", "-c", "user.email=ci@example.test", "commit", "-qm"]
    subprocess.run([*commit, "base", "--allow-empty"], cwd=repo, check=True)
    base = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
    (repo / "dist").mkdir()
    (repo / "dist/file").write_text("candidate output")
    subprocess.run(["git", "add", "dist"], cwd=repo, check=True)
    subprocess.run([*commit, "generated change"], cwd=repo, check=True)
    for outcome in ("skipped", "failure", "cancelled", "success"):
        result = subprocess.run(["sh", "-ec", guard["run"]], cwd=tmp_path, capture_output=True,
                                env={**os.environ, "BASE_SHA": base, "EXACT_RELEASE": outcome})
        assert (result.returncode == 0) == (outcome == "success"), result.stderr


@pytest.fixture
def release_pr():
    return {
        "state": "open",
        "base": {"ref": "main", "sha": "a" * 40, "repo": {"full_name": "owner/repo"}},
        "head": {"ref": "feature", "sha": "b" * 40, "repo": {"full_name": "owner/repo"}},
        "changed_files": 1,
    }


@pytest.fixture
def run_readiness_reporter():
    job = yaml.safe_load((WORKFLOWS / "release-readiness.yml").read_text())["jobs"]["report"]
    run = job["steps"][0]["run"]
    assert run.startswith("python3 - <<'PY'\n")
    assert run.endswith("\nPY\n")
    script = run.removeprefix("python3 - <<'PY'\n").removesuffix("PY\n")
    harness = """
import io
import json
import os
import sys
from urllib.error import HTTPError, URLError
import urllib.request

responses = json.loads(os.environ["RESPONSES"])
calls = []

def urlopen(request, timeout):
    calls.append({
        "url": request.full_url,
        "method": request.get_method(),
        "payload": None if request.data is None else json.loads(request.data),
        "authorization": request.get_header("Authorization"),
        "timeout": timeout,
    })
    response = responses.pop(0)
    if response == "denied":
        raise HTTPError(request.full_url, 403, "denied", {}, None)
    if response == "unavailable":
        raise URLError("unavailable")
    if response == "invalid-json":
        return io.BytesIO(b"not json")
    return io.BytesIO(json.dumps(response).encode())

urllib.request.urlopen = urlopen
error = None
try:
    exec(compile(sys.stdin.read(), "release-reporter", "exec"), {})
except SystemExit as exc:
    if exc.code:
        error = str(exc)
except Exception as exc:
    error = type(exc).__name__ + ": " + str(exc)
print(json.dumps({"calls": calls, "error": error, "remaining": len(responses)}))
"""

    def run_reporter(responses):
        result = subprocess.run(
            [sys.executable, "-c", harness], input=script, text=True, capture_output=True,
            env={
                **os.environ,
                "RESPONSES": json.dumps(responses),
                "GH_TOKEN": "fixture-token",
                "GH_REPOSITORY": "owner/repo",
                "GH_API_URL": "https://api.example.test",
                "PR_NUMBER": "17",
                "EVENT_HEAD_SHA": "b" * 40,
            },
        )
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout.splitlines()[-1])

    return run_reporter


@pytest.mark.parametrize("head_repo", ["owner/repo", "contributor/fork"])
def test_readiness_posts_success_only_to_the_live_ordinary_head(
    release_pr, run_readiness_reporter, head_repo,
):
    release_pr["head"]["repo"]["full_name"] = head_repo
    result = run_readiness_reporter([
        release_pr, [{"filename": "src/plugins/nstack/plugin.yaml", "status": "modified"}],
        release_pr, {},
    ])
    assert result == {
        "error": None,
        "remaining": 0,
        "calls": [
            {"url": "https://api.example.test/repos/owner/repo/pulls/17", "method": "GET",
             "payload": None, "authorization": "Bearer fixture-token", "timeout": 30},
            {"url": "https://api.example.test/repos/owner/repo/pulls/17/files?per_page=100&page=1",
             "method": "GET", "payload": None, "authorization": "Bearer fixture-token", "timeout": 30},
            {"url": "https://api.example.test/repos/owner/repo/pulls/17", "method": "GET",
             "payload": None, "authorization": "Bearer fixture-token", "timeout": 30},
            {"url": f"https://api.example.test/repos/owner/repo/statuses/{'b' * 40}",
             "method": "POST", "payload": {
                 "state": "success", "context": "release-ready",
                 "description": "Ordinary PR head has no release-owned changes",
             }, "authorization": "Bearer fixture-token", "timeout": 30},
        ],
    }


@pytest.mark.parametrize("path", [
    "dist/copilot/plugins/nstack/bin/nstack",
    ".claude-plugin/marketplace.json",
    ".agents/plugins/marketplace.json",
    ".github/plugin/marketplace.json",
])
@pytest.mark.parametrize("status", ["added", "removed", "modified", "changed"])
def test_readiness_excludes_all_generated_changes(
    release_pr, run_readiness_reporter, path, status,
):
    result = run_readiness_reporter([release_pr, [{"filename": path, "status": status}]])
    assert result["error"] is None
    assert [call["method"] for call in result["calls"]] == ["GET", "GET"]
    assert result["remaining"] == 0


@pytest.mark.parametrize("path", [
    "dist/old", ".claude-plugin/marketplace.json",
    ".agents/plugins/marketplace.json", ".github/plugin/marketplace.json",
])
@pytest.mark.parametrize("out_of_generated", [True, False])
def test_readiness_checks_both_rename_paths(
    release_pr, run_readiness_reporter, path, out_of_generated,
):
    old, new = (path, "src/moved") if out_of_generated else ("src/old", path)
    result = run_readiness_reporter([
        release_pr, [{"filename": new, "previous_filename": old, "status": "renamed"}],
    ])
    assert result["error"] is None
    assert [call["method"] for call in result["calls"]] == ["GET", "GET"]


@pytest.mark.parametrize("last_path,expected_methods", [
    ("src/last", ["GET", "GET", "GET", "GET", "POST"]),
    ("dist/later-page", ["GET", "GET", "GET"]),
])
def test_readiness_reads_later_file_pages(
    release_pr, run_readiness_reporter, last_path, expected_methods,
):
    release_pr["changed_files"] = 101
    first = [{"filename": f"src/file-{i}", "status": "modified"} for i in range(100)]
    result = run_readiness_reporter([
        release_pr, first, [{"filename": last_path, "status": "modified"}], release_pr, {},
    ])
    assert result["error"] is None
    assert [call["method"] for call in result["calls"]] == expected_methods
    assert result["calls"][2]["url"].endswith("/files?per_page=100&page=2")


def test_readiness_reads_the_terminal_page_after_a_full_page(release_pr, run_readiness_reporter):
    release_pr["changed_files"] = 100
    files = [{"filename": f"src/file-{i}", "status": "modified"} for i in range(100)]
    result = run_readiness_reporter([release_pr, files, [], release_pr, {}])
    assert result["error"] is None
    assert result["remaining"] == 0
    assert [call["method"] for call in result["calls"]] == ["GET", "GET", "GET", "GET", "POST"]
    assert result["calls"][2]["url"].endswith("/files?per_page=100&page=2")


def test_readiness_fails_when_a_later_page_is_denied(release_pr, run_readiness_reporter):
    release_pr["changed_files"] = 101
    files = [{"filename": f"src/file-{i}", "status": "modified"} for i in range(100)]
    result = run_readiness_reporter([release_pr, files, "denied"])
    assert result["error"] == "HTTPError: HTTP Error 403: denied"
    assert [call["method"] for call in result["calls"]] == ["GET", "GET", "GET"]
    assert result["calls"][2]["url"].endswith("/files?per_page=100&page=2")


def test_readiness_accepts_source_renames_and_unprotected_path_prefixes(
    release_pr, run_readiness_reporter,
):
    files = [
        {"filename": "src/new", "previous_filename": "src/old", "status": "renamed"},
        {"filename": "distribution/file", "status": "added"},
        {"filename": "src/dist/file", "status": "modified"},
        {"filename": ".agents/plugins/marketplace.json.backup", "status": "modified"},
    ]
    release_pr["changed_files"] = len(files)
    result = run_readiness_reporter([release_pr, files, release_pr, {}])
    assert result["error"] is None
    assert result["calls"][-1]["payload"] == {
        "state": "success", "context": "release-ready",
        "description": "Ordinary PR head has no release-owned changes",
    }


@pytest.mark.parametrize("field,value", [
    (("head", "ref"), "release/nstack-v1.2.3"),
    (("head", "sha"), "c" * 40),
    (("base", "ref"), "other"),
    (("base", "repo", "full_name"), "other/repo"),
    (("state",), "closed"),
])
def test_readiness_skips_noncurrent_or_nonordinary_snapshots(
    release_pr, run_readiness_reporter, field, value,
):
    target = release_pr
    for key in field[:-1]:
        target = target[key]
    target[field[-1]] = value
    result = run_readiness_reporter([release_pr])
    assert result["error"] is None
    assert [call["method"] for call in result["calls"]] == ["GET"]


def test_readiness_excludes_fork_release_branches(release_pr, run_readiness_reporter):
    release_pr["head"]["repo"]["full_name"] = "contributor/fork"
    release_pr["head"]["ref"] = "release/nstack-v1.2.3"
    result = run_readiness_reporter([release_pr])
    assert result["error"] is None
    assert [call["method"] for call in result["calls"]] == ["GET"]


@pytest.mark.parametrize("field,value", [
    (("head", "ref"), "release/new"),
    (("head", "sha"), "c" * 40),
    (("head", "repo", "full_name"), "another/fork"),
    (("base", "ref"), "other"),
    (("base", "sha"), "d" * 40),
    (("changed_files",), 2),
    (("state",), "closed"),
])
def test_readiness_rejects_a_snapshot_changed_during_classification(
    release_pr, run_readiness_reporter, field, value,
):
    current = deepcopy(release_pr)
    target = current
    for key in field[:-1]:
        target = target[key]
    target[field[-1]] = value
    result = run_readiness_reporter([
        release_pr, [{"filename": "src/file", "status": "modified"}], current,
    ])
    assert result["error"] == "ValueError: PR snapshot changed during classification"
    assert [call["method"] for call in result["calls"]] == ["GET", "GET", "GET"]


@pytest.mark.parametrize("field", [
    ("base", "sha"), ("base", "ref"), ("base", "repo", "full_name"),
    ("head", "sha"), ("head", "ref"), ("head", "repo"), ("changed_files",),
])
def test_readiness_fails_on_missing_pr_metadata(
    release_pr, run_readiness_reporter, field,
):
    target = release_pr
    for key in field[:-1]:
        target = target[key]
    del target[field[-1]]
    result = run_readiness_reporter([release_pr])
    assert result["error"].startswith(("KeyError:", "TypeError:"))
    assert [call["method"] for call in result["calls"]] == ["GET"]


@pytest.mark.parametrize("count", [None, "1", True, -1, 0, 3001])
def test_readiness_fails_on_unusable_file_counts(release_pr, run_readiness_reporter, count):
    release_pr["changed_files"] = count
    result = run_readiness_reporter([release_pr])
    assert result["error"] == "ValueError: Incomplete or unsupported changed-file count"
    assert [call["method"] for call in result["calls"]] == ["GET"]


@pytest.mark.parametrize("side", ["base", "head"])
@pytest.mark.parametrize("sha", ["", None, "not-a-commit", "a" * 39, "a" * 41])
def test_readiness_fails_on_invalid_commit_metadata(
    release_pr, run_readiness_reporter, side, sha,
):
    release_pr[side]["sha"] = sha
    result = run_readiness_reporter([release_pr])
    expected = "Incomplete PR snapshot" if sha in ("", None) else "Invalid PR commit metadata"
    assert result["error"] == f"ValueError: {expected}"
    assert [call["method"] for call in result["calls"]] == ["GET"]


@pytest.mark.parametrize("files,error", [
    ([], "ValueError: Incomplete PR file list"),
    ([{"filename": "src/one", "status": "modified"},
      {"filename": "src/two", "status": "modified"}], "ValueError: PR file count changed"),
    ({}, "ValueError: Invalid PR file page"),
    ([{"filename": "src/file"}], "KeyError: 'status'"),
    ([{"status": "modified"}], "KeyError: 'filename'"),
    ([{"filename": "", "status": "modified"}], "ValueError: Incomplete PR file metadata"),
    ([{"filename": "src/file", "status": "unknown"}], "ValueError: Unknown PR file status"),
    ([{"filename": "src/moved", "status": "renamed"}], "KeyError: 'previous_filename'"),
    ([{"filename": "src/moved", "status": "renamed", "previous_filename": None}],
     "ValueError: Incomplete PR file metadata"),
])
def test_readiness_fails_on_incomplete_file_metadata(
    release_pr, run_readiness_reporter, files, error,
):
    result = run_readiness_reporter([release_pr, files])
    assert result["error"] == error
    assert [call["method"] for call in result["calls"]] == ["GET", "GET"]


def test_readiness_rejects_duplicate_files(release_pr, run_readiness_reporter):
    release_pr["changed_files"] = 2
    result = run_readiness_reporter([
        release_pr, [{"filename": "src/file", "status": "modified"}] * 2,
    ])
    assert result["error"] == "ValueError: Duplicate PR file metadata"
    assert [call["method"] for call in result["calls"]] == ["GET", "GET"]


@pytest.mark.parametrize("response", ["denied", "unavailable", "invalid-json"])
@pytest.mark.parametrize("stage", ["snapshot", "files", "recheck", "status"])
def test_readiness_surfaces_api_errors(release_pr, run_readiness_reporter, response, stage):
    preceding = [
        release_pr, [{"filename": "src/file", "status": "modified"}], release_pr,
    ]
    index = ["snapshot", "files", "recheck", "status"].index(stage)
    result = run_readiness_reporter([*preceding[:index], response])
    error_type = {
        "denied": "HTTPError:", "unavailable": "URLError:", "invalid-json": "JSONDecodeError:",
    }[response]
    assert result["error"].startswith(error_type)
    assert [call["method"] for call in result["calls"]] == ["GET"] * min(index + 1, 3) + (
        ["POST"] if index == 3 else []
    )
    assert result["remaining"] == 0


def test_readiness_events_permissions_and_release_isolation():
    workflow = yaml.safe_load((WORKFLOWS / "release-readiness.yml").read_text())
    assert set(workflow[True]) == {"pull_request_target"}
    assert set(workflow["jobs"]) == {"report"}
    events = workflow[True]["pull_request_target"]
    assert events == {
        "branches": ["main"],
        "types": ["opened", "synchronize", "reopened", "edited"],
    }
    report = workflow["jobs"]["report"]
    assert report["if"] == (
        "github.event.pull_request.user.login != vars.RELEASE_APP_BOT || "
        "!startsWith(github.event.pull_request.head.ref, 'release/')"
    )
    assert report["permissions"] == {"pull-requests": "read", "statuses": "write"}
    assert len(report["steps"]) == 1
    assert set(report["steps"][0]) == {"name", "env", "run"}
    assert report["steps"][0]["env"] == {
        "GH_TOKEN": "${{ github.token }}",
        "GH_REPOSITORY": "${{ github.repository }}",
        "PR_NUMBER": "${{ github.event.pull_request.number }}",
        "EVENT_HEAD_SHA": "${{ github.event.pull_request.head.sha }}",
        "GH_API_URL": "${{ github.api_url }}",
    }
    assert report["concurrency"] == {
        "group": "release-report-${{ github.event.pull_request.number }}",
        "cancel-in-progress": False,
    }


def test_release_publication_handles_both_completion_orders_and_merged_recovery():
    workflow = yaml.safe_load((WORKFLOWS / "release-publish.yml").read_text())
    sources = [yaml.safe_load((WORKFLOWS / path).read_text())["name"] for path in ("ci.yml", "release-review.yml")]
    assert workflow[True] == {
        "workflow_run": {"workflows": sources, "types": ["completed"], "branches": ["release/**"]},
        "pull_request_target": {"branches": ["main"], "types": ["closed"]},
    }
    assert set(workflow["jobs"]) == {"resolve", "reconcile"}
    assert "github.event.workflow_run.head_branch" in workflow["run-name"]
    assert "github.event.pull_request.number" in workflow["run-name"]
    reconcile = workflow["jobs"]["reconcile"]
    assert reconcile["concurrency"] == {
        "group": "release-pr-${{ needs.resolve.outputs.pr }}", "cancel-in-progress": False,
    }
    assert reconcile["needs"] == "resolve"
    assert "github.event_name == 'workflow_run'" in workflow["jobs"]["resolve"]["if"]
    assert "github.event.action == 'closed'" in workflow["jobs"]["resolve"]["if"]


def test_app_jobs_only_check_out_protected_code_without_candidate_caches_or_artifacts():
    prepare = yaml.safe_load((WORKFLOWS / "release.yml").read_text())
    assert set(prepare[True]) == {"workflow_dispatch"}
    assert set(prepare["jobs"]) == {"open_release_pr"}
    jobs = prepare["jobs"] | yaml.safe_load((WORKFLOWS / "release-publish.yml").read_text())["jobs"]
    assert jobs["resolve"]["permissions"] == {"contents": "read", "pull-requests": "read", "actions": "read"}
    for name in ("open_release_pr", "reconcile"):
        job = jobs[name]
        assert job["environment"] == "release"
        app = next(step for step in job["steps"] if step.get("uses", "").startswith("actions/create-github-app-token@"))
        assert {k: v for k, v in app["with"].items() if k.startswith("permission-")} == {
            "permission-contents": "write", "permission-pull-requests": "write",
        }
        for step in job["steps"]:
            action = step.get("uses", "")
            assert not any(word in action for word in ("download-artifact", "/cache", "upload-artifact"))
            if "setup-go@" in action:
                assert step["with"]["cache"] is False
            if "setup-uv@" in action:
                assert step["with"]["enable-cache"] is False
    dispatch = jobs["open_release_pr"]
    assert dispatch["if"] == "github.event_name == 'workflow_dispatch' && github.ref == 'refs/heads/main'"
    assert dispatch["env"]["BASE_SHA"] == "${{ github.sha }}"
    assert next(s for s in dispatch["steps"] if "checkout@" in s.get("uses", ""))["with"]["ref"] == "${{ github.sha }}"
    reconcile = jobs["reconcile"]
    assert next(s for s in reconcile["steps"] if "checkout@" in s.get("uses", ""))["with"] == {
        "ref": "${{ needs.resolve.outputs.base }}", "fetch-depth": 0, "persist-credentials": False,
    }
    app = next(s for s in reconcile["steps"] if "create-github-app-token@" in s.get("uses", ""))
    assert app["if"] == "needs.resolve.outputs.merged != 'true'"
    command = reconcile["steps"][-1]["run"]
    assert '--base-sha "$BASE_SHA" --head-sha "$HEAD_SHA"' in command
    review = yaml.safe_load((WORKFLOWS / "release-review.yml").read_text())
    assert review["permissions"] == {"contents": "read"}
    assert review[True]["pull_request_review"]["types"] == ["submitted", "edited", "dismissed"]
    steps = review["jobs"]["signal"]["steps"]
    assert len(steps) == 1 and set(steps[0]) == {"name", "run"}


@pytest.mark.parametrize("event_name,source_event,branch,repo,merged,expected", [
    ("workflow_run", "pull_request", "release/alpha-v1.2.4", "owner/repo", False, True),
    ("workflow_run", "pull_request_review", "release/alpha-v1.2.4", "owner/repo", False, True),
    ("workflow_run", "pull_request", "release/alpha-v1.2.4", "fork/repo", False, False),
    ("workflow_run", "push", "main", "owner/repo", False, False),
    ("workflow_run", "workflow_dispatch", "main", "owner/repo", False, False),
    ("workflow_run", "pull_request", "feature", "owner/repo", False, False),
    ("pull_request_target", "", "release/alpha-v1.2.4", "owner/repo", True, True),
    ("pull_request_target", "", "release/alpha-v1.2.4", "owner/repo", False, False),
    ("pull_request_target", "", "feature", "owner/repo", True, False),
])
def test_release_resolver_job_filters_irrelevant_wakes_before_runner_start(
    event_name, source_event, branch, repo, merged, expected,
):
    expression = yaml.safe_load((WORKFLOWS / "release-publish.yml").read_text())["jobs"]["resolve"]["if"]
    github = SimpleNamespace(
        event_name=event_name, repository="owner/repo",
        event=SimpleNamespace(
            action="closed",
            workflow_run=SimpleNamespace(
                event=source_event, head_branch=branch, head_repository=SimpleNamespace(full_name=repo),
            ),
            pull_request=SimpleNamespace(
                merged=merged, head=SimpleNamespace(ref=branch, repo=SimpleNamespace(full_name=repo)),
            ),
        ),
    )
    expression = expression.replace("&&", " and ").replace("||", " or ").replace("true", "True")
    assert eval(expression, {"__builtins__": {}, "startsWith": str.startswith}, {"github": github}) is expected
