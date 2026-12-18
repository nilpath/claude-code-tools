"""Behavioral tests and frozen upstream oracles for the standalone orch CLI.

Snapshots share captured file contents; setup writes replace repetitive commands.
"""

from datetime import datetime
from contextlib import ExitStack
import json
import os
from pathlib import Path
import re
import select
import shutil
import subprocess
import sys

import pytest
from .native_preview import native_plugin_dir, seed_runtime

pytestmark = pytest.mark.native_compiler
UNAME = shutil.which("uname")
FIXTURES = Path(__file__).parent / "fixtures/python/orch"
TIMESTAMP = r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z"
FILENAME = (r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}-[0-9]{2}-[0-9]{2}-[0-9]{3}Z"
            r"-[1-9][0-9]*-[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}\.tsv")
UNIT_HEADER = "id\ttrack\tstate\tbranch\tpr\tsha\tbrief\n"
LEDGER_HEADER = "pr\tsha\tverdict\tevidence\tverifier\tts\n"


def run_cli(tmp_path, argv, env=None):
    env = dict(env or {})
    search = env.pop("PATH", os.environ["PATH"])
    tools = tmp_path / "cli-tools"
    tools.mkdir(exist_ok=True)
    seed_runtime(tmp_path, tools)
    for name in ("uname", "git", "gh", "origin"):
        link = tools / name
        link.unlink(missing_ok=True)
        target = UNAME if name == "uname" else shutil.which(name, path=search)
        if target and (name in ("uname", "git") or Path(target).is_relative_to(tmp_path)):
            link.symlink_to(target)
    result = subprocess.run(
        [native_plugin_dir("copilot") / "bin/nstack", "orch", *map(str, argv)], cwd=tmp_path,
        env={"HOME": str(tmp_path), "NSTACK_HOME": str(tmp_path / "nstack"), "PATH": str(tools), **env},
        capture_output=True, timeout=10,
    )
    return subprocess.CompletedProcess(result.args, result.returncode, result.stdout.decode(), result.stderr.decode())


class CommandError(Exception):
    pass


@pytest.fixture
def store(tmp_path):
    class StoreCLI:
        path = tmp_path / "store"

        def __call__(self, *args):
            result = run_cli(tmp_path, ["--store", self.path, "--json", *args])
            if result.returncode:
                raise CommandError(result.stderr.removeprefix("error: ").rstrip("\n"))
            assert result.stderr == ""
            return json.loads(result.stdout)

    cli = StoreCLI()
    assert cli("init") == {"store": str(cli.path)}
    return cli


def test_unit_composition_optional_updates_duplicate_and_not_found(store):
    assert store("unit", "add", "u1", "--track", "build", "--brief", "briefs/u1.md") == {
        "id": "u1", "track": "build", "state": "pending", "branch": "", "pr": "",
        "sha": "", "brief": "briefs/u1.md",
    }
    assert store("unit", "add", "=SUM(A1)", "--track", "+build") == {
        "id": "'=SUM(A1)", "track": "'+build", "state": "pending", "branch": "",
        "pr": "", "sha": "", "brief": "",
    }
    expected = {"id": "u1", "track": "build", "state": "done", "branch": "nstack/u1",
                "pr": "184530", "sha": "abc123", "brief": "briefs/u1.md"}
    assert store("unit", "set", "u1", "--state", "done", "--branch", "nstack/u1", "--pr", 184530, "--sha", "abc123") == expected
    assert store("unit", "get", "u1") == expected
    assert store("unit", "list", "--state", "done", "--track", "build") == [expected]
    assert store("unit", "counts") == {"done": 1, "pending": 1}
    assert store("unit", "set", "u1", "--state", "review") == {**expected, "state": "review"}
    with pytest.raises(CommandError, match="unit u1 already exists"):
        store("unit", "add", "u1", "--track", "build")
    with pytest.raises(CommandError, match="unit missing not found"):
        store("unit", "set", "missing", "--state", "done")
    assert (store.path / "units.tsv").read_text() == (
        UNIT_HEADER + "u1\tbuild\treview\tnstack/u1\t184530\tabc123\tbriefs/u1.md\n"
        "'=SUM(A1)\t'+build\tpending\t\t\t\t\n"
    )


def test_ledger_replacement_keys_verdicts_and_missing(store):
    missing = run_cli(store.path.parent, ["--store", store.path, "--json", "ledger", "check", "184530", "abc123"])
    assert (missing.returncode, missing.stderr) == (2, "")
    assert json.loads(missing.stdout) == {"pr": "184530", "sha": "abc123", "verdict": "NOT-VERIFIED"}
    with pytest.raises(CommandError, match="verdict must be"):
        store("ledger", "record", 1, "sha", "looks-good", "--evidence", "report")
    recorded = store("ledger", "record", 184530, "abc123", "unit-test-verified", "--evidence", "reports/verify.md", "--verifier", "opus")
    datetime.strptime(recorded["ts"], "%Y-%m-%dT%H:%M:%S.%fZ")
    assert re.fullmatch(TIMESTAMP, recorded["ts"])
    assert {key: value for key, value in recorded.items() if key != "ts"} == {
        "pr": "184530", "sha": "abc123", "verdict": "unit-test-verified",
        "evidence": "reports/verify.md", "verifier": "opus",
    }
    assert store("ledger", "check", 184530, "abc123") == recorded
    assert store("ledger", "summary") == {"unit-test-verified": 1}
    store("ledger", "record", 184530, "abc123", "live-ui-verified", "--evidence", "reports/live.md")
    assert store("ledger", "check", 184530, "abc123")["verifier"] == ""
    assert store("ledger", "summary") == {"live-ui-verified": 1}
    for index, verdict in enumerate(("unit-test-verified", "type-check-only", "verifier-blocked", "verifier-failed"), 1):
        store("ledger", "record", index, "sha", verdict, "--evidence", "evidence")
    assert store("ledger", "summary") == {
        "live-ui-verified": 1, "type-check-only": 1, "unit-test-verified": 1,
        "verifier-blocked": 1, "verifier-failed": 1,
    }
    assert len((store.path / "ledger.tsv").read_text().splitlines()) == 6


def test_cli_lazy_lock_and_live_dead_unknown_diagnostics(store):
    path = store.path
    (path / ".orch.lock").write_text(f"{os.getpid()}\n")
    before = run_cli(path.parent, ["unit", "add", "blocked", "--track", "build", "--store", str(path)])
    assert (before.returncode, before.stdout, before.stderr) == (
        1, "", f"error: store lock held by pid {os.getpid()}\n",
    )
    read = run_cli(path.parent, ["--store", str(path), "unit", "list", "--force"])
    assert (read.returncode, read.stdout, read.stderr) == (0, "(no units)\n", "")
    assert (path / ".orch.lock").read_text() == f"{os.getpid()}\n"
    forced = run_cli(path.parent, ["--store", str(path), "unit", "add", "forced", "--track", "build", "--force"])
    assert (forced.returncode, forced.stdout, forced.stderr) == (
        0, "forced\tbuild\tpending\t\t\t\t\n", f"stealing store lock held by pid {os.getpid()}\n",
    )
    assert not (path / ".orch.lock").exists()
    exited = subprocess.Popen([sys.executable, "-S", "-c", "pass"])
    exited.wait()
    (path / ".orch.lock").write_text(f"{exited.pid}\n")
    stale = run_cli(path.parent, ["--store", str(path), "standing", "add", "Recovered."])
    assert (stale.returncode, stale.stdout, stale.stderr) == (
        0, "1. Recovered.\n", f"replacing stale store lock (pid {exited.pid} is dead)\n",
    )
    (path / ".orch.lock").write_text("")
    unknown = run_cli(path.parent, ["--store", str(path), "standing", "add", "Blocked."])
    assert (unknown.returncode, unknown.stdout, unknown.stderr) == (1, "", "error: store lock held by pid unknown\n")
    forced = run_cli(path.parent, ["--store", str(path), "--force", "standing", "add", "Explicit."])
    assert (forced.returncode, forced.stdout, forced.stderr) == (
        0, "2. Explicit.\n", "stealing store lock held by pid unknown\n",
    )
    assert not (path / ".orch.lock").exists()


def test_displaced_process_cannot_release_successors_lock(store, tmp_path):
    bin_dir = tmp_path / "blocking-tools"
    bin_dir.mkdir()
    (bin_dir / "uname").symlink_to(UNAME)
    seed_runtime(tmp_path, bin_dir)
    git = bin_dir / "git"
    git.write_text(
        '#!/bin/sh\n'
        'if [ "$3" = refs/remotes/origin/HEAD ]; then printf "origin/main\\n"; exit 0; fi\n'
        'printf "locked\\n" > "$ENTERED"\nIFS= read -r resume < "$RESUME"\n'
        'printf "controlled lookup failure\\n" >&2\nexit 1\n'
    )
    git.chmod(0o755)
    base = [native_plugin_dir("copilot") / "bin/nstack", "orch", "--store", store.path]
    with ExitStack() as stack:
        writers = []
        for i in range(2):
            channels = {}
            for name in ("ENTERED", "RESUME"):
                fifo = tmp_path / f"{name}-{i}"
                os.mkfifo(fifo)
                channels[name] = stack.enter_context(open(fifo, "r+b", buffering=0))
            proc = stack.enter_context(subprocess.Popen(
                [*base, *(["--force"] if i else []), "frontier", "set", "--repo", tmp_path],
                cwd=tmp_path, env={"PATH": str(bin_dir), "HOME": str(tmp_path),
                                   **{key: stream.name for key, stream in channels.items()}},
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            ))
            stack.callback(channels["RESUME"].write, b"\n")
            assert select.select([channels["ENTERED"]], [], [], 5)[0]
            assert channels["ENTERED"].read(7) == b"locked\n"
            assert (store.path / ".orch.lock").read_text() == f"{proc.pid}\n"
            if not i:
                before = (store.path / "units.tsv").read_bytes()
                blocked = run_cli(tmp_path, ["--store", store.path, "unit", "add", "blocked", "--track", "test"])
                assert (blocked.returncode, blocked.stdout, blocked.stderr) == (
                    1, "", f"error: store lock held by pid {proc.pid}\n",
                )
                assert (store.path / "units.tsv").read_bytes() == before
            writers.append((proc, channels["RESUME"]))

        for i, (proc, resume) in enumerate(writers):
            resume.write(b"\n")
            out, err = proc.communicate(timeout=5)
            assert (proc.returncode, out) == (1, b"")
            assert err.endswith(b"git symbolic-ref --short HEAD failed: controlled lookup failure\n")
            if not i:
                assert (store.path / ".orch.lock").read_text() == f"{writers[1][0].pid}\n"
            else:
                assert err.startswith(f"stealing store lock held by pid {writers[0][0].pid}\n".encode())
    assert not (store.path / ".orch.lock").exists()
    assert (store.path / "frontier.json").read_bytes() == b"{}\n"


def test_gates_standing_status_and_reresolution(store):
    store("unit", "add", "u1", "--track", "build")
    gate = {"kind": "open", "id": "release", "question": "Ship now?", "options": "ship,wait", "defaultAnswer": "wait"}
    assert store("gate", "park", "release", "--question", "Ship now?", "--options", "ship,wait", "--default", "wait") == gate
    assert store("standing", "add", "Never force push.") == {"number": 1, "line": "Never force push."}
    first = store("status")
    assert first["changed"] == "first render"
    assert first["summary"] == {"unitStates": {"pending": 1}, "ledgerVerdicts": {},
                                "frontierGeneration": 0, "openGateIds": ["release"]}
    assert "| release | open | Ship now? | ship,wait | wait |  |" in (store.path / "status.md").read_text()
    inode = (store.path / "status.md").stat().st_ino
    assert store("status")["changed"] == "no derived changes"
    assert (store.path / "status.md").stat().st_ino != inode
    assert store("gate", "resolve", "release", "--answer", "ship") == {**gate, "kind": "resolved", "answer": "ship"}
    assert store("status")["changed"] == "open gates 1->0"
    assert store("gate", "list") == []
    assert store("gate", "resolve", "release", "--answer", "wait")["answer"] == "wait"
    assert store("gate", "park", "release", "--question", "Changed?", "--options", "yes,no", "--default", "no") == {
        "kind": "open", "id": "release", "question": "Changed?", "options": "yes,no", "defaultAnswer": "no",
    }
    assert store("standing", "show") == [{"number": 1, "line": "Never force push."}]
    assert (store.path / "gates.md").read_text() == (
        "# Gates\n\n## release\n\n- Status: open\n- Question: Changed?\n- Options: yes,no\n- Default: no\n"
    )


@pytest.mark.parametrize("payload", [
    pytest.param("{", id="malformed-json"),
    pytest.param("[]", id="non-object"),
    pytest.param("{}", id="missing-fields"),
    pytest.param(
        '{"unitStates":{},"ledgerVerdicts":{},"frontierGeneration":"0","openGateIds":[]}',
        id="bad-generation",
    ),
    pytest.param(
        '{"unitStates":{"pending":-1},"ledgerVerdicts":{},"frontierGeneration":0,"openGateIds":[]}',
        id="bad-unit-count",
    ),
    pytest.param(
        '{"unitStates":{},"ledgerVerdicts":{"unit-test-verified":"1"},"frontierGeneration":0,"openGateIds":[]}',
        id="bad-ledger-count",
    ),
    pytest.param(
        '{"unitStates":{},"ledgerVerdicts":{},"frontierGeneration":0,"openGateIds":null}',
        id="bad-gate-list",
    ),
    pytest.param(
        '{"unitStates":{},"ledgerVerdicts":{},"frontierGeneration":0,"openGateIds":[1]}',
        id="non-string-gate-id",
    ),
])
def test_invalid_existing_status_summary_recovers_as_first_render(store, payload):
    store("unit", "add", "u1", "--track", "build")
    store("gate", "park", "release", "--question", "Ship now?", "--options", "ship,wait", "--default", "wait")
    path = store.path / "status.md"
    path.write_text(f"# Old status\n\n<!-- orch-summary {payload} -->\n")
    report = store("status")
    assert report["changed"] == "first render"
    assert report["summary"] == {
        "unitStates": {"pending": 1}, "ledgerVerdicts": {},
        "frontierGeneration": 0, "openGateIds": ["release"],
    }
    rendered = path.read_text()
    assert rendered.startswith("# Orchestrate status\n")
    assert "| u1 | build | pending |  |  |  |  |" in rendered
    assert rendered.endswith(
        '<!-- orch-summary {"unitStates":{"pending":1},"ledgerVerdicts":{},'
        '"frontierGeneration":0,"openGateIds":["release"]} -->\n'
    )
    assert store("status")["changed"] == "no derived changes"


@pytest.mark.parametrize(("filename", "contents", "method", "message"), [
    ("units.tsv", "wrong\n", "unit_list", "units.tsv has an invalid header"),
    ("units.tsv", UNIT_HEADER + "short\trow\n", "unit_list", "units.tsv has a malformed row"),
    ("ledger.tsv", LEDGER_HEADER + "1\tsha\tinvalid\treport\tme\tnow\n", "ledger_summary", "ledger.tsv has invalid verdict invalid"),
    ("frontier.json", '{"generation":"1"}\n', "frontier_show", "frontier.json has an invalid shape"),
    ("frontier.json", "NaN", "frontier_show", "frontier.json is not valid JSON"),
    ("frontier.json", "[]", "frontier_show", "frontier.json must contain an object"),
    ("frontier.json", '{"generation":1,"prs":[]}', "frontier_show", "frontier.json has an invalid shape"),
    ("frontier.json", '{"generation":true,"prs":[],"lowestUnmerged":null}', "frontier_show", "frontier.json has an invalid shape"),
    ("frontier.json", '{"generation":' + "1" * 5000 + ',"prs":[],"lowestUnmerged":null}',
     "frontier_show", "frontier.json has an invalid shape"),
    ("frontier.json", '{"generation":1,"prs":[{}],"lowestUnmerged":null}', "frontier_show", "frontier.json has an invalid PR row"),
    ("inbox/bad.tsv", "too\tshort\n", "inbox_count", "inbox pointer bad.tsv is malformed"),
    ("inbox/bad.tsv", "a\tb\tc\td\te\n\n", "inbox_count", "inbox pointer bad.tsv is malformed"),
    ("gates.md", "# Wrong\n", "gate_list", "gates.md has an invalid heading"),
    ("gates.md", "# Gates\n\n## id\n\nwrong\n", "gate_list", "gates.md has a malformed gate id"),
    ("gates.md", "# Gates\n\n## id\n\n- Status: resolved\n- Question: Q\n- Options: O\n- Default: D\n", "gate_list", "gates.md has invalid status resolved"),
    ("preferences.md", "2. not first\n", "standing_show", "preferences.md has malformed numbering"),
])
def test_malformed_durable_data(store, filename, contents, method, message):
    (store.path / filename).write_text(contents)
    with pytest.raises(CommandError) as error:
        store(*method.split("_"))
    assert str(error.value) == message


def test_permissive_stored_fields_and_duplicate_gate_fields(store):
    (store.path / "frontier.json").write_text(
        '{"generation":2,"prs":[{"pr":3,"branches":"b","sha":"","state":"CLOSED","extra":5}],'
        '"lowestUnmerged":-7,"extra":null}'
    )
    assert store("frontier", "show") == {
        "generation": 2, "prs": [{"pr": 3, "branches": "b", "sha": "", "state": "CLOSED"}], "lowestUnmerged": -7,
    }
    block = "## id\n\n- Status: open\n- Question: old\n- Question: new\n- Options: \n- Default: d"
    (store.path / "gates.md").write_text("# Gates\n\n" + block + "\n")
    assert store("gate", "list") == [{"kind": "open", "id": "id", "question": "new", "options": "", "defaultAnswer": "d"}]
    (store.path / "gates.md").write_text("# Gates\n\n" + block + "\n\n" + block + "\n")
    with pytest.raises(CommandError, match="gates.md has duplicate gate ids"):
        store("gate", "list")


def test_frontier_distinguishes_escaped_surrogates_from_replacement_characters(store):
    (store.path / "frontier.json").write_text(
        r'{"generation":1,"prs":[{"pr":3,"branches":"\uD800\\ud800\ud83d\ude00",'
        r'"sha":"\uFFFD\uDFFF","state":"OPEN"}],"lowestUnmerged":3}'
    )
    expected = {"branches": "\ud800\\ud800😀", "sha": "\ufffd\udfff", "state": "OPEN", "pr": 3}
    for args in (["frontier", "show"], ["status"]):
        run = run_cli(store.path.parent, ["--store", store.path, "--json", *args])
        assert (run.returncode, run.stderr) == (0, "")
        result = json.loads(run.stdout)
        assert result.get("frontier", result)["prs"] == [expected]
        assert r'\ud800\\ud800😀' in run.stdout
    assert r"| �\\ud800😀 | 3 | �� | OPEN |" in (store.path / "status.md").read_text()


def test_utf16_count_order_and_literal_after_operand(store):
    labels = ["\ue000", "😀", "ä", "z", "A"]
    for i, label in enumerate(labels):
        store("unit", "add", i, "--track", "build")
        store("unit", "set", i, "--state", label)
    assert list(store("unit", "counts")) == ["A", "z", "ä", "😀", "\ue000"]
    assert store("unit", "get", "0", "--")["state"] == labels[0]
    with pytest.raises(CommandError, match="unrecognized arguments: --"):
        store("unit", "set", "0", "--state", "changed", "--")
    assert store("unit", "get", "0")["state"] == labels[0]


def test_undecodable_argument_bytes_round_trip_in_json_but_not_in_tsv(store):
    label = os.fsdecode(b"a\xc3\xff")
    added = store("unit", "add", label, "--track", "test")
    assert added["id"] == "a\udcc3\udcff"
    assert (store.path / "units.tsv").read_text() == UNIT_HEADER + "a��\ttest\tpending\t\t\t\t\n"
    assert store("unit", "list")[0]["id"] == "a��"
    assert store("standing", "add", label)["line"] == added["id"]
    assert store("gate", "park", label, "--question", "q", "--options", "o", "--default", "d")["id"] == added["id"]
    bad = run_cli(store.path.parent, ["frontier", "set", "--forge", label])
    assert bad.returncode == 1
    assert bad.stderr.endswith(r"invalid choice: 'a\udcc3\udcff' (choose from 'gh', 'origin')" + "\n")


def test_help_and_parse_errors_follow_terminal_width(tmp_path):
    help_text = run_cli(tmp_path, ["--help"], {"COLUMNS": "32"})
    assert (help_text.returncode, help_text.stderr) == (0, "")
    assert "\n    status\n          render status.md and\n          print a summary\n" in help_text.stdout
    wide = run_cli(tmp_path, ["gate", "park"], {"COLUMNS": "100"})
    assert (wide.returncode, wide.stdout) == (1, "")
    assert wide.stderr.splitlines() == [
        "usage: orch gate park [-h] --question QUESTION --options OPTIONS --default DEFAULT id",
        "orch gate park: error: the following arguments are required: id, --question, --options, --default",
    ]


def test_failed_operation_releases_lock_without_creating_missing_store(tmp_path):
    for args in (["unit", "list"], ["unit", "add", "u", "--track", "b"], ["inbox", "count"]):
        run = run_cli(tmp_path, ["--store", "missing", *args])
        assert (run.returncode, run.stdout) == (1, "")
        assert "store is not initialized" in run.stderr
        assert not (tmp_path / "missing").exists()
    run_cli(tmp_path, ["--store", "store", "init"]).check_returncode()
    run = run_cli(tmp_path, ["--store", "store", "unit", "add", "u", "--track", ""])
    assert (run.returncode, run.stdout, run.stderr) == (1, "", "error: track must not be empty\n")
    assert not (tmp_path / "store/.orch.lock").exists()

@pytest.mark.parametrize("value", ["0", "01", "+1", "-1", " 1", "1 ", "1.0", "1e2", "0x10", "١", "１", "9007199254740992"])
def test_pr_ascii_safe_decimal_boundary(tmp_path, value):
    for argv in (["ledger", "check", value, "sha"],
                 ["unit", "set", "u", "--state", "done", "--pr", value],
                 ["frontier", "set", "--prs", value]):
        result = run_cli(tmp_path, ["--store", "store", *argv])
        assert result.returncode == 1
        assert result.stdout == ""
        assert "positive integer" in result.stderr
    assert not (tmp_path / "store").exists()


def _git(repo, *args):
    environment = {**os.environ, "GIT_AUTHOR_DATE": "2024-01-02T03:04:05+00:00",
                   "GIT_COMMITTER_DATE": "2024-01-02T03:04:05+00:00",
                   "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
    return subprocess.run(["git", "-C", str(repo), *args], env=environment,
                          capture_output=True, text=True, check=True).stdout.strip()


def make_git_stack(directory):
    repo = directory / "repo"
    repo.mkdir()
    _git(repo, "init", "--initial-branch=main")
    _git(repo, "config", "user.name", "Orch Test")
    _git(repo, "config", "user.email", "orch@example.com")
    _git(repo, "config", "commit.gpgsign", "false")
    (repo / "main.txt").write_text("main\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "main")
    shas = {}
    for index, branch in enumerate(("stack/merged", "stack/closed", "stack/open", "stack/draft")):
        _git(repo, "checkout", "-b", branch)
        (repo / f"stack-{index}.txt").write_text(branch + "\n")
        _git(repo, "add", ".")
        _git(repo, "commit", "-m", branch)
        shas[branch] = _git(repo, "rev-parse", branch)
    _git(repo, "checkout", "stack/open")
    return repo, shas


def forge_rows(forge, records):
    if forge == "gh":
        return [{"number": n, "state": "OPEN" if state == "draft" else state.upper(),
                 "headRefName": head, "baseRefName": base} for n, state, head, base in records]
    return [{"number": n, "status": state, "headRef": head, "baseRef": base}
            for n, state, head, base in records]


def forge_queries(forge):
    fields = "number,state,headRefName,baseRefName" if forge == "gh" else "number,status,headRef,baseRef"
    rows = {
        ("--head", "stack/open"): [(11, "open", "stack/open", "stack/closed")],
        ("--head", "stack/closed"): [(13, "closed", "stack/closed", "stack/merged")],
        ("--head", "stack/merged"): [(10, "merged", "stack/merged", "main")],
        ("--base", "stack/open"): [(14, "draft", "stack/draft", "stack/open"),
                                   (15, "closed", "stack/abandoned", "stack/open")],
        ("--base", "stack/draft"): [],
    }
    return [{"argv": ["pr", "list", filter, branch, "--state", "all", "--json", fields],
             "stdout": json.dumps(forge_rows(forge, records)), "code": 0}
            for (filter, branch), records in rows.items()]


def make_forge(directory, forge, queries):
    bin_path = directory / "bin"
    bin_path.mkdir(exist_ok=True)
    data = directory / f"{forge}-responses.json"
    data.write_text(json.dumps(queries))
    log = directory / "forge-log.jsonl"
    executable = bin_path / forge
    executable.write_text(
        f"#!{sys.executable}\n"
        "import json,os,sys\n"
        f"with open({str(log)!r},'a') as f: f.write(json.dumps({{'argv':sys.argv[1:],'cwd':os.getcwd()}})+'\\n')\n"
        f"rows=json.load(open({str(data)!r}))\n"
        "for row in rows:\n"
        " if row['argv']==sys.argv[1:]:\n"
        "  sys.stdout.write(row['stdout']);sys.stderr.write(row.get('stderr',''));sys.exit(row['code'])\n"
        "sys.stderr.write('unexpected forge argv '+repr(sys.argv[1:]));sys.exit(90)\n"
    )
    executable.chmod(0o755)
    return bin_path, log


@pytest.mark.parametrize("forge", ["gh", "origin"])
def test_frontier_linear_chain_generations_and_pin(store, tmp_path, monkeypatch, forge):
    repo, shas = make_git_stack(tmp_path)
    bin_path, log = make_forge(tmp_path, forge, forge_queries(forge))
    monkeypatch.setenv("PATH", str(bin_path) + os.pathsep + os.environ["PATH"])
    expected = {
        "generation": 1,
        "prs": [{"pr": n, "branches": branch, "sha": shas[branch], "state": state}
                for n, branch, state in ((10, "stack/merged", "MERGED"), (13, "stack/closed", "CLOSED"),
                                          (11, "stack/open", "OPEN"), (14, "stack/draft", "OPEN"))],
        "lowestUnmerged": 11,
    }
    assert store("frontier", "set", "--repo", repo, "--forge", forge) == expected
    assert store("frontier", "set", "--repo", repo, "--forge", forge, "--prs", "10,13,11,14") == {
        **expected, "generation": 2,
    }
    assert store("frontier", "show") == {**expected, "generation": 2}
    for pins, message in (
            ([10, 11, 12], "frontier pin mismatch: missing from resolved chain: 12; extra in resolved chain: 13,14"),
            ([13, 10, 11, 14], "frontier pin mismatch: order differs: expected 13,10,11,14; resolved 10,13,11,14"),
            ([10, 10], "--prs must not contain duplicates")):
        before = (store.path / "frontier.json").read_bytes()
        with pytest.raises(CommandError) as error:
            store("frontier", "set", "--repo", repo, "--forge", forge, "--prs", ",".join(map(str, pins)))
        assert str(error.value) == message
        assert (store.path / "frontier.json").read_bytes() == before
    rows = [json.loads(line) for line in log.read_text().splitlines()]
    assert rows == [{"argv": query["argv"], "cwd": str(repo)} for _ in range(4) for query in forge_queries(forge)]
    _git(repo, "checkout", "main")
    assert store("frontier", "set", "--repo", repo, "--forge", forge) == {"generation": 3, "prs": [], "lowestUnmerged": None}


@pytest.mark.parametrize("forge", ["gh", "origin"])
@pytest.mark.parametrize(("output", "message"), [
    ("this line is not forge output", "output is not valid JSON"),
    ("NaN", "output is not valid JSON"),
    ("{}", "output is not a JSON array"),
    ("[{}]", "output has an invalid PR row"),
    ('[{"number":true}]', "output has an invalid PR row"),
    ("[]", "has no pull request"),
])
def test_frontier_bad_forge_output(store, tmp_path, monkeypatch, forge, output, message):
    repo, _ = make_git_stack(tmp_path)
    queries = forge_queries(forge)
    queries[0]["stdout"] = output
    bin_path, _ = make_forge(tmp_path, forge, queries)
    monkeypatch.setenv("PATH", str(bin_path) + os.pathsep + os.environ["PATH"])
    with pytest.raises(CommandError, match=message):
        store("frontier", "set", "--repo", repo, "--forge", forge)
    assert store("frontier", "show") == {"generation": 0, "prs": [], "lowestUnmerged": None}


@pytest.mark.parametrize(("change", "message"), [
    ("ambiguous", "branch stack/open has multiple pull requests (#11, #12); close the stale ones first"),
    ("downloop", "pull request base chain loops at branch stack/open"),
    ("uploop", "pull request base chain loops at branch stack/open"),
    ("fork", "stack is not linear: branches stack/draft, other all target stack/open"),
    ("duplicate", "pull request base chain contains duplicate pull requests"),
])
def test_frontier_rejects_non_linear_chains(store, tmp_path, monkeypatch, change, message):
    repo, _ = make_git_stack(tmp_path)
    queries = forge_queries("gh")
    if change == "ambiguous":
        rows = [(11, "open", "stack/open", "stack/closed"), (12, "open", "stack/open", "main")]
        queries[0]["stdout"] = json.dumps(forge_rows("gh", rows))
    elif change == "downloop":
        queries[0]["stdout"] = json.dumps(forge_rows("gh", [(11, "open", "stack/open", "stack/open")]))
    elif change == "uploop":
        queries[3]["stdout"] = json.dumps(forge_rows("gh", [(14, "open", "stack/open", "stack/open")]))
    elif change == "fork":
        queries[3]["stdout"] = json.dumps(forge_rows("gh", [(14, "draft", "stack/draft", "stack/open"),
                                                          (16, "open", "other", "stack/open")]))
    else:
        queries[3]["stdout"] = json.dumps(forge_rows("gh", [(11, "draft", "stack/draft", "stack/open")]))
    bin_path, _ = make_forge(tmp_path, "gh", queries)
    monkeypatch.setenv("PATH", str(bin_path) + os.pathsep + os.environ["PATH"])
    with pytest.raises(CommandError) as error:
        store("frontier", "set", "--repo", repo)
    assert str(error.value) == message
    assert store("frontier", "show")["generation"] == 0


def test_frontier_missing_executable_not_nonzero_fallback(store, tmp_path, monkeypatch):
    bin_path = tmp_path / "only"
    bin_path.mkdir()
    log = tmp_path / "git-log"
    git = bin_path / "git"
    git.write_text(f"#!{sys.executable}\nimport sys\n"
                   f"with open({str(log)!r},'a') as f: f.write(repr(sys.argv[1:])+'\\n')\n"
                   "sys.exit(1)\n")
    git.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_path))
    with pytest.raises(CommandError, match="git symbolic-ref --short HEAD failed"):
        store("frontier", "set", "--repo", tmp_path)
    assert log.read_text().splitlines() == [
        "['symbolic-ref', '--short', 'refs/remotes/origin/HEAD']",
        "['symbolic-ref', '--short', 'HEAD']",
    ]
    git.unlink()
    with pytest.raises(CommandError, match="git"):
        store("frontier", "set", "--repo", tmp_path)
    assert store("frontier", "show")["generation"] == 0


def test_frontier_forge_nonzero_and_missing_binary_are_failures(store, tmp_path, monkeypatch):
    repo, _ = make_git_stack(tmp_path)
    queries = forge_queries("gh")
    queries[0].update(code=7, stdout="[]", stderr="fixture forge failure")
    bin_path, _ = make_forge(tmp_path, "gh", queries)
    monkeypatch.setenv("PATH", str(bin_path) + os.pathsep + os.environ["PATH"])
    with pytest.raises(CommandError) as error:
        store("frontier", "set", "--repo", repo)
    assert str(error.value) == "gh pr list --head stack/open --state all --json number,state,headRefName,baseRefName failed: fixture forge failure"
    assert store("frontier", "show") == {"generation": 0, "prs": [], "lowestUnmerged": None}
    (bin_path / "gh").unlink()
    (bin_path / "git").symlink_to(shutil.which("git"))
    monkeypatch.setenv("PATH", str(bin_path))
    with pytest.raises(CommandError, match="gh"):
        store("frontier", "set", "--repo", repo)
    assert store("frontier", "show") == {"generation": 0, "prs": [], "lowestUnmerged": None}


def test_frontier_trunk_origin_default_and_invalid_sha(store, tmp_path, monkeypatch):
    repo, _ = make_git_stack(tmp_path)
    bin_path, _ = make_forge(tmp_path, "gh", forge_queries("gh"))
    monkeypatch.setenv("PATH", str(bin_path) + os.pathsep + os.environ["PATH"])
    _git(repo, "update-ref", "refs/remotes/origin/custom", "main")
    _git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/custom")
    _git(repo, "checkout", "-b", "custom", "main")
    assert store("frontier", "set", "--repo", repo) == {"generation": 1, "prs": [], "lowestUnmerged": None}
    fake_git = bin_path / "git"
    fake_git.write_text(f"#!{sys.executable}\nimport sys\n"
                        "print('main' if sys.argv[-1]=='refs/remotes/origin/HEAD' else "
                        "'stack/open' if sys.argv[-1]=='HEAD' else 'not-a-sha')\n")
    fake_git.chmod(0o755)
    with pytest.raises(CommandError, match="git rev-parse stack/merged returned an invalid SHA"):
        store("frontier", "set", "--repo", repo)
    assert store("frontier", "show")["generation"] == 1


def normalize_observation(value):
    if isinstance(value, dict):
        return {key: normalize_observation(item) for key, item in value.items()}
    if isinstance(value, list):
        return [normalize_observation(item) for item in value]
    if not isinstance(value, str):
        return value
    for timestamp in re.findall(TIMESTAMP, value):
        datetime.strptime(timestamp, "%Y-%m-%dT%H:%M:%S.%fZ")
    for filename in re.findall(FILENAME, value):
        datetime.strptime(filename[:24], "%Y-%m-%dT%H-%M-%S-%fZ")
        assert int(filename[25:].partition("-")[0]) > 0
    value = re.sub(FILENAME, "<INBOX-TS>-<PID>-<UUID>.tsv", value)
    return re.sub(TIMESTAMP, "<TS>", value)


def snapshot_store(path):
    if not path.exists():
        return []
    return [{"path": item.relative_to(path).as_posix(), "contents": item.read_bytes().decode("utf-8")}
            for item in sorted(path.rglob("*")) if item.is_file()]


def expand_paths(value, directory):
    if isinstance(value, str):
        return (value.replace("{STORE}", str(directory / "store"))
                .replace("{REPO}", str(directory / "repo")).replace("{WORKSPACE}", str(directory)))
    if isinstance(value, dict):
        return {key: expand_paths(item, directory) for key, item in value.items()}
    if isinstance(value, list):
        return [expand_paths(item, directory) for item in value]
    return value


ORACLE = json.loads((FIXTURES / "cli.json").read_text())
PYTHON_STREAMS = json.loads((FIXTURES / "python-streams.json").read_text())


@pytest.mark.parametrize("scenario", ORACLE["scenarios"], ids=lambda item: item["name"])
def test_pinned_cli_oracle(tmp_path, scenario):
    scenario = expand_paths(scenario, tmp_path)
    env = {}
    if "forge" in scenario:
        make_git_stack(tmp_path)
        bin_path, log = make_forge(tmp_path, scenario["forge"], scenario["queries"])
        env["PATH"] = str(bin_path) + os.pathsep + os.environ["PATH"]
    for index, step in enumerate(scenario["steps"]):
        for name, contents in step.get("write", {}).items():
            path = tmp_path / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(contents)
        result = run_cli(tmp_path, step["argv"], {**env, **step.get("env", {})})
        actual = normalize_observation({
            "code": result.returncode, "stdout": result.stdout, "stderr": result.stderr,
            "files": snapshot_store(tmp_path / "store"),
        })
        expected = {
            **step["expected"],
            **expand_paths(PYTHON_STREAMS.get(scenario["name"], {}).get(str(index), {}), tmp_path),
            "files": expand_paths(
                [ORACLE["file_snapshots"][name] for name in step["expected"]["files"]], tmp_path,
            ),
        }
        assert actual == expected, step["argv"]
        if "forge_calls" in step:
            calls = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
            assert calls == [
                {"argv": scenario["queries"][index]["argv"], "cwd": str(tmp_path / "repo")}
                for index in step["forge_calls"]
            ]
