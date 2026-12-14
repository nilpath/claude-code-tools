import json
import os
from pathlib import Path
import subprocess
import sys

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
