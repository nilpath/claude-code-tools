from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from buildkit.build import build
from buildkit.config import load_config
from paths import ROOT

from native_fixture import preseed
from .native_preview import native_plugin_dir, seed_runtime

FIXTURES = Path(__file__).parent / "fixtures/python/checker"
HARNESS = ("claude", "copilot", "codex")
pytestmark = pytest.mark.native_compiler


def valid_plan(cadence: str = "/loop 1h") -> str:
    return (FIXTURES / "valid.input").read_text().replace("/loop 1h", cadence)


def installed(harness: str) -> Path:
    return native_plugin_dir(harness) / "bin/nstack"


@pytest.fixture
def checker() -> Path:
    return installed("claude")


@pytest.fixture
def run(tmp_path):
    tools = tmp_path / "os tools"
    tools.mkdir()
    (tools / "uname").symlink_to(shutil.which("uname"))
    seed_runtime(tmp_path, tools)
    env = {"HOME": str(tmp_path), "NSTACK_HOME": str(tmp_path / "settings"), "PATH": str(tools)}

    def invoke(launcher, *args):
        return subprocess.run(
            [launcher, "check-plan", *args], env=env, cwd=tmp_path,
            capture_output=True, timeout=5,
        )

    return invoke


@pytest.mark.parametrize("harness", HARNESS)
def test_harness_requires_its_rendered_cadence(tmp_path: Path, harness: str, run) -> None:
    checker = installed(harness)
    cadence = "/loop 1h" if harness == "claude" else "native recurring automation every 1h"
    other = "native recurring automation every 1h" if harness == "claude" else "/loop 1h"
    plan = tmp_path / "plan.md"
    plan.write_text(valid_plan(cadence))
    assert run(checker, plan).returncode == 0
    plan.write_text(valid_plan(other))
    result = run(checker, plan)
    assert result.returncode == 1
    assert f'Program checklist lacks "{cadence}"'.encode() in result.stderr


def test_scheduling_prose_reaches_callers_and_checker(tmp_path: Path, monkeypatch, run) -> None:
    config = load_config(ROOT)
    for client in HARNESS:
        config.harnesses[client].raw["prose"].update(
            schedule="the fixture scheduler", schedule_hourly=f'{client} audit every "60 minutes"',
        )
    target = "-".join(subprocess.check_output(["go", "env", "GOHOSTOS", "GOHOSTARCH"], text=True).splitlines())
    monkeypatch.setattr("buildkit.native.NATIVE_TARGETS", (target,))
    monkeypatch.setattr("buildkit.build.load_config", lambda _: config)
    tree = tmp_path / "installed plugins"
    result = build(ROOT, out_root=tree, native={"nstack"})
    preseed(tmp_path, result.artifacts["nstack"])
    plan = tmp_path / "plan.md"
    for client in HARNESS:
        checker = tree / "dist" / client / "plugins/nstack/bin/nstack"
        cadence = config.harnesses[client].raw["prose"]["schedule_hourly"]
        playbooks = checker.parents[1] / "skills/nstack-flow/playbooks"
        assert "under the fixture scheduler when available" in (playbooks / "babysit.md").read_text()
        template = (playbooks / "multi-phase-plan.md").read_text()
        assert f'`{cadence}`' in template
        assert "On the operator's go, arm the audit tick" in template
        plan.write_text(valid_plan(cadence))
        accepted = run(checker, plan)
        assert accepted.returncode == 0, accepted.stderr
        plan.write_text(valid_plan())
        rejected = run(checker, plan)
        assert rejected.returncode == 1
        assert f'Program checklist lacks "{cadence}"'.encode() in rejected.stderr


def test_missing_path_has_usage_and_exit_two(checker: Path, run) -> None:
    result = run(checker)
    assert result.returncode == 2
    assert result.stdout == b""
    assert result.stderr == b"Usage: python3 check_plan.py <plan.md>\n"


def test_nonexistent_file_fails_without_a_report(checker: Path, run) -> None:
    result = run(checker, "not-a-plan.md")
    assert result.returncode == 1
    assert result.stdout == b""
    assert b"not-a-plan.md" in result.stderr


def test_accepts_valid_plan_and_ignores_extra_arguments(checker: Path, tmp_path: Path, run) -> None:
    plan = tmp_path / "plan.md"
    plan.write_text(valid_plan())
    result = run(checker, plan, "ignored", "also-ignored")
    expected = json.loads((FIXTURES / "valid.expected.json").read_text())
    assert result.returncode == expected["exit"]
    assert result.stdout == expected["stdout"].encode()
    assert result.stderr == expected["stderr"].encode()


@pytest.mark.parametrize(
    "suffix",
    [
        "```markdown\n## Example only\n```\n",
        "   ```markdown\n## Example only\n   ```\n",
        "```markdown\n## Example only\n````\n",
        "````markdown\n```markdown\n## Example only\n```\n````\n",
        "~~~markdown `info`\n## Example only\n ~~~\n",
        "````markdown\n~~~\n## Example only\n````\n",
    ],
)
def test_fences_ignore_example_headings(checker: Path, tmp_path: Path, suffix: str, run) -> None:
    plan = tmp_path / "plan.md"
    plan.write_text(valid_plan() + suffix)
    assert run(checker, plan).returncode == 0


@pytest.mark.parametrize("suffix", ["  ", "\t"])
def test_ports_upstream_rejected_suffixed_closers(checker: Path, tmp_path: Path, suffix: str, run) -> None:
    plan = tmp_path / "plan.md"
    plan.write_text(valid_plan() + f"```markdown\n## Example only\n```{suffix}\n## Example only\n")
    result = run(checker, plan)
    assert result.returncode == 1
    assert b'"## Example only" after Close the program is not an appendix' in result.stderr


@pytest.mark.parametrize(
    ("suffix", "diagnostic"),
    [
        ("```markdown\nThis prose has a mid-sentence colon: inside code\n```\nThis prose has a mid-sentence colon: bad.\n", "mid-sentence colon"),
        ("```markdown `invalid`\n## Example only\n```\n", '"## Example only" after Close the program is not an appendix'),
    ],
)
def test_ports_upstream_rejection_cases(checker: Path, tmp_path: Path, suffix: str, diagnostic: str, run) -> None:
    plan = tmp_path / "plan.md"
    plan.write_text(valid_plan() + suffix)
    result = run(checker, plan)
    assert result.returncode == 1
    assert diagnostic.encode() in result.stderr


def test_frontmatter_crlf_bom_and_unicode_digits_preserve_lexical_rules(checker: Path, tmp_path: Path, run) -> None:
    plan = tmp_path / "plan.md"
    text = "---\r\nkey: value\r\n---\r\n" + valid_plan().replace("Lane 10.", "Lane ١٠.")
    plan.write_bytes(b"\xef\xbb\xbf" + text.encode())
    result = run(checker, plan)
    assert result.returncode == 1
    assert b"lanes are [1,2,3,4,5,6,7,8,9], expected 1 to 10" in result.stderr
    assert b"live box is not a lane" in result.stderr


def test_large_lane_numbers_use_javascript_number_display(checker: Path, tmp_path: Path, run) -> None:
    plan = tmp_path / "plan.md"
    plan.write_text(valid_plan().replace("Lane 10.", "Lane 1000000000000000000000."))
    result = run(checker, plan)
    assert result.returncode == 1
    assert b"lanes are [1,2,3,4,5,6,7,8,9,1e+21], expected 1 to 10" in result.stderr


@pytest.mark.parametrize("harness", HARNESS)
@pytest.mark.parametrize("name", sorted(p.stem for p in FIXTURES.glob("*.input")))
def test_pinned_oracle_fixtures(tmp_path: Path, harness: str, name: str, run) -> None:
    plan = tmp_path / "plan.md"
    cadence = load_config(ROOT).harnesses[harness].raw["prose"]["schedule_hourly"]
    contents = (FIXTURES / f"{name}.input").read_bytes()
    plan.write_bytes(contents.replace(b"/loop 1h", cadence.encode()))
    result = run(installed(harness), plan)
    expected = json.loads((FIXTURES / f"{name}.expected.json").read_text())
    assert result.returncode == expected["exit"]
    for stream in ("stdout", "stderr"):
        assert getattr(result, stream) == expected[stream].replace("<PLAN>", str(plan)).replace("/loop 1h", cadence).encode()
    assert plan.read_bytes() == contents.replace(b"/loop 1h", cadence.encode())


def test_wide_line_and_malformed_utf8(checker, tmp_path, run):
    plan = tmp_path / "plan.md"
    plan.write_bytes(valid_plan().encode() + b"x" * 100_000 + b": bad\n## \xe2\x82\xff\n")
    result = run(checker, plan)
    assert result.returncode == 1
    assert result.stderr.decode().splitlines() == [
        f"{plan}:50: mid-sentence colon",
        f'{plan}:51: "## \ufffd\ufffd" after Close the program is not an appendix',
    ]
