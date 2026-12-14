"""Git-tools ships usable skills and their linked commit guidance."""

import frontmatter
import pytest

from paths import RENDERED_ROOT


@pytest.mark.parametrize("harness", ["claude", "copilot", "codex"])
def test_commit_skill_ships_scoped_tools_and_linked_guidance(harness):
    skill = (
        RENDERED_ROOT / "dist" / harness
        / "plugins/git-tools/skills/git-commits/SKILL.md"
    )
    post = frontmatter.load(str(skill))
    assert post.metadata["name"] == "git-commits"
    if harness == "claude":
        assert post.metadata["allowed-tools"] == (
            "Bash(git add:*), Bash(git status:*), Bash(git commit:*), "
            "Bash(git diff:*), Bash(git log:*), Read"
        )
    else:
        assert "allowed-tools" not in post.metadata
    assert "[Detailed guidelines](references/commit-guidelines.md)" in post.content
    guidance = (skill.parent / "references/commit-guidelines.md").read_text()
    assert "git commit" in guidance
