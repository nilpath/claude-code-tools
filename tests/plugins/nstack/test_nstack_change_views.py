import pytest

from tests.plugins.nstack.test_nstack import HARNESSES, plugin_dir


@pytest.mark.parametrize("harness", HARNESSES)
def test_change_views_have_one_owner_and_three_attach_points(harness):
    skills = plugin_dir(harness) / "skills"
    owner_path = skills / "nstack-flow" / "references" / "change-views.md"
    owner = owner_path.read_text()
    contract = (skills / "nstack-flow" / "references" / "sign-off.md").read_text()
    proportion = contract.split("## Proportionate proposals", 1)[1].split("## Execution,", 1)[0]
    template = (skills / "architect" / "references" / "rationale-template.md").read_text()
    runner = (skills / "architect" / "references" / "runner-prompt.md").read_text()
    plan = (skills / "nstack-flow" / "playbooks" / "multi-phase-plan.md").read_text()

    assert "A same-function fix gets no view." in owner
    assert proportion.index("A same-function fix needs a few lines") < proportion.index("(change-views.md)")
    for field, view in (("1. ", "boundary view"), ("2. ", "structure view"), ("3. ", "data view")):
        line = next(line for line in proportion.splitlines() if line.startswith(field))
        assert view in line, field

    for heading, view in (
        ("## Usage (caller's view)", "boundary view"),
        ("## Change map", "structure view"),
        ("## Shape", "data view"),
    ):
        section = template.split(heading, 1)[1].split("\n## ", 1)[0]
        assert view in section, heading
    assert "change-views.md" in template and "change-views.md" in runner

    skeleton = plan.split("````markdown", 1)[1]
    assert skeleton.index("## Appendix D.") < skeleton.index("## Appendix E. Change views")
    assert "(../references/change-views.md)" in skeleton.split("## Appendix E. Change views", 1)[1]

    for document in skills.rglob("*.md"):
        if document != owner_path:
            assert "| `~` | Changed. |" not in document.read_text(), document
