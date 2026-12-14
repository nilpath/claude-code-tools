"""Selected skills require explicit invocation in each generated harness."""

import frontmatter
import pytest
import yaml

from paths import RENDERED_ROOT
SELECTED_SKILLS = {
    "authoring-tools": {"creating-skills", "creating-agents"},
    "engineering-workflow": {"planning", "researching"},
    "nstack": {
        "benchmark-checklist",
        "control-cli",
        "control-ui",
        "create-verification-skill",
        "deslop",
        "figure-it-out",
        "maintain-verification-skill",
        "no-comments",
        "nstack-flow",
        "nstack-help",
        "principle-attack-the-premise",
        "principle-boundary-discipline",
        "principle-build-the-lever",
        "principle-encode-lessons-in-structure",
        "principle-exhaust-the-design-space",
        "principle-experience-first",
        "principle-explain-the-number",
        "principle-fix-root-causes",
        "principle-foundational-thinking",
        "principle-guard-the-context-window",
        "principle-laziness-protocol",
        "principle-make-operations-idempotent",
        "principle-migrate-callers-then-delete-legacy-apis",
        "principle-minimize-reader-load",
        "principle-model-the-domain",
        "principle-never-block-on-the-human",
        "principle-own-coherent-responsibilities",
        "principle-outcome-oriented-execution",
        "principle-prove-it-works",
        "principle-redesign-from-first-principles",
        "principle-separate-before-serializing-shared-state",
        "principle-sequence-verifiable-units",
        "principle-depend-on-caller-contracts",
        "principle-extend-at-evidenced-seams",
        "principle-preserve-substitution-contracts",
        "principle-subtract-before-you-add",
        "principle-test-behavior-not-implementation",
        "principle-type-system-discipline",
        "python-best-practices",
        "setup-nstack",
        "show-me-your-work",
        "tdd",
        "technical-writing",
        "typescript-best-practices",
        "unslop",
    },
}


@pytest.mark.parametrize("harness", ["claude", "copilot", "codex"])
def test_invocation_policy_matches_supported_skills(harness):
    plugins_dir = RENDERED_ROOT / "dist" / harness / "plugins"
    selected = set()
    for skill_md in sorted(plugins_dir.glob("*/skills/*/SKILL.md")):
        plugin = skill_md.parents[2].name
        name = skill_md.parent.name
        post = frontmatter.load(str(skill_md))
        is_selected = name in SELECTED_SKILLS.get(plugin, set())
        sidecar = skill_md.parent / "agents" / "openai.yaml"
        if is_selected:
            selected.add(name)
        if harness in {"claude", "copilot"}:
            if is_selected:
                assert post.metadata["disable-model-invocation"] is True
                assert post.metadata.get("user-invocable", True) is True
            else:
                assert "disable-model-invocation" not in post.metadata
            assert not sidecar.exists()
            assert not (skill_md.parent / "agents").exists()
        else:
            assert "disable-model-invocation" not in post.metadata
            assert "user-invocable" not in post.metadata
            if is_selected:
                assert yaml.safe_load(sidecar.read_text()) == {
                    "policy": {"allow_implicit_invocation": False}
                }
            else:
                assert not sidecar.exists()
    expected = {"planning", "researching", "creating-skills"} | SELECTED_SKILLS["nstack"]
    if harness == "claude":
        expected.add("creating-agents")
    else:
        assert not (plugins_dir / "authoring-tools/skills/creating-agents").exists()
    assert selected == expected
