"""Black-box fetch contract. Only uname, cat and a recording gh are on PATH."""

import json
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from .native_preview import native_plugin_dir

FIXTURES = Path(__file__).parent / "fixtures/python/fetch"
BASELINE = [json.loads(row) for row in (FIXTURES / "baseline.jsonl").read_text().splitlines()]
pytestmark = pytest.mark.native_compiler


def installed_prefix(root):
    skill = root / "skills/nstack-flow"
    ref = (skill / "references/fetch-nstack-trunk.md").read_text()
    line = re.search(r"^(.+) <path under plugins/nstack>$", ref, re.M)[1]
    return shlex.split(line.replace("<nstack-flow skill directory>", str(skill))
                       .replace("${CLAUDE_PLUGIN_ROOT}", str(root)))


@pytest.fixture
def env(tmp_path):
    tools = tmp_path / "bin"
    tools.mkdir()
    for name in ("uname", "cat"):
        (tools / name).symlink_to(shutil.which(name))
    shutil.copyfile(FIXTURES / "gh", tools / "gh")
    (tools / "gh").chmod(0o755)
    (tmp_path / "body").write_bytes(b"rule\x00\xff\r\n")
    return {"HOME": str(tmp_path), "PATH": str(tools), "GH_HOST": "not-the-requested-host.example.test"}


def run(argv, env):
    return subprocess.run(argv, env=env, input=b"must not reach gh\n", cwd=env["HOME"],
                          capture_output=True, timeout=10)


def calls(env):
    path = Path(env["HOME"]) / "calls"
    if not path.exists():
        return []
    fields = path.read_bytes().decode().split("\0")[:-1]
    result = []
    while fields:
        count = int(fields.pop(0)) + 3  # argv, two token-presence flags, stdin
        result.append(fields[:count])
        del fields[:count]
    return result


@pytest.mark.parametrize("case", BASELINE, ids=lambda c: c["name"])
def test_python_baseline(case, env):
    r = run([native_plugin_dir("copilot") / "bin/nstack", "fetch-nstack-trunk", *case["args"]],
            {**env, **case["env"]})
    assert r.returncode == case["exit"]
    assert r.stdout == bytes.fromhex(case["stdout_hex"])
    assert (json.loads(r.stderr) if r.stderr else None) == case["error"]
    assert calls(env) == case["calls"]


@pytest.mark.parametrize("harness", ["claude", "copilot", "codex"])
def test_saved_python_prefix_and_rebound_installed_reference(harness, env):
    root = native_plugin_dir(harness)
    forwarder = root / "skills/nstack-flow/scripts/fetch_nstack_trunk.py"
    args = ["skills/swarm/SKILL.md", "--hostname", "forge.example.test"]
    saved = run([sys.executable, "-I", "-S", forwarder, "--harness", harness, *args], env)
    rebound = run([*installed_prefix(root), *args], env)
    assert saved.returncode == rebound.returncode == 0
    assert saved.stderr == rebound.stderr == b""
    assert saved.stdout == rebound.stdout == b"rule\x00\xff\r\n"
    assert calls(env) == 2 * [[
        "api", "--hostname", "forge.example.test",
        f"repos/nilpath/nilpath-marketplace/contents/dist/{harness}/plugins/nstack/skills/swarm/SKILL.md?ref=main",
        "-H", "Accept: application/vnd.github.raw+json", "", "", "eof",
    ]]


def test_diagnostics_redact_token_values(env):
    r = run([*installed_prefix(native_plugin_dir("copilot")), "rule"],
            {**env, "RESPONSE": "diagnostic", "GH_TOKEN": "fixture-value", "GITHUB_TOKEN": "fixture"})
    assert r.returncode == 1 and not r.stdout
    assert json.loads(r.stderr)["stderr"] == "gh: [REDACTED] and [REDACTED]"
    assert b"fixture" not in r.stderr
    assert len(calls(env)) == 1


def test_missing_gh_cannot_fetch(env):
    (Path(env["PATH"]) / "gh").unlink()
    r = run([*installed_prefix(native_plugin_dir("copilot")), "rule"], env)
    assert r.returncode == 1 and not r.stdout and not calls(env)
    assert json.loads(r.stderr) == {"error": "gh_failed", "message": "Could not run gh api: FileNotFoundError."}


def test_usage_never_starts_gh(env):
    command = [native_plugin_dir("copilot") / "bin/nstack", "fetch-nstack-trunk"]
    help_result = run([*command, "--help"], env)
    assert help_result.returncode == 0 and not help_result.stderr
    assert b"--ignore-env-token" in help_result.stdout
    invalid = run([*command, "rule", "--harness", "invalid"], env)
    assert invalid.returncode == 2 and not invalid.stdout
    assert b"invalid choice" in invalid.stderr
    assert not calls(env)
