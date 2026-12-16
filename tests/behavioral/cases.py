"""Run a plugin-owned behavioral fixture through Claude CLI."""

from pathlib import Path
import yaml
from behavioral.runner import run_skill_test
from behavioral.assertions import assert_required_invocations, assert_expected_sequence
from paths import PLUGIN_DIRS


def run_behavioral_fixture(fixture_dir: Path):
    prompt_file = fixture_dir / "prompt.md"
    expectations_file = fixture_dir / "expectations.yaml"
    context_dir = fixture_dir / "context"

    assert prompt_file.exists(), f"Missing prompt.md in {fixture_dir.name}"
    assert expectations_file.exists(), f"Missing expectations.yaml in {fixture_dir.name}"

    prompt = prompt_file.read_text().strip()
    expectations = yaml.safe_load(expectations_file.read_text())

    calls = run_skill_test(
        prompt=prompt,
        context_dir=context_dir if context_dir.exists() else None,
        plugin_dirs=PLUGIN_DIRS,
    )

    if required := expectations.get("required_invocations"):
        assert_required_invocations(calls, required)

    if sequence := expectations.get("expected_sequence"):
        assert_expected_sequence(calls, sequence)
