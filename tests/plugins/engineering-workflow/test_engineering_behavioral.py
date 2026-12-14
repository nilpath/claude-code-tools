from pathlib import Path

import pytest

from behavioral.cases import run_behavioral_fixture

FIXTURES_DIR = Path(__file__).parent / "fixtures/behavioral"
CASES = (
    "code-reviewer-agent",
    "executing-plan-skill",
    "executing-plan-skill-multitask",
    "performing-code-review-skill",
    "planning-skill",
    "researching-skill",
)


@pytest.mark.behavioral
@pytest.mark.parametrize(
    "fixture_dir", [FIXTURES_DIR / name for name in CASES], ids=CASES,
)
def test_behavioral(fixture_dir):
    run_behavioral_fixture(fixture_dir)
