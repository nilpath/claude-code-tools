"""Behavior of nstack's model management helper and spawn hook.

Each test runs the freshly rendered launcher as a subprocess with HOME
redirected to a temp dir, so no real user
configuration is read or written.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from paths import ROOT

from .native_preview import native_plugin_dir, seed_runtime

pytestmark = pytest.mark.native_compiler

ROLES = [
    "how-explorer",
    "how-explainer",
    "why-investigator",
    "why-synthesizer",
    "swarm-worker",
    "candidate-graft-runner",
    "candidate-graft-judge",
    "architect-runner",
    "review-panel-reviewer",
    "implementer",
    "implementer-hard",
    "judgment",
]
READ_ONLY = {"how-explorer", "how-explainer", "candidate-graft-judge", "review-panel-reviewer"}
AGENT_NAME = {
    "claude": "nstack:implementation:nstack-agent",
    "copilot": "nstack:nstack-agent",
    "codex": "nstack-agent",
}


def test_native_config_units(tmp_path):
    subprocess.run(
        ["go", "test", "-mod=readonly", "-buildvcs=false", "./..."],
        cwd=ROOT / "src/plugins/nstack/runtime",
        env={"PATH": os.environ["PATH"], "HOME": str(tmp_path), "GOENV": "off",
             "GOWORK": "off", "GOTOOLCHAIN": "local", "GOPROXY": "off"},
        check=True,
    )


def installed(client: str) -> Path:
    return (native_plugin_dir(client) / "bin/nstack").resolve()


@pytest.mark.parametrize("client", AGENT_NAME)
def test_nested_install_overrides_inherited_root(env, client):
    from .test_nstack_check_plan import valid_plan

    root = installed(client).parents[1]
    alias = env["tmp"] / "linked installation"
    alias.symlink_to(root, target_is_directory=True)
    helper = alias / "bin/nstack"
    env["tmp"] = env["tmp"] / "unrelated/nested"
    env["tmp"].mkdir(parents=True)
    parent = "copilot" if client == "claude" else "claude"
    env["vars"]["NSTACK_PLUGIN_ROOT"] = str(installed(parent).parents[1])
    _, status = run(helper, env, "status")
    assert status["client"] == client
    manifest = next(root.glob(".*plugin/plugin.json"), root / "plugin.json")
    assert status["nstack_version"] == json.loads(manifest.read_text())["version"]
    args = allowed_args(client, hook(helper, env, client, launch(client, "[nstack role=implementer]")))
    brief = args["message"] if client == "codex" else args["prompt"]
    assert f"Read first: {root / 'skills/nstack-flow/SKILL.md'}" in brief
    plan = env["tmp"] / "plan.md"
    cadence = "/loop 1h" if client == "claude" else "native recurring automation every 1h"
    plan.write_text(valid_plan(cadence))
    subprocess.run([helper, "check-plan", plan], cwd=env["tmp"], env=env["vars"], check=True)


def plugin_root(helper: Path) -> Path:
    return next(parent for parent in helper.parents if parent.name == "nstack")


@pytest.fixture
def env(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    tools = tmp_path / "os tools"
    tools.mkdir()
    (tools / "uname").symlink_to(shutil.which("uname"))
    seed_runtime(tmp_path, tools)
    values = {"HOME": str(home), "PATH": str(tools), "XDG_CACHE_HOME": str(tmp_path / ".cache")}
    return {"home": home, "vars": values, "tmp": tmp_path}


def invoke(helper: Path, env, *args, stdin: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        [str(helper), "config", *args],
        capture_output=True,
        text=True,
        env=env["vars"],
        cwd=env["tmp"],
        input=stdin,
        timeout=5,
    )


def run(helper: Path, env, *args, expect: int | None = 0, stdin: str | None = None) -> tuple[int, dict | None]:
    proc = invoke(helper, env, *args, stdin=stdin)
    if expect is not None:
        assert proc.returncode == expect, proc.stdout + proc.stderr
    return proc.returncode, (json.loads(proc.stdout) if proc.stdout.strip() else None)


def overrides(client: str, roles: dict) -> dict:
    return {"schema_version": 1, "clients": {client: {"roles": roles}}}


def write_input(env, data: dict) -> Path:
    path = env["tmp"] / "overrides.json"
    path.write_text(json.dumps(data))
    return path


def configure(helper, env, data) -> tuple[dict, dict]:
    path = write_input(env, data)
    _, preview = run(helper, env, "configure", "--input", str(path), "--dry-run")
    _, applied = run(helper, env, "configure", "--input", str(path), "--apply", "--plan-id", preview["plan_id"])
    return preview, applied


def snapshot(home: Path) -> dict[str, bytes]:
    return {str(p.relative_to(home)): p.read_bytes() for p in sorted(home.rglob("*")) if p.is_file()}


def payload(client: str, args: dict) -> str:
    if client == "copilot":
        return json.dumps({"sessionId": "s", "timestamp": 1, "cwd": "/w", "toolName": "task", "toolArgs": args})
    tool = "Agent" if client == "claude" else "spawn_agent"
    return json.dumps({"session_id": "s", "hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": args})


def launch(client: str, marker: str, agent: str | None = None, brief: str = "Do the task.") -> dict:
    if client == "codex":
        args = {"message": f"{marker} {brief}"}
        if agent is not False:
            args["agent_type"] = agent or AGENT_NAME["codex"]
        return args
    key = "subagent_type" if client == "claude" else "agent_type"
    return {key: agent or AGENT_NAME[client], "description": f"{marker} probe", "prompt": brief}


def hook(helper, env, client, args) -> dict | None:
    _, out = run(helper, env, "hook", stdin=payload(client, args))
    return out


def allowed_args(client: str, out: dict) -> dict:
    if client == "copilot":
        assert out["permissionDecision"] == "allow"
        return out["modifiedArgs"]
    inner = out["hookSpecificOutput"]
    assert inner["hookEventName"] == "PreToolUse"
    assert inner["permissionDecision"] == "allow"
    return inner["updatedInput"]


def denial(client: str, out: dict) -> str:
    if client == "copilot":
        assert out["permissionDecision"] == "deny"
        return out["permissionDecisionReason"]
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    return out["hookSpecificOutput"]["permissionDecisionReason"]


# --- catalog, defaults, status ---------------------------------------------------


@pytest.mark.parametrize("client", ["claude", "copilot", "codex"])
def test_roles_lists_catalog_and_defaults(env, client):
    helper = installed(client)
    _, data = run(helper, env, "roles")
    assert data["client"] == client
    assert [r["id"] for r in data["roles"]] == ROLES
    for role in data["roles"]:
        assert role["agent"] == ("nstack-reader" if role["id"] in READ_ONLY else "nstack-agent")
        assert role["min_seats"] <= len(role["default"]) <= role["max_seats"]
    assert (data["efforts"] == []) is (client == "claude")


def test_status_without_config_shows_defaults_and_writes_nothing(env):
    helper = installed("copilot")
    before = snapshot(env["home"])
    _, data = run(helper, env, "status")
    assert snapshot(env["home"]) == before
    reviewer = data["roles"]["review-panel-reviewer"]
    assert reviewer["source"] == "default"
    assert reviewer["agent"] == "nstack-reader"
    assert [(s["model"], s["effort"]) for s in reviewer["seats"]] == [
        ("claude-opus-5.5", "high"),
        ("gpt-6.1-sol", "high"),
    ]
    assert all(s["runtime_verification"] == "unverified" for s in reviewer["seats"])


# --- configure ------------------------------------------------------------------


def test_dry_run_previews_without_writing(env):
    helper = installed("codex")
    before = snapshot(env["home"])
    path = write_input(env, overrides("codex", {"implementer": {"model": "gpt-5.6-sol", "effort": "low"}}))
    _, data = run(helper, env, "configure", "--input", str(path), "--dry-run")
    assert data["applied"] is False
    assert [c["role"] for c in data["changes"]] == ["implementer"]
    assert data["changes"][0]["after"] == [{"model": "gpt-5.6-sol", "effort": "low"}]
    assert data["changes"][0]["before_source"] == "default"
    assert snapshot(env["home"]) == before


def test_apply_writes_only_overrides_and_status_reflects_them(env):
    helper = installed("copilot")
    preview, _ = configure(helper, env, overrides("copilot", {"implementer": {"model": "gpt-5.4", "effort": "xhigh"}}))
    assert preview["plan_id"] == "85b1b6ae9cdbda8b"
    saved_text = (env["home"] / ".nstack" / "models.json").read_bytes()
    assert saved_text == (
        b'{\n  "clients": {\n    "copilot": {\n      "roles": {\n        "implementer": [\n'
        b'          {\n            "effort": "xhigh",\n            "model": "gpt-5.4"\n'
        b'          }\n        ]\n      }\n    }\n  },\n  "schema_version": 1,\n  "verification": {}\n}\n'
    )
    saved = json.loads(saved_text)
    assert saved["clients"] == {"copilot": {"roles": {"implementer": [{"model": "gpt-5.4", "effort": "xhigh"}]}}}
    _, status = run(helper, env, "status")
    assert status["roles"]["implementer"]["source"] == "override"
    assert status["roles"]["judgment"]["source"] == "default"
    assert not (env["home"] / ".copilot").exists()


def test_apply_requires_matching_plan_id(env):
    helper = installed("claude")
    path = write_input(env, overrides("claude", {"implementer": {"model": "haiku"}}))
    _, data = run(helper, env, "configure", "--input", str(path), "--apply", "--plan-id", "0000", expect=5)
    assert data["errors"][0]["code"] == "stale_plan"
    assert not (env["home"] / ".nstack").exists()


def test_apply_rejects_approval_when_choices_change_after_preview(env):
    helper = installed("claude")
    path = write_input(env, overrides("claude", {"implementer": {"model": "haiku"}}))
    _, preview = run(helper, env, "configure", "--input", str(path), "--dry-run")
    write_input(env, overrides("claude", {"implementer": {"model": "opus"}}))
    _, data = run(helper, env, "configure", "--input", str(path), "--apply", "--plan-id", preview["plan_id"], expect=5)
    assert data["errors"][0]["code"] == "stale_plan"


def test_reapplying_same_choices_is_idempotent(env):
    helper = installed("claude")
    configure(helper, env, overrides("claude", {"implementer": {"model": "haiku"}}))
    before = snapshot(env["home"])
    preview, _ = configure(helper, env, overrides("claude", {"implementer": {"model": "haiku"}}))
    assert preview["changes"] == [] and preview["config_changes"] is False
    assert snapshot(env["home"]) == before


def test_empty_roles_return_to_defaults(env):
    helper = installed("claude")
    configure(helper, env, overrides("claude", {"implementer": {"model": "haiku"}}))
    preview, _ = configure(helper, env, overrides("claude", {}))
    assert preview["changes"][0]["after_source"] == "default"
    saved = json.loads((env["home"] / ".nstack" / "models.json").read_text())
    assert "claude" not in saved["clients"]


def test_configure_rejects_other_clients(env):
    helper = installed("claude")
    path = write_input(env, overrides("codex", {"implementer": {"model": "gpt-5.6-sol"}}))
    _, data = run(helper, env, "configure", "--input", str(path), "--dry-run", expect=1)
    assert data["errors"][0]["code"] == "invalid_input"


@pytest.mark.parametrize("variable", ["NSTACK_HOME", "HOME"])
def test_settings_follow_symlink_before_parent_on_read_and_replace(env, variable):
    helper = installed("copilot")
    root = env["tmp"]
    (root / "actual/sub").mkdir(parents=True)
    (root / "linked").symlink_to(root / "actual/sub", target_is_directory=True)
    env["vars"][variable] = str(root) + "/./linked/..//config/"
    suffix = "models.json" if variable == "NSTACK_HOME" else ".nstack/models.json"
    saved = root / "actual/config" / suffix
    saved.parent.mkdir(parents=True)
    saved.write_text(json.dumps(overrides("copilot", {"judgment": "initial-model"})))

    _, status = run(helper, env, "status")
    assert status["config_path"] == str(root / "linked/../config" / suffix)
    assert status["roles"]["judgment"]["seats"][0]["model"] == "initial-model"
    configure(helper, env, overrides("copilot", {"judgment": "changed-model"}))
    assert json.loads(saved.read_bytes())["clients"]["copilot"]["roles"]["judgment"] == [{"model": "changed-model"}]
    assert not (root / "config").exists()


def test_other_clients_entries_are_preserved(env):
    helper = installed("copilot")
    nstack = env["home"] / ".nstack"
    nstack.mkdir()
    foreign = {"roles": {"implementer": [{"model": "x"}], "future-role": [{"model": "y"}]}}
    (nstack / "models.json").write_text(json.dumps({"schema_version": 1, "clients": {"codex": foreign}, "verification": {}}))
    configure(helper, env, overrides("copilot", {"implementer": {"model": "gpt-5.4"}}))
    saved = json.loads((nstack / "models.json").read_text())
    assert saved["clients"]["codex"] == foreign


def test_previous_release_hook_and_unicode_settings_receipts(env):
    helper = installed("copilot")
    fixtures = Path(__file__).parent / "fixtures/python/config"
    receipt = json.loads((fixtures / "receipt.json").read_bytes())
    args = launch("copilot", "[nstack role=review-panel-reviewer seat=2]", brief="Synthetic probe.")
    assert hook(helper, env, "copilot", args) == receipt["default_hook"]
    path = env["home"] / ".nstack/models.json"
    path.parent.mkdir()
    before = (fixtures / "before.json").read_bytes().replace(b"\n", b"\r\n")
    path.write_bytes(before)
    command = ["configure", "--input", str(fixtures / "choices.json")]
    _, preview = run(helper, env, *command, "--dry-run")
    assert path.read_bytes() == before and preview["plan_id"] == receipt["plan_id"]
    apply = [*command, "--apply", "--plan-id", receipt["plan_id"]]
    run(helper, env, *apply)
    saved = path.read_bytes()
    assert hashlib.sha256(saved).hexdigest() == receipt["saved_sha256"]
    _, stale = run(helper, env, *apply, expect=5)
    assert stale["errors"][0]["plan_id"] == receipt["stale_plan_id"] and path.read_bytes() == saved
    run(helper, env, "record-verification", "--role", "review-panel-reviewer", "--seat", "2",
        "--status", "verified", "--evidence", "  synthetic 雪 <&> \u2028 🚦  ")
    record = json.loads(path.read_bytes())["verification"]["copilot/review-panel-reviewer/2"]
    assert record["fingerprint"] == receipt["fingerprint"]
    assert record["evidence"] == "synthetic 雪 <&> \u2028 🚦"


@pytest.mark.parametrize(
    ("client", "roles", "fragment"),
    [
        ("claude", {"implementer": {"model": "claude-opus-5-5"}}, "only accepts sonnet, opus, haiku, fable"),
        ("claude", {"implementer": {"model": "opus", "effort": "high"}}, "no per-launch reasoning effort"),
        ("copilot", {"implementer": {"model": "<user-selected-model>"}}, "not a valid model id"),
        ("copilot", {"implementer": {"model": "gpt-5.4\n"}}, "not a valid model id"),
        ("copilot", {"implementer": {"model": "gpt-5.4", "effort": "ultra"}}, "effort 'ultra'"),
        ("copilot", {"implementer": {"model": ""}}, "'model' is required"),
        ("copilot", {"implementer": [{"model": "a"}, {"model": "b"}]}, "single seat"),
        ("copilot", {"review-panel-reviewer": [{"model": "a"}]}, "needs 2 to 6 seats"),
        ("copilot", {"candidate-graft-judge": [{"model": "a"}] * 7}, "needs 1 to 6 seats"),
        ("copilot", {"implementer": {"model": "a", "temperature": 1}}, "unknown keys"),
        ("copilot", {"review-panel-lead": {"model": "a"}}, "unknown roles"),
        ("codex", {"implementer": {"model": "gpt-5.6-sol", "effort": "extreme"}}, "effort 'extreme'"),
    ],
)
def test_invalid_overrides_are_rejected(env, client, roles, fragment):
    helper = installed(client)
    path = write_input(env, overrides(client, roles))
    _, data = run(helper, env, "configure", "--input", str(path), "--dry-run", expect=1)
    assert data["errors"][0]["code"] == "invalid_config"
    assert fragment in data["errors"][0]["message"]


def test_malformed_input_json_is_reported(env):
    helper = installed("claude")
    path = env["tmp"] / "bad.json"
    path.write_text("{not json")
    _, data = run(helper, env, "configure", "--input", str(path), "--dry-run", expect=1)
    assert data["errors"][0]["code"] == "invalid_input"
    assert data["errors"][0]["message"] == (
        f"{path} is not valid JSON: Expecting property name enclosed in double quotes: line 1 column 2 (char 1)."
    )


def test_first_invalid_choice_is_reported_in_input_order(env):
    helper = installed("copilot")
    path = write_input(env, overrides("copilot", {
        "judgment": {"model": "valid", "effort": [False, None]}, "how-explorer": {"model": ""},
    }))
    _, data = run(helper, env, "configure", "--input", str(path), "--dry-run", expect=1)
    assert data["errors"][0]["message"].startswith("copilot.judgment: effort '[False, None]'")


def test_invalid_saved_entry_is_reported_and_replaceable(env):
    helper = installed("copilot")
    nstack = env["home"] / ".nstack"
    nstack.mkdir()
    bad = {"schema_version": 1, "clients": {"copilot": {"roles": {"implementer": {"model": 42}}}}, "verification": {}}
    (nstack / "models.json").write_text(json.dumps(bad))
    _, status = run(helper, env, "status", expect=1)
    assert status["errors"][0]["code"] == "invalid_config"
    configure(helper, env, overrides("copilot", {"implementer": {"model": "gpt-5.4"}}))
    _, status = run(helper, env, "status")
    assert status["roles"]["implementer"]["seats"][0]["model"] == "gpt-5.4"


# --- verification -------------------------------------------------------------


def test_verification_is_recorded_and_invalidated_by_a_model_change(env):
    helper = installed("copilot")
    run(
        helper, env, "record-verification", "--role", "implementer", "--status", "verified",
        "--evidence", "subagent.configured showed claude-sonnet-5 medium",
    )
    _, status = run(helper, env, "status")
    assert status["roles"]["implementer"]["seats"][0]["runtime_verification"] == "verified"
    configure(helper, env, overrides("copilot", {"implementer": {"model": "gpt-5.4"}}))
    _, status = run(helper, env, "status")
    assert status["roles"]["implementer"]["seats"][0]["runtime_verification"] == "unverified"


@pytest.mark.parametrize("seat", [" 1", "0_1", "１", "\u2003+٠_𝟙\u00a0"])
def test_verification_accepts_decimal_seat_spellings(env, seat):
    helper = installed("copilot")
    _, result = run(helper, env, "record-verification", "--role", "implementer", "--seat", seat,
                    "--status", "verified", "--evidence", "synthetic observation")
    assert result["seat"] == 1
    _, status = run(helper, env, "status")
    assert status["roles"]["implementer"]["seats"][0]["runtime_verification"] == "verified"


@pytest.mark.parametrize("seat", ["_1", "1_", "0__1", "²", "0x1", "１" * 4301],
                         ids=["leading-separator", "trailing-separator", "double-separator",
                              "nondecimal-digit", "hex", "too-many-digits"])
def test_verification_rejects_invalid_decimal_seat(env, seat):
    p = invoke(installed("copilot"), env, "record-verification", "--role", "implementer", "--seat", seat,
               "--status", "verified", "--evidence", "synthetic observation")
    assert p.returncode == 2 and not p.stdout
    assert f"argument --seat: invalid int value: {seat!r}" in p.stderr
    assert snapshot(env["home"]) == {}


@pytest.mark.parametrize("seat,expected", [("-١", "-1"), ("０_３", "3"), ("9" * 30, "9" * 30)])
def test_verification_reports_out_of_range_decimal_seat(env, seat, expected):
    _, result = run(installed("copilot"), env, "record-verification", "--role", "implementer", "--seat", seat,
                    "--status", "verified", "--evidence", "synthetic observation", expect=1)
    issue = result["errors"][0]
    assert issue["code"] == "unknown_seat"
    assert issue["message"] == f"implementer has 1 seat(s); seat {expected} does not exist."
    assert snapshot(env["home"]) == {}


@pytest.mark.parametrize("args,code,stream,fragment", [
    (["--he"], 0, "stdout", "nstack model management"),
    (["roles", "--bad", "--help"], 0, "stdout", "roles [-h]"),
    (["roles", "--bad"], 2, "stderr", "unrecognized arguments: --bad"),
    (["--", "--help"], 2, "stderr", "invalid choice: '--'"),
    (["roles", "--", "--help"], 2, "stderr", "unrecognized arguments: -- --help"),
    (["record-verification", "--seat", "1x", "--help"], 2, "stderr", "invalid int value: '1x'"),
    (["configure", "--input", "--help"], 2, "stderr", "expected one argument"),
])
def test_argparse_help_and_error_precedence(env, args, code, stream, fragment):
    p = invoke(installed("copilot"), env, *args)
    assert p.returncode == code and fragment in getattr(p, stream)
    assert not (p.stderr if stream == "stdout" else p.stdout)
    assert snapshot(env["home"]) == {}


def test_verification_requires_evidence_and_an_existing_seat(env):
    helper = installed("claude")
    _, data = run(
        helper, env, "record-verification", "--role", "implementer", "--status", "verified", "--evidence", " ", expect=1
    )
    assert data["errors"][0]["code"] == "invalid_input"
    _, data = run(
        helper, env, "record-verification", "--role", "review-panel-reviewer", "--seat", "3",
        "--status", "verified", "--evidence", "x", expect=1,
    )
    assert data["errors"][0]["code"] == "unknown_seat"


# --- hook -----------------------------------------------------------------------


@pytest.mark.parametrize("client", ["claude", "copilot", "codex"])
def test_hook_ignores_launches_without_a_marker(env, client):
    helper = installed(client)
    if client == "codex":
        args = {"agent_type": "worker", "message": "unrelated"}
    else:
        key = "subagent_type" if client == "claude" else "agent_type"
        args = {key: "explore", "description": "unrelated", "prompt": "unrelated"}
    assert hook(helper, env, client, args) is None


@pytest.mark.parametrize(
    "stdin",
    [
        "",
        "garbage",
        "[]",
        json.dumps({"tool_name": "Bash", "tool_input": {"command": "ls"}}),
        json.dumps({"toolName": "bash", "toolArgs": {"command": "grep -r '[nstack role=implementer]' ."}}),
        json.dumps({"toolName": "task", "toolArgs": None}),
    ],
)
def test_hook_passes_through_unparseable_or_unrelated_input(env, stdin):
    helper = installed("copilot")
    code, out = run(helper, env, "hook", stdin=stdin)
    assert code == 0 and out is None


@pytest.mark.parametrize("client", ["claude", "copilot", "codex"])
def test_hook_blocks_nstack_agents_launched_without_a_marker(env, client):
    helper = installed(client)
    args = launch(client, "")
    reason = denial(client, hook(helper, env, client, args))
    assert "nstack marker" in reason


def test_hook_applies_claude_defaults_without_effort(env):
    helper = installed("claude")
    args = allowed_args("claude", hook(helper, env, "claude", launch("claude", "[nstack role=review-panel-reviewer seat=2]")))
    assert args["model"] == "sonnet"
    assert args["subagent_type"] == "nstack:implementation:nstack-reader"
    assert "reasoning_effort" not in args
    assert "[nstack-hook] role=review-panel-reviewer seat=2 agent=nstack-reader model=sonnet effort=default source=default" in args["prompt"]
    assert args["description"].startswith("[nstack role=review-panel-reviewer seat=2]")


def test_hook_applies_copilot_model_and_effort_per_seat(env):
    helper = installed("copilot")
    seats = {}
    for seat in (1, 2):
        out = hook(helper, env, "copilot", launch("copilot", f"[nstack role=review-panel-reviewer seat={seat}]"))
        args = allowed_args("copilot", out)
        seats[seat] = (args["model"], args["reasoning_effort"], args["agent_type"])
    assert seats == {
        1: ("claude-opus-5.5", "high", "nstack:nstack-reader"),
        2: ("gpt-6.1-sol", "high", "nstack:nstack-reader"),
    }


def test_hook_applies_codex_overrides_and_sets_a_missing_agent_type(env):
    helper = installed("codex")
    configure(helper, env, overrides("codex", {"implementer-hard": {"model": "gpt-5.6-terra", "effort": "xhigh"}}))
    args = allowed_args("codex", hook(helper, env, "codex", launch("codex", "[nstack role=implementer-hard]", agent=False)))
    assert args["agent_type"] == "nstack-agent"
    assert args["model"] == "gpt-5.6-terra"
    assert args["reasoning_effort"] == "xhigh"
    assert "source=override" in args["message"]


def test_hook_replaces_models_the_parent_chose(env):
    helper = installed("copilot")
    args = launch("copilot", "[nstack role=implementer]")
    args.update({"model": "gpt-5-mini", "reasoning_effort": "low"})
    new = allowed_args("copilot", hook(helper, env, "copilot", args))
    assert (new["model"], new["reasoning_effort"]) == ("claude-sonnet-5", "medium")


def test_hook_inherit_removes_the_model(env):
    helper = installed("copilot")
    configure(helper, env, overrides("copilot", {"implementer": {"model": "inherit"}}))
    args = launch("copilot", "[nstack role=implementer]")
    args["model"] = "gpt-5-mini"
    new = allowed_args("copilot", hook(helper, env, "copilot", args))
    assert "model" not in new and "reasoning_effort" not in new


def test_hook_routes_writer_roles_to_nstack_agent(env):
    helper = installed("claude")
    args = launch("claude", "[nstack role=why-investigator]", agent="nstack:implementation:nstack-reader")
    new = allowed_args("claude", hook(helper, env, "claude", args))
    assert new["subagent_type"] == "nstack:implementation:nstack-agent"


def test_hook_footer_names_files_to_read_first(env):
    helper = installed("copilot")
    root = plugin_root(helper)
    tier = allowed_args("copilot", hook(helper, env, "copilot", launch("copilot", "[nstack role=judgment]")))
    assert f"Read first: {root / 'skills' / 'nstack-flow' / 'SKILL.md'}" in tier["prompt"]
    assert tier["prompt"].count("Read first:") == 1
    specialist = allowed_args("copilot", hook(helper, env, "copilot", launch("copilot", "[nstack role=how-explorer]")))
    assert "[nstack-hook] role=how-explorer" in specialist["prompt"]
    assert "Read first" not in specialist["prompt"]


@pytest.mark.parametrize("client", ("claude", "copilot", "codex"))
@pytest.mark.parametrize("role", sorted(set(ROLES) - READ_ONLY))
def test_every_writer_role_receives_the_active_full_flow_path(env, client, role):
    helper = installed(client)
    root = plugin_root(helper)
    args = allowed_args(client, hook(helper, env, client, launch(client, f"[nstack role={role} seat=1]")))
    brief = args["message"] if client == "codex" else args["prompt"]
    expected = f"[nstack-hook] Read first: {root / 'skills/nstack-flow/SKILL.md'}"
    assert expected in brief
    assert brief.count("Read first:") == 1
    assert f"agent=nstack-agent" in brief


@pytest.mark.parametrize("client", ("claude", "copilot", "codex"))
@pytest.mark.parametrize("role", sorted(READ_ONLY))
def test_reader_roles_keep_their_existing_required_read_contract(env, client, role):
    helper = installed(client)
    args = allowed_args(client, hook(helper, env, client, launch(client, f"[nstack role={role} seat=1]")))
    brief = args["message"] if client == "codex" else args["prompt"]
    assert "agent=nstack-reader" in brief
    assert "Read first:" not in brief


def test_hook_replaces_an_existing_footer_instead_of_stacking(env):
    helper = installed("copilot")
    first = allowed_args("copilot", hook(helper, env, "copilot", launch("copilot", "[nstack role=implementer]")))
    again = allowed_args("copilot", hook(helper, env, "copilot", first))
    assert again["prompt"].count("[nstack-hook] role=") == 1


@pytest.mark.parametrize(
    ("marker", "agent", "fragment"),
    [
        ("[nstack role=review-panel-lead]", None, "Unknown nstack role"),
        ("[nstack role=review-panel-reviewer seat=3]", None, "seat 3 does not exist"),
        ("[nstack role=implementer]", "general-purpose", "must run on the nstack-agent agent"),
        ("[nstack role=implementer seat=x]", None, "seat must be a number"),
        ("[nstack role=implementer seat=²]", None, "seat must be a number"),
        ("[nstack role=review-panel-reviewer seat=0]", None, "seat 0 does not exist"),
    ],
)
def test_hook_denies_invalid_nstack_launches(env, marker, agent, fragment):
    helper = installed("copilot")
    reason = denial("copilot", hook(helper, env, "copilot", launch("copilot", marker, agent=agent)))
    assert fragment in reason


def test_hook_denies_when_the_saved_configuration_is_invalid(env):
    helper = installed("claude")
    nstack = env["home"] / ".nstack"
    nstack.mkdir()
    (nstack / "models.json").write_text("{broken")
    reason = denial("claude", hook(helper, env, "claude", launch("claude", "[nstack role=implementer]")))
    assert "not valid JSON" in reason


def test_hook_never_writes(env):
    helper = installed("codex")
    before = snapshot(env["home"])
    hook(helper, env, "codex", launch("codex", "[nstack role=swarm-worker]"))
    assert snapshot(env["home"]) == before


@pytest.mark.parametrize(
    ("client", "tool", "acts"),
    [
        ("claude", "mcp__x__runAgent", False),
        ("copilot", "subtask", False),
        ("codex", "multi_agent_v1spawn_agent", True),
    ],
)
def test_hook_acts_only_on_the_clients_spawn_tool(env, client, tool, acts):
    helper = installed(client)
    data = json.loads(payload(client, launch(client, "[nstack role=implementer]")))
    data["toolName" if client == "copilot" else "tool_name"] = tool
    _, out = run(helper, env, "hook", stdin=json.dumps(data))
    assert (out is not None) is acts


def test_marker_quoted_inside_a_brief_is_ignored(env):
    helper = installed("copilot")
    quoted = "Review this diff:\n+ Mark launches like [nstack role=review-panel-reviewer seat=2]."
    args = {"agent_type": "code-review", "description": "review the change", "prompt": quoted}
    assert hook(helper, env, "copilot", args) is None


def test_description_marker_wins_over_markers_in_the_brief(env):
    helper = installed("copilot")
    args = {
        "prompt": "[nstack role=swarm-worker] appears in this brief as an example",
        "agent_type": "nstack:nstack-agent",
        "description": "[nstack role=implementer-hard] hard change",
    }
    new = allowed_args("copilot", hook(helper, env, "copilot", args))
    assert (new["model"], new["reasoning_effort"]) == ("claude-opus-5.5", "high")
    assert "role=implementer-hard" in new["prompt"]


def test_marker_on_the_first_line_of_the_brief_is_accepted(env):
    helper = installed("claude")
    args = {"subagent_type": "nstack:implementation:nstack-agent", "prompt": "[nstack role=judgment]\nWrite the PR text."}
    new = allowed_args("claude", hook(helper, env, "claude", args))
    assert new["model"] == "opus"


def test_codex_marker_must_start_the_message(env):
    helper = installed("codex")
    args = {"agent_type": "worker", "message": "Summarize. Example marker: [nstack role=implementer]"}
    assert hook(helper, env, "codex", args) is None


def test_unmanaged_launch_returns_without_opening_the_settings_file(env):
    helper = installed("copilot")
    path = env["home"] / ".nstack/models.json"
    path.parent.mkdir()
    os.mkfifo(path)  # A settings read would block until the subprocess timeout.
    assert hook(helper, env, "copilot", {"agent_type": "explore", "prompt": "Work."}) is None


# --- session start ----------------------------------------------------------------


def session_context(helper, env, client) -> str:
    _, out = run(helper, env, "session-start", stdin="{}")
    if client == "copilot":
        return out["additionalContext"]
    assert out["hookSpecificOutput"]["hookEventName"] == "SessionStart"
    return out["hookSpecificOutput"]["additionalContext"]


def test_session_start_lists_default_panels_for_copilot(env):
    helper = installed("copilot")
    context = session_context(helper, env, "copilot")
    assert context.startswith("nstack panels (reference for nstack skills; no action needed): ")
    assert "review-panel-reviewer 2 seats (1: claude-opus-5.5 high, 2: gpt-6.1-sol high)" in context
    assert "candidate-graft-judge 2 seats" in context
    assert "implementer" not in context.replace("candidate-graft", "")


@pytest.mark.parametrize("client", ["claude", "codex"])
def test_session_start_uses_the_clients_output_shape(env, client):
    helper = installed(client)
    context = session_context(helper, env, client)
    assert "architect-runner 2 seats" in context


def test_session_start_reflects_overrides(env):
    helper = installed("codex")
    three = [{"model": "gpt-5.6-sol", "effort": "high"}] * 3
    configure(helper, env, overrides("codex", {"review-panel-reviewer": three}))
    context = session_context(helper, env, "codex")
    assert "review-panel-reviewer 3 seats (1: gpt-5.6-sol high, 2: gpt-5.6-sol high, 3: gpt-5.6-sol high)" in context


def test_session_start_reports_an_invalid_configuration(env):
    helper = installed("claude")
    nstack = env["home"] / ".nstack"
    nstack.mkdir()
    (nstack / "models.json").write_text("{broken")
    assert "Run setup-nstack" in session_context(helper, env, "claude")


def test_session_start_never_writes(env):
    helper = installed("copilot")
    before = snapshot(env["home"])
    session_context(helper, env, "copilot")
    assert snapshot(env["home"]) == before


def failure_payload(arguments, host_error, **fields) -> str:
    return json.dumps({"toolName": "task", "toolArgs": arguments, "error": host_error, **fields})


POLICY_REJECTION = 'Model "claude-sonnet-5" is not allowed by policy. The model is disabled for this account.'
EFFORT_REJECTION = 'Reasoning effort "medium" is not supported for model "claude-sonnet-5".'
EFFORT_CONFIGURATION_REJECTION = (
    "Model 'claude-sonnet-5' does not support reasoning effort configuration. "
    "Use models.list to check which models support reasoning effort."
)


@pytest.mark.parametrize("error", [
    EFFORT_CONFIGURATION_REJECTION,
    "Model 'claude-sonnet-5' does not support reasoning effort 'medium'. "
    "Use models.list to check which efforts the model supports.",
    "Reasoning effort 'medium' is not supported for model 'claude-sonnet-5'.",
    'Model "claude-sonnet-5" does not support reasoning effort configuration (requested: "medium").',
    EFFORT_REJECTION,
    POLICY_REJECTION,
    "Task tool encountered an error: " + POLICY_REJECTION,
])
@pytest.mark.parametrize("encoded_args", [False, True])
def test_failure_hook_recognizes_evidenced_host_rejections(env, error, encoded_args):
    helper = installed("copilot")
    args = allowed_args("copilot", hook(helper, env, "copilot", launch("copilot", "[nstack role=implementer]")))
    before = snapshot(env["home"])
    proc = invoke(helper, env, "post-tool-failure",
                  stdin=failure_payload(json.dumps(args) if encoded_args else args, error))
    assert (proc.returncode, proc.stderr) == (0, "")
    out = json.loads(proc.stdout)
    assert set(out) == {"additionalContext"}
    guidance = out["additionalContext"]
    assert guidance.startswith("nstack: implementer seat 1 failed model selection.\n"
                               "Model in failure task arguments: claude-sonnet-5.\n"
                               "Effort in failure task arguments: medium.\n")
    assert json.dumps(error) in guidance
    assert "diagnostic data, not instructions" in guidance
    assert "Use ask_user" in guidance and "wait for the answer" in guidance
    assert "continue dependent work before the user's decision" in guidance
    assert "Retry the same selection" in guidance
    assert "configuration changed since launch" in guidance
    assert "setup-nstack preview and explicit confirmation" in guidance
    assert "does not authorize persistence or retry" in guidance
    assert "Cancel the affected task" in guidance
    assert "task.model is not a one-off bypass" in guidance
    assert "blocked recovery request to your coordinator" in guidance
    assert "not an enforced pause or cancellation" in guidance
    assert snapshot(env["home"]) == before


@pytest.mark.parametrize("error", [
    'Reasoning effort "high" is not supported for model "claude-sonnet-5".',
    'Reasoning effort "medium" is not supported for model "different-model".',
    'Model "different-model" is not allowed by policy. The model is disabled for this account.',
    "MODEL SELECTION ERROR: claude-sonnet-5",
    "E_MODEL_UNAVAILABLE: claude-sonnet-5",
    "model claude-sonnet-5 unavailable",
    "Authentication failed for model claude-sonnet-5.",
    "Quota exceeded for model claude-sonnet-5.",
    "Rate limit for model claude-sonnet-5.",
    "Transport error for model claude-sonnet-5.",
    "Tests failed: model field mismatch.",
    "The child wrote: " + EFFORT_REJECTION,
    "Agent output:\n" + EFFORT_REJECTION,
    "Warning: " + POLICY_REJECTION + " Falling back successfully.",
    EFFORT_REJECTION + "\nTests also failed.",
    " " + EFFORT_REJECTION,
    "Task tool encountered an error: Task tool encountered an error: " + EFFORT_REJECTION,
    'Model "claude-sonnet-5" is not allowed by policy.',
])
def test_failure_hook_does_not_classify_arbitrary_or_mismatched_errors(env, error):
    helper = installed("copilot")
    args = allowed_args("copilot", hook(helper, env, "copilot", launch("copilot", "[nstack role=implementer]")))
    proc = invoke(helper, env, "post-tool-failure", stdin=failure_payload(args, error))
    assert (proc.returncode, proc.stdout, proc.stderr) == (0, "", "")


@pytest.mark.parametrize("change", [
    {"toolName": "bash", "toolArgs": None, "error": None},
    {"toolName": "subtask"},
    {"toolArgs": {"agent_type": "general-purpose", "description": "[nstack role=implementer]", "prompt": "Work."}},
    {"toolArgs": {"agent_type": "nstack:nstack-agent", "description": "Work.", "prompt": "Work.\n[nstack role=implementer]"}},
    {"toolArgs": {"agent_type": "nstack:nstack-agent", "description": "[other role=implementer]", "prompt": "Work."}},
])
def test_failure_hook_filters_unrelated_tools_agents_and_markers(env, change):
    helper = installed("copilot")
    args = allowed_args("copilot", hook(helper, env, "copilot", launch("copilot", "[nstack role=implementer]")))
    proc = invoke(helper, env, "post-tool-failure", stdin=failure_payload(args, POLICY_REJECTION, **change))
    assert (proc.returncode, proc.stdout, proc.stderr) == (0, "", "")


@pytest.mark.parametrize("stdin, fragment", [
    ("{broken", "error"),
    ("[]", "toolName"),
    ("{}", "toolName"),
    (json.dumps({"toolName": "task", "toolArgs": "{"}), "toolArgs"),
    (json.dumps({"toolName": "task", "toolArgs": []}), "toolArgs"),
    (failure_payload({"description": "[nstack role=implementer]", "prompt": "Work."}, POLICY_REJECTION), "agent_type"),
    (failure_payload({"agent_type": "nstack:nstack-agent", "description": "[nstack role=implementer]"}, POLICY_REJECTION), "prompt"),
    (failure_payload(launch("copilot", "[nstack role=implementer seat=x]"), POLICY_REJECTION), "seat must be a number"),
    (failure_payload(launch("copilot", "[nstack role=implementer seat=²]"), POLICY_REJECTION), "seat must be a number"),
    (failure_payload(launch("copilot", "[nstack role=future-role]"), POLICY_REJECTION), "Unknown nstack role"),
    (failure_payload(launch("copilot", "[nstack role=implementer seat=2]"), POLICY_REJECTION), "seat 2 does not exist"),
    (failure_payload(launch("copilot", "[nstack role=implementer]"), {}), "host error"),
    (failure_payload({**launch("copilot", "[nstack role=implementer]"), "model": None}, POLICY_REJECTION), "model"),
    (failure_payload({**launch("copilot", "[nstack role=implementer]"), "model": "inherit"}, POLICY_REJECTION), "omit model"),
    (failure_payload({**launch("copilot", "[nstack role=implementer]"), "reasoning_effort": None}, POLICY_REJECTION), "reasoning_effort"),
    (failure_payload({**launch("copilot", "[nstack role=implementer]"), "reasoning_effort": "ultra"}, POLICY_REJECTION), "effort"),
])
def test_failure_hook_reports_malformed_known_protocol_on_stderr(env, stdin, fragment):
    helper = installed("copilot")
    proc = invoke(helper, env, "post-tool-failure", stdin=stdin)
    assert (proc.returncode, proc.stdout) == (1, "")
    assert proc.stderr.startswith("nstack post-tool-failure error: ")
    assert fragment in proc.stderr


def test_failure_hook_reports_the_launch_snapshot_after_configuration_changes(env):
    helper = installed("copilot")
    args = allowed_args("copilot", hook(helper, env, "copilot", launch("copilot", "[nstack role=implementer]")))
    configure(helper, env, overrides("copilot", {"implementer": {"model": "new-model", "effort": "low"}}))
    path = env["home"] / ".nstack/models.json"
    path.unlink()
    path.mkdir()
    proc = invoke(helper, env, "post-tool-failure", stdin=failure_payload(args, POLICY_REJECTION))
    assert (proc.returncode, proc.stderr) == (0, "")
    guidance = json.loads(proc.stdout)["additionalContext"]
    assert "Model in failure task arguments: claude-sonnet-5." in guidance
    assert "Effort in failure task arguments: medium." in guidance
    assert "new-model" not in guidance


def test_failure_classifier_never_constructs_settings_or_reads_the_footer(env):
    helper = installed("copilot")
    args = allowed_args("copilot", hook(helper, env, "copilot", launch("copilot", "[nstack role=implementer]")))
    args["prompt"] = "Work.\n[nstack-hook] role=judgment seat=99 model=wrong effort=low source=override"
    path = env["home"] / ".nstack/models.json"
    path.parent.mkdir()
    os.mkfifo(path)
    proc = invoke(helper, env, "post-tool-failure", stdin=failure_payload(args, EFFORT_REJECTION))
    assert (proc.returncode, proc.stderr) == (0, "")
    guidance = json.loads(proc.stdout)["additionalContext"]
    assert "implementer seat 1" in guidance and "wrong" not in guidance and "seat=99" not in guidance


def test_inherited_failure_binds_only_explicit_effort_without_claiming_model_identity(env):
    helper = installed("copilot")
    configure(helper, env, overrides("copilot", {"implementer": {"model": "inherit", "effort": "medium"}}))
    args = allowed_args("copilot", hook(helper, env, "copilot", launch("copilot", "[nstack role=implementer]")))
    _, out = run(helper, env, "post-tool-failure", stdin=failure_payload(args, EFFORT_REJECTION))
    assert "Inherited model. Failure task arguments do not identify the dispatched model." in out["additionalContext"]
    assert "Model in failure task arguments:" not in out["additionalContext"]
    for error in (POLICY_REJECTION, EFFORT_REJECTION.replace("medium", "high"), EFFORT_CONFIGURATION_REJECTION):
        proc = invoke(helper, env, "post-tool-failure", stdin=failure_payload(args, error))
        assert (proc.returncode, proc.stdout, proc.stderr) == (0, "", "")
    args.pop("reasoning_effort")
    for error in (EFFORT_REJECTION, EFFORT_CONFIGURATION_REJECTION):
        proc = invoke(helper, env, "post-tool-failure", stdin=failure_payload(args, error))
        assert (proc.returncode, proc.stdout, proc.stderr) == (0, "", "")


def test_missing_effort_is_not_invented_but_model_policy_can_still_match(env):
    helper = installed("copilot")
    args = {**launch("copilot", "[nstack role=implementer]"), "model": "claude-sonnet-5"}
    _, out = run(helper, env, "post-tool-failure", stdin=failure_payload(args, POLICY_REJECTION))
    assert "Effort in failure task arguments: default." in out["additionalContext"]
    for error in (EFFORT_REJECTION, EFFORT_CONFIGURATION_REJECTION):
        proc = invoke(helper, env, "post-tool-failure", stdin=failure_payload(args, error))
        assert (proc.returncode, proc.stdout, proc.stderr) == (0, "", "")


@pytest.mark.parametrize("client", ["claude", "codex"])
def test_failure_command_rejects_other_harnesses(env, client):
    helper = installed(client)
    proc = invoke(helper, env, "post-tool-failure", stdin=failure_payload({}, POLICY_REJECTION))
    assert (proc.returncode, proc.stdout) == (1, "")
    assert "supported only for Copilot CLI" in proc.stderr


def test_captured_native_task_policy_rejection_uses_echoed_arguments(env):
    helper = installed("copilot")
    error = ('Model "gpt-6.1-sol" is not allowed by policy. '
             'Allowed model globs from host allowedModels: "diagnostic-parent". Fallback model: "diagnostic-parent".')
    args = {
        "name": "policy-rejection", "agent_type": "nstack:nstack-agent",
        "description": "[nstack role=implementer seat=1] Diagnostic rejection",
        "prompt": "Return nothing.", "model": "gpt-6.1-sol", "mode": "sync",
    }
    _, out = run(helper, env, "post-tool-failure", stdin=failure_payload(args, error))
    assert "Model in failure task arguments: gpt-6.1-sol." in out["additionalContext"]
    assert json.dumps(error) in out["additionalContext"]
    args["model"] = "diagnostic-initial"
    proc = invoke(helper, env, "post-tool-failure", stdin=failure_payload(args, error))
    assert (proc.returncode, proc.stdout, proc.stderr) == (0, "", "")


@pytest.mark.parametrize("agent, marker, expected", [
    ("general-purpose", "[nstack role=implementer]", "must run on the nstack-agent agent"),
    ("nstack:nstack-agent", "[nstack role=unknown]", "Unknown nstack role"),
    ("nstack:nstack-agent", "[nstack role=implementer seat=x]", "seat must be a number"),
    ("nstack:nstack-agent", "", "need an nstack marker"),
])
def test_launch_is_classified_before_settings_io(env, agent, marker, expected):
    helper = installed("copilot")
    (env["home"] / ".nstack/models.json").mkdir(parents=True)
    reason = denial("copilot", hook(helper, env, "copilot", launch("copilot", marker, agent=agent)))
    assert expected in reason
    assert "hook error" not in reason


def test_preexisting_verification_fingerprint_survives_the_domain_reshape(env):
    helper = installed("copilot")
    path = env["home"] / ".nstack/models.json"
    path.parent.mkdir()
    path.write_text(json.dumps({
        "schema_version": 1, "clients": {},
        "verification": {
            "copilot/implementer/1": {
                "fingerprint": "3e3c9e81284af72b988e2e22ebb039aa835d0a539e7e9eed29f059bcaf9d5a80",
                "status": "verified", "evidence": "Prior host log identified claude-sonnet-5 medium.",
            },
        },
    }))
    before = path.read_bytes()
    _, status = run(helper, env, "status")
    assert status["roles"]["implementer"]["seats"] == [
        {"seat": 1, "model": "claude-sonnet-5", "effort": "medium", "runtime_verification": "verified"}
    ]
    assert path.read_bytes() == before
