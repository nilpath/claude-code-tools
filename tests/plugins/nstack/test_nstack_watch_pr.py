"""Installed watcher process boundary. The Go suite replays the pinned watcher oracles."""

import json
import os
import select
import shutil
import subprocess

import pytest

from .native_preview import native_plugin_dir, seed_runtime


pytestmark = pytest.mark.native_compiler
FACTS = {
    "mergeable": "MERGEABLE", "mergeStateStatus": "CLEAN", "reviewDecision": "APPROVED",
    "headRefOid": "head", "headRefName": "feature", "baseRefName": "main",
    "state": "OPEN", "mergedAt": None, "isDraft": False,
}
CONTEXT = {"owner": "owner", "repo": "repo", "number": 42}
EXPLICIT = ["--owner", "owner", "--repo", "repo", "--pr", "42"]


@pytest.fixture
def tools(tmp_path):
    tools = tmp_path / "os tools"
    tools.mkdir()
    seed_runtime(tmp_path, tools)
    (tools / "uname").symlink_to(shutil.which("uname"))
    return tools


def fixture_gh(tools, body):
    gh = tools / "gh"
    gh.write_text("#!/bin/sh\nset -eu\n" + body)
    gh.chmod(0o755)
    return gh


def watcher(harness):
    return [str(native_plugin_dir(harness) / "bin/nstack"), "watch-pr"]


@pytest.mark.parametrize("harness", ["claude", "copilot", "codex"])
def test_installed_status_without_python_or_go(harness, tools, tmp_path):
    facts = {**FACTS, "state": "MERGED"}
    fixture_gh(tools, (
        '[ "$*" = "pr view 42 --repo owner/repo --json '
        'mergeable,mergeStateStatus,reviewDecision,headRefOid,headRefName,baseRefName,state,mergedAt,isDraft" ]\n'
        f"printf '%s\\n' '{json.dumps(facts)}'\n"
    ))
    result = subprocess.run(
        [*watcher(harness), *EXPLICIT, "--status-only"], cwd=tmp_path,
        env={"HOME": str(tmp_path), "PATH": str(tools)}, capture_output=True, check=True, timeout=5,
    )
    assert result.stderr == b""
    event = json.loads(result.stdout)
    assert (event["sequence"], event["kind"], event["reason"], event["exitCode"]) == (1, "STATUS", "status-only", 0)
    assert event["rows"] == [{"kind": "merged", "context": CONTEXT, "facts": {"context": CONTEXT, **facts}}]


def test_installed_events_arrive_while_next_poll_is_blocked(tools, tmp_path):
    facts = json.dumps(FACTS)
    merged = json.dumps({**FACTS, "state": "MERGED"})
    fixture_gh(tools, f"""
case "$1 $2" in
    'pr view')
        if [ -f first-view ]; then
            printf 'reading\\n' > entered
            IFS= read -r release < gate
            printf '%s\\n' '{merged}'
        else
            : > first-view
            printf '%s\\n' '{facts}'
        fi ;;
    'api graphql')
        case "$4" in *'query ReviewThreads('*) ;; *) exit 99 ;; esac
        printf '%s\\n' '{{"data":{{"repository":{{"pullRequest":{{"reviewThreads":{{"nodes":[],"pageInfo":{{"hasNextPage":false,"endCursor":null}}}}}}}}}}}}' ;;
    'pr checks') printf '%s\\n' '[{{"name":"ci","state":"PENDING","bucket":"pending"}}]' ;;
    *) exit 99 ;;
esac
""")
    for fifo in ("entered", "gate"):
        os.mkfifo(tmp_path / fifo)
    with (tmp_path / "entered").open("r+b", buffering=0) as entered, (tmp_path / "gate").open("r+b", buffering=0) as gate:
        process = subprocess.Popen(
            [*watcher("copilot"), *EXPLICIT, "--queued-stack", "--stack-prs", "42", "--interval", ".001"],
            cwd=tmp_path, env={"PATH": str(tools), "HOME": str(tmp_path)},
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0,
        )
        try:
            assert select.select([entered], [], [], 5)[0], "watcher did not start its second PR read"
            assert entered.readline() == b"reading\n"
            for seq, kind in enumerate(("QUEUE", "STATUS", "WAITING"), start=1):
                assert select.select([process.stdout], [], [], 2)[0], "event was buffered until exit"
                event = json.loads(process.stdout.readline())
                assert (event["sequence"], event["kind"], event["terminal"]) == (seq, kind, False)
            assert process.poll() is None
        finally:
            gate.write(b"finish\n")
            try:
                stdout, stderr = process.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()
                raise
        assert process.returncode == 0 and stderr == b""
        terminal = json.loads(stdout)
        assert (terminal["sequence"], terminal["kind"], terminal["exitCode"]) == (4, "COMPLETE", 0)
        assert terminal["merged"] == [{"kind": "merged-pr", "context": CONTEXT, "mergedAt": None}]


def test_command_failure_and_missing_executable(tools, tmp_path):
    gh = fixture_gh(tools, "printf 'first\\rsecond\\377\\377\\342\\202\\nignored' >&2\nexit 2\n")
    argv = [*watcher("claude"), *EXPLICIT, "--max-query-errors", "1"]
    env = {"PATH": str(tools), "HOME": str(tmp_path)}
    failure = subprocess.run(argv, env=env, cwd=tmp_path, capture_output=True, timeout=5)
    assert failure.returncode == 7 and failure.stderr == b""
    assert json.loads(failure.stdout)["blocker"] == {
        "kind": "status-query", "failures": 1,
        "failure": {"kind": "command-exit", "retryable": True, "code": 2, "detail": "first\rsecond���"},
    }
    gh.unlink()
    missing = subprocess.run(argv, env=env, cwd=tmp_path, capture_output=True, timeout=5)
    assert missing.returncode == 1 and missing.stdout == b""
    assert b"gh" in missing.stderr and b"executable file not found" in missing.stderr
