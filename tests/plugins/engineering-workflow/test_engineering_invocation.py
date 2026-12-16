"""Engineering handoffs require explicit user invocation."""

import json

import frontmatter
import pytest

from paths import RENDERED_ROOT


def test_shared_copilot_registry_routes_to_flagged_skills():
    registry = json.loads((RENDERED_ROOT / ".github/plugin/marketplace.json").read_text())
    plugin = next(p for p in registry["plugins"] if p["name"] == "engineering-workflow")
    assert plugin["source"] == "dist/copilot/plugins/engineering-workflow"
    for name in {"researching", "planning"}:
        skill_md = RENDERED_ROOT / plugin["source"] / "skills" / name / "SKILL.md"
        assert frontmatter.load(str(skill_md)).metadata["disable-model-invocation"] is True


@pytest.mark.parametrize(
    ("harness", "command"),
    [
        ("claude", "/engineering-workflow:planning"),
        ("copilot", "/planning"),
        ("codex", "$planning"),
    ],
)
def test_researching_handoff_requires_user_invocation(harness, command):
    skill_md = (
        RENDERED_ROOT / "dist" / harness / "plugins" / "engineering-workflow"
        / "skills" / "researching" / "SKILL.md"
    )
    post = frontmatter.load(str(skill_md))
    assert f"`{command} docs/features/<NNN>-<feature-slug>`" in post.content
    assert "Do not invoke planning automatically" in post.content
    assert "You MUST use this skill before" not in post.metadata["description"]
    assert "Then invoke" not in post.content
