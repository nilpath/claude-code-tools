import json
import re
from urllib.parse import unquote, urlsplit

import frontmatter
import pytest
import yaml
from jinja2 import UndefinedError

from buildkit.config import load_config
from buildkit.render import make_environment, render_file
from paths import RENDERED_ROOT, ROOT


@pytest.fixture(params=["claude", "copilot", "codex"])
def native_skill(request):
    harness = request.param
    directory = (
        RENDERED_ROOT / "dist" / harness / "plugins"
        / "authoring-tools" / "skills" / "creating-skills"
    )
    return harness, directory.resolve()


def prose_and_examples(text):
    prose, examples = [], []
    fence = None
    example = []
    for line in text.splitlines():
        marker = re.match(r"^\s*(`{3,}|~{3,})(.*)$", line)
        if fence is None:
            if marker:
                fence = marker[1]
                example = []
            else:
                prose.append(line)
        elif (
            marker and not marker[2].strip()
            and marker[1][0] == fence[0] and len(marker[1]) >= len(fence)
        ):
            examples.append("\n".join(example))
            fence = None
        else:
            example.append(line)
    assert fence is None, "Unclosed documentation example"
    return "\n".join(prose), examples


def test_authoring_plugin_distribution(native_skill):
    harness, directory = native_skill
    registry_path = {
        "claude": ".claude-plugin/marketplace.json",
        "copilot": ".github/plugin/marketplace.json",
        "codex": ".agents/plugins/marketplace.json",
    }[harness]
    registry = json.loads((RENDERED_ROOT / registry_path).read_text())
    plugin = next(p for p in registry["plugins"] if p["name"] == "authoring-tools")
    assert plugin["source"] == {
        "claude": "./dist/claude/plugins/authoring-tools",
        "copilot": "dist/copilot/plugins/authoring-tools",
        "codex": {"source": "local", "path": "./dist/codex/plugins/authoring-tools"},
    }[harness]
    assert (directory / "SKILL.md").is_file()
    assert (directory.parent / "creating-agents").exists() == (harness == "claude")
    assert not list(directory.rglob("*.j2"))


def test_native_paths_and_invocation_controls(native_skill):
    harness, directory = native_skill
    text = (directory / "references/native-format.md").read_text()
    personal, project = {
        "claude": ("~/.claude/skills", ".claude/skills"),
        "copilot": ("~/.copilot/skills", ".github/skills"),
        "codex": ("~/.agents/skills", ".agents/skills"),
    }[harness]
    assert f"| Personal | `{personal}/<skill-name>/SKILL.md` | You, across all projects |" in text
    assert f"| Project | `{project}/<skill-name>/SKILL.md` | This project only |" in text
    assert ("| Enterprise |" in text) == (harness == "claude")
    executable = (directory / "references/executable-code.md").read_text()
    assert f"python {personal}/skill-name/scripts/analyze.py input.har" in executable
    add_reference = (directory / "workflows/add-reference.md").read_text()
    assert f"ls {personal}/\n" in add_reference
    assert f"cat {personal}/{{skill-name}}/SKILL.md" in add_reference
    assert f"ls {personal}/{{skill-name}}/references/ 2>/dev/null" in add_reference
    add_script = (directory / "workflows/add-script.md").read_text()
    assert f"mkdir -p {personal}/{{skill-name}}/scripts" in add_script
    assert f"chmod +x {personal}/{{skill-name}}/scripts/{{script-name}}.sh" in add_script
    add_template = (directory / "workflows/add-template.md").read_text()
    assert f"mkdir -p {personal}/{{skill-name}}/templates" in add_template
    assert "`{{PLACEHOLDER}}` syntax for variable content" in add_template
    add_workflow = (directory / "workflows/add-workflow.md").read_text()
    assert f"ls {personal}/\n" in add_workflow
    assert f"cat {personal}/{{skill-name}}/SKILL.md" in add_workflow
    assert f"ls {personal}/{{skill-name}}/workflows/ 2>/dev/null" in add_workflow
    if harness != "claude":
        assert "AskUserQuestion" not in add_workflow
    audit_skill = (directory / "workflows/audit-skill.md").read_text()
    assert f"ls {personal}/\n" in audit_skill
    assert f"cat {personal}/{{skill-name}}/SKILL.md" in audit_skill
    assert f"ls {personal}/{{skill-name}}/\n" in audit_skill
    for folder in ("workflows", "references"):
        assert f"ls {personal}/{{skill-name}}/{folder}/ 2>/dev/null" in audit_skill
    if harness != "claude":
        assert "AskUserQuestion" not in audit_skill
        assert ".claude/commands/" not in audit_skill
    expertise = (directory / "workflows/create-domain-expertise-skill.md").read_text()
    assert f"Domain expertise skills go in: {personal}/expertise/{{domain-name}}/" in expertise
    assert f"Location: {personal}/expertise/{{suggested-name}}/" in expertise
    for suffix in ("", "/workflows", "/references"):
        assert f"mkdir -p {personal}/expertise/{{domain-name}}{suffix}\n" in expertise
    assert f"ls -R {personal}/expertise/{{domain-name}}" in expertise
    assert f"- [ ] Located in {personal}/expertise/{{domain-name}}/" in expertise
    assert f"Update `{personal}/create-plans/SKILL.md` to reference this new domain:" in expertise
    upgrade = (directory / "workflows/upgrade-to-router.md").read_text()
    assert f"ls {personal}/\n" in upgrade
    assert f"cat {personal}/{{skill-name}}/SKILL.md" in upgrade
    assert f"ls {personal}/{{skill-name}}/\n" in upgrade
    for folder in ("workflows", "references"):
        assert f"mkdir -p {personal}/{{skill-name}}/{folder}" in upgrade
    verification = (directory / "workflows/verify-skill.md").read_text()
    assert f"ls {personal}/\n" in verification
    assert f"cat {personal}/{{skill-name}}/SKILL.md" in verification
    for folder in ("workflows", "references"):
        assert f"cat {personal}/{{skill-name}}/{folder}/*.md 2>/dev/null" in verification
    structure = (directory / "references/skill-structure.md").read_text()
    policy_check = (
        "`allow_implicit_invocation: false` set under `policy` in skill-local `agents/openai.yaml`"
        if harness == "codex" else "`disable-model-invocation: true` set"
    )
    assert f"- [ ] {policy_check} if skill has side effects" in structure
    assert f"- [ ] {policy_check} if skill has side effects (deploy, commit, send)" in audit_skill
    create_new = (directory / "workflows/create-new-skill.md").read_text()
    assert f"- [ ] {policy_check} if skill has side effects" in create_new
    for suffix in ("", "/workflows", "/references", "/templates", "/scripts"):
        assert f"mkdir -p {personal}/{{skill-name}}{suffix}\n" in create_new
    if harness == "claude":
        assert "**Background-only** (`user-invocable: false`)" in create_new
    else:
        assert "does not prescribe a model-only recipe" in create_new
        assert "`user-invocable: false`" not in create_new
        assert ".claude/commands/" not in create_new
    _, examples = prose_and_examples(text)
    skills = {
        skill.metadata["name"]: skill
        for example in examples if example.startswith("---\n")
        for skill in [frontmatter.loads(example)]
    }
    expected_skills = {"my-skill", "migrate-component", "fix-issue"}
    if harness == "claude":
        expected_skills.update({"deep-research", "commit"})
        assert skills["deep-research"].metadata["context"] == "fork"
        assert skills["deep-research"].metadata["agent"] == "Explore"
        assert skills["commit"].metadata["allowed-tools"] == (
            "Bash(git add *) Bash(git commit *) Bash(git status *)"
        )
        assert skills["commit"].metadata["disable-model-invocation"] is True
    assert set(skills) == expected_skills
    assert skills["my-skill"].metadata == {
        "name": "my-skill",
        "description": "What it does and when to use it",
    }
    assert skills["migrate-component"].metadata.get("arguments") == (
        ["component", "from", "to"] if harness == "claude" else None
    )
    assert "Preserve all existing behavior and tests." in skills["migrate-component"].content
    assert "5. Create a commit" in skills["fix-issue"].content
    assert skills["fix-issue"].metadata.get("disable-model-invocation") == (
        True if harness != "codex" else None
    )
    assert skills["fix-issue"].metadata.get("argument-hint") == (
        "[issue-number]" if harness == "claude" else None
    )
    if harness == "codex":
        assert "| `policy.allow_implicit_invocation: false` | Yes | No |" in text
        assert "under `policy` in skill-local `agents/openai.yaml`" in text
        assert [yaml.safe_load(e) for e in examples if e.startswith("policy:")] == [
            {"policy": {"allow_implicit_invocation": False}}
        ]
    else:
        assert "| `disable-model-invocation: true` | Yes | No |" in text
        assert "policy:\n" not in text
    for example in examples:
        if harness != "claude":
            assert "allowed-tools:" not in example
            assert "$ARGUMENTS" not in example
            assert "context: fork" not in example
            assert "agent:" not in example


def test_templates_keep_minimal_metadata(native_skill):
    _, directory = native_skill
    for name in ("simple-skill.md", "router-skill.md"):
        template = frontmatter.load(str(directory / "templates" / name))
        assert set(template.metadata) == {"name", "description"}
        assert template.metadata["name"] == "skill-name"
        assert "## " in template.content


def test_executable_code_keeps_native_mcp_examples(native_skill):
    harness, directory = native_skill
    text = (directory / "references/executable-code.md").read_text()
    section = text.split("<mcp_tool_references>", 1)[1].split("</mcp_tool_references>", 1)[0]
    assert "<format>" in section and "</format>" in section
    assert "<examples>" in section and "</examples>" in section
    assert "bigquery_schema" in section and "create_issue" in section
    assert {
        "claude": "mcp__BigQuery__bigquery_schema",
        "copilot": "full server-qualified identifier shown in Copilot CLI's available tool catalog",
        "codex": "advertised tool namespace and callable name",
    }[harness] in section
    if harness != "claude":
        assert "mcp__BigQuery__bigquery_schema" not in section


def test_domain_research_keeps_native_context7_example(native_skill):
    harness, directory = native_skill
    text = (directory / "workflows/create-domain-expertise-skill.md").read_text()
    section = text.split("### Documentation Sources", 1)[1].split("Focus on official docs", 1)[0]
    assert "Use Context7 MCP when available:" in section
    assert 'resolve-library-id: {libraryName: "{library-name}", query: "{documentation-question}"}' in section
    assert 'query-docs: {libraryId: "{selected-library-id}", query: "{documentation-question}"}' in section
    if harness == "claude":
        assert "mcp__context7__resolve-library-id" in section
        assert "mcp__context7__query-docs" in section
    else:
        assert "mcp__context7__" not in section
        assert {
            "copilot": "full server-qualified identifiers",
            "codex": "advertised namespace and callable name",
        }[harness] in section


def test_verification_keeps_native_context7_recipes(native_skill):
    harness, directory = native_skill
    text = (directory / "workflows/verify-skill.md").read_text()
    _, examples = prose_and_examples(text)
    recipes = [example for example in examples if "resolve-library-id:" in example]
    assert len(recipes) == 3
    for recipe, (library, topic) in zip(recipes, (
        ("service-name", "relevant-topic"),
        ("framework-name", "specific-api"),
        ("library-name", "specific-feature"),
    )):
        assert f'resolve-library-id: {{libraryName: "{{{library}}}", query: "{{{topic}}}"}}' in recipe
        assert f'query-docs: {{libraryId: "{{selected-library-id}}", query: "{{{topic}}}"}}' in recipe
        assert ("mcp__context7__" in recipe) == (harness == "claude")
    assert "get-library-docs" not in text


def test_common_patterns_keep_native_inline_examples(native_skill):
    harness, directory = native_skill
    text = (directory / "references/common-patterns.md").read_text()
    _, examples = prose_and_examples(text)
    skills = {
        skill.metadata["name"]: skill
        for example in examples if example.startswith("---\n")
        for skill in [frontmatter.loads(example)]
    }
    assert set(skills) == {
        "pr-summary", "deploy", "api-conventions", "fix-issue", "migrate-component",
    }
    assert "allowed-tools:" not in text
    assert "!`" not in text
    for name in ("deploy", "fix-issue"):
        assert skills[name].metadata.get("disable-model-invocation") == (
            True if harness != "codex" else None
        )
    sidecars = [yaml.safe_load(e) for e in examples if e.startswith("policy:")]
    assert sidecars == (
        [{"policy": {"allow_implicit_invocation": False}}] * 2
        if harness == "codex" else []
    )
    if harness == "claude":
        assert skills["pr-summary"].metadata["context"] == "fork"
        assert skills["api-conventions"].metadata["user-invocable"] is False
        assert skills["migrate-component"].metadata["arguments"] == ["component", "from", "to"]
        assert "$ARGUMENTS" in skills["fix-issue"].content
        assert "! `gh pr diff`" in skills["pr-summary"].content
    else:
        assert all(
            set(skill.metadata) <= {"name", "description", "disable-model-invocation"}
            for skill in skills.values()
        )
        assert "! `" not in text and "$ARGUMENTS" not in text and "$component" not in text
        assert "Ask for the issue number if it is missing." in skills["fix-issue"].content
        assert "Ask for any missing inputs" in skills["migrate-component"].content
        assert "does not prescribe a model-only recipe" in text


def test_authoring_guidance_uses_native_harness_names(native_skill):
    harness, directory = native_skill
    expected = {
        "claude": "Claude Code",
        "copilot": "GitHub Copilot CLI",
        "codex": "Codex",
    }[harness]
    for relative in (
        "SKILL.md", "workflows/create-new-skill.md", "templates/simple-skill.md",
        "references/api-security.md", "references/be-clear-and-direct.md",
        "references/best-practices.md", "references/common-patterns.md",
        "references/core-principles.md", "references/executable-code.md",
        "references/recommended-structure.md", "references/skill-structure.md",
        "references/using-scripts.md", "references/using-templates.md",
        "references/workflows-and-validation.md",
    ):
        text = (directory / relative).read_text()
        assert expected in text, relative
        assert "{{ harness_name }}" not in text, relative
        assert not re.search(r"\bthe assistant\b", text, re.I), relative

    principles = (directory / "references/core-principles.md").read_text()
    rationale = principles.split("**Why not XML?**", 1)[1].split("**Common body sections**", 1)[0]
    assert f"Standard markdown is readable by humans and {expected} alike." in rationale
    assert "official Claude Code spec" not in rationale

    feedback = (directory / "references/be-clear-and-direct.md").read_text()
    assert feedback.count("{{FEEDBACK_DATA}}") == 2
    templates = (directory / "references/using-templates.md").read_text()
    for placeholder in (
        "{{placeholder}}", "{{PROJECT_NAME}}",
        "{{1-2 sentence summary of what this plan covers}}", "{{What's included}}",
    ):
        assert placeholder in templates


def test_model_testing_recommendations_follow_native_map(native_skill):
    harness, directory = native_skill
    selections = {
        "claude": ("`haiku`", "`sonnet`", "`opus`"),
        "copilot": (
            "`claude-haiku-4-5`", "`claude-sonnet-5`",
            "`claude-opus-5-5` -> `claude-sonnet-5`",
        ),
        "codex": ("`gpt-5.1-codex-mini`", "`gpt-5.1-codex`", "`gpt-5.1-codex`"),
    }[harness]
    for relative in (
        "SKILL.md", "references/best-practices.md",
        "references/core-principles.md", "references/iteration-and-testing.md",
    ):
        text = (directory / relative).read_text()
        for tier, selection in zip(("small", "medium", "large"), selections):
            assert f"**{tier.title()} model** ({selection})" in text
    text = (directory / "references/best-practices.md").read_text()
    assert re.findall(r"^- \[ \] Tested with (small|medium|large) model: (.+)$", text, re.M) == list(
        zip(("small", "medium", "large"), selections)
    )
    assert "ask which models the user wants to test with" in text
    assert "Wait for the user's choice before testing; do not select a fallback automatically." in text
    assert load_config(ROOT).harnesses[harness].prose["ask_user"] in text
    assert "use the first available model" not in text


def test_model_testing_recommendations_reflect_remapping():
    cfg = load_config(ROOT)
    harness = cfg.harnesses["copilot"]
    harness.raw["models"]["map"] = {
        "small": "custom-small",
        "medium": ["custom-first", "custom-fallback"],
        "large": "custom-small",
    }
    sources = [
        ROOT / "src/plugins/authoring-tools/skills/creating-skills"
        / f"references/{name}.md.j2"
        for name in ("best-practices", "core-principles", "iteration-and-testing")
    ]
    sources.append(ROOT / "src/plugins/authoring-tools/skills/creating-skills/SKILL.md.j2")
    for source in sources:
        text = render_file(make_environment(), source, harness, cfg)
        assert "**Small model** (`custom-small`)" in text
        assert "**Medium model** (`custom-first` -> `custom-fallback`)" in text
        assert "**Large model** (`custom-small`)" in text
        assert "claude-opus" not in text
        if source.name == "best-practices.md.j2":
            assert "- [ ] Tested with small model: `custom-small`" in text
            assert "- [ ] Tested with medium model: `custom-first` -> `custom-fallback`" in text
            assert "- [ ] Tested with large model: `custom-small`" in text

    del harness.model_map["medium"]
    for source in sources:
        with pytest.raises(UndefinedError, match="medium"):
            render_file(make_environment(), source, harness, cfg)


def test_advanced_examples_follow_skill_tool_translation():
    cfg = load_config(ROOT)
    harness = cfg.harnesses["claude"]
    harness.raw["tools"]["map"]["shell"] = "Command"
    source = (
        ROOT / "src/plugins/authoring-tools/skills/creating-skills"
        / "references/invocation-and-arguments.md.j2"
    )
    text = render_file(make_environment(), source, harness, cfg)
    assert re.findall(r"^allowed-tools: (.+)$", text, re.M) == [
        "Command(./scripts/deploy.sh *)", "Command(python *)", "Command(gh *)",
    ]


def test_workflow_routing_and_local_links(native_skill):
    harness, directory = native_skill
    entry, _ = prose_and_examples((directory / "SKILL.md").read_text())
    expected = {
        "create-new-skill", "create-domain-expertise-skill", "get-guidance",
        "audit-skill", "verify-skill", "upgrade-to-router", "add-workflow",
        "add-reference", "add-script", "add-template",
    }
    assert {p.stem for p in (directory / "workflows").glob("*.md")} == expected
    assert set(re.findall(r"\]\(workflows/([\w-]+)\.md\)", entry)) == expected
    references = {"native-format.md", "best-practices.md"}
    if harness == "claude":
        references.add("invocation-and-arguments.md")
    assert set(re.findall(r"\]\(references/([\w-]+\.md)\)", entry)) == references
    for path in [directory / "SKILL.md", *directory.glob("workflows/*.md"), *directory.glob("references/*.md")]:
        prose, _ = prose_and_examples(path.read_text())
        if path.parent.name == "workflows":
            for heading in ("Required Reading", "Process", "Success Criteria"):
                tag = heading.lower().replace(" ", "_")
                assert (
                    re.search(rf"^## {heading}$", prose, re.M)
                    or f"<{tag}>" in prose and f"</{tag}>" in prose
                ), (path, heading)
            assert not re.search(r"(?<!\.\./)references/[\w-]+\.md", prose), path
        for link in re.findall(r"\[[^\]]+\]\(([^)]+)\)", prose):
            parsed = urlsplit(link)
            if parsed.scheme or parsed.netloc:
                continue
            target = (path.parent / unquote(parsed.path)).resolve() if parsed.path else path
            assert target.is_relative_to(directory), (path, link)
            assert target.is_file(), (path, link)
            if parsed.fragment:
                target_prose, _ = prose_and_examples(target.read_text())
                headings = re.findall(r"^#{1,6}\s+(.+)$", target_prose, re.M)
                anchors = {
                    re.sub(r"[^\w -]", "", heading).lower().replace(" ", "-")
                    for heading in headings
                }
                assert parsed.fragment in anchors, (path, link)


def test_native_guidance_and_claude_preservation(native_skill):
    harness, directory = native_skill
    entry = (directory / "SKILL.md").read_text()
    guide = (directory / "references/native-format.md").read_text()
    advanced = directory / "references/invocation-and-arguments.md"
    assert advanced.exists() == (harness == "claude")
    assert ("references/invocation-and-arguments.md" in entry) == (harness == "claude")
    assert not (directory / "references/official-spec.md").exists()
    if harness == "claude":
        assert "/authoring-tools:creating-skills" in guide
        assert "| `user-invocable: false` | No | Yes | Always loaded |" in guide
        assert "allowed-tools: Bash(git add *) Bash(git commit *) Bash(git status *)" in guide
        advanced_text = advanced.read_text()
        for feature in ("$ARGUMENTS[N]", "arguments: [component, from, to]", "context: fork", "${CLAUDE_SKILL_DIR}"):
            assert feature in advanced_text
        assert "!`" not in advanced_text
        assert "\n```!\n" not in advanced_text
        assert "<code>!&#96;git status&#96;</code>" in advanced_text
    elif harness == "copilot":
        assert "Emit no `allowed-tools`, tool lists, or blanket shell approvals" in guide
        assert "Use `/skills`" in guide
        assert "`/creating-skills`" not in entry
    else:
        assert "Emit no tool approval list" in guide
        assert "$creating-skills" in guide


def test_xml_sections_and_examples_are_preserved(native_skill):
    _, directory = native_skill
    sections = {
        "references/be-clear-and-direct.md": ("golden_rule", "guidelines", "practical_examples"),
        "references/workflows-and-validation.md": ("complex_workflows", "feedback_loops", "error_recovery"),
        "references/executable-code.md": ("when_to_use_scripts", "utility_scripts_pattern", "mcp_tool_references"),
        "references/using-scripts.md": ("purpose", "workflow_integration"),
        "references/using-templates.md": ("purpose", "template_example", "workflow_integration"),
        "references/iteration-and-testing.md": ("evaluation_driven_development", "model_testing", "testing_discovery"),
    }
    for workflow in (
        "add-reference", "add-script", "add-template", "add-workflow",
        "create-domain-expertise-skill", "get-guidance", "upgrade-to-router", "verify-skill",
    ):
        sections[f"workflows/{workflow}.md"] = ("required_reading", "process", "success_criteria")
    for relative, expected in sections.items():
        prose, examples = prose_and_examples((directory / relative).read_text())
        for tag in expected:
            assert f"<{tag}>" in prose and f"</{tag}>" in prose, (relative, tag)
        for block in (prose, *examples):
            stack = []
            for closing, tag in re.findall(
                r"^<(/?)([a-z][\w-]*)(?: [^<>\n]*)?>$", block, re.M,
            ):
                if closing:
                    assert stack and stack.pop() == tag, (relative, tag)
                else:
                    stack.append(tag)
            assert not stack, (relative, stack)


def test_markdown_rule_has_no_authoring_tools_exemption(native_skill):
    _, directory = native_skill
    entry = (directory / "SKILL.md").read_text()
    assert "Use YAML frontmatter + markdown body. **No XML tags** - use standard markdown headings." in entry
    iteration = (directory / "references/iteration-and-testing.md").read_text()
    assert "Use Markdown headings only, with no XML section tags" in iteration
    assert "Markdown headings or XML" not in iteration
    structure = (directory / "references/skill-structure.md").read_text()
    assert "The body is standard markdown. Use headings to organize content — no XML tags." in structure
    assert "- [ ] Body uses markdown headings — no XML tags" in structure
    create_new = (directory / "workflows/create-new-skill.md").read_text()
    assert "**Body format:** Standard markdown headings only. No XML tags." in create_new
    assert "- [ ] Body uses markdown headings — no XML tags" in create_new
    audit = (directory / "workflows/audit-skill.md").read_text()
    assert "Body uses standard markdown headings — no XML tags (`<objective>`, `<quick_start>`, etc.)" in audit
    assert "**XML tags in body** — Using `<objective>`, `<quick_start>`, `<process>`, etc. instead of markdown headings" in audit
    principles = (directory / "references/core-principles.md").read_text()
    assert "Skills use **standard markdown headings** for body structure. No XML tags." in principles
    for path in directory.rglob("*.md"):
        assert not re.search(r"\bexempt\b|existing authoring-tools", path.read_text(), re.I), path


def test_teaching_examples_do_not_leak_into_document_outlines(native_skill):
    _, directory = native_skill
    prose, examples = prose_and_examples((directory / "references/be-clear-and-direct.md").read_text())
    commits = [example for example in examples if "feat(auth)" in example]
    assert len(commits) == 1
    assert "fix(reports)" in commits[0]
    assert '<example number="1">' in commits[0] and '<example number="2">' in commits[0]
    assert "fix(reports)" not in prose
    prose, examples = prose_and_examples((directory / "references/workflows-and-validation.md").read_text())
    pdf = next(example for example in examples if "Task Progress:" in example)
    assert all(f"<step_{n}>" in pdf and f"</step_{n}>" in pdf for n in range(1, 6))
    assert "Task Progress:" not in prose
    for name in ("common-patterns", "best-practices"):
        prose, examples = prose_and_examples((directory / f"references/{name}.md").read_text())
        commits = [example for example in examples if "feat(auth)" in example]
        assert len(commits) == 1
        assert "fix(reports)" in commits[0]
        assert "feat(auth)" not in prose and "fix(reports)" not in prose
        checklist = next(example for example in examples if "Copy this checklist" in example)
        assert "- [ ] Step 5:" in checklist
        assert "**Step 1:" in checklist
        assert "- [ ] Step 5:" not in prose


def test_workflow_templates_use_file_relative_reference_links(native_skill):
    _, directory = native_skill
    for relative in (
        "workflows/create-new-skill.md", "workflows/add-workflow.md",
        "workflows/create-domain-expertise-skill.md", "references/recommended-structure.md",
    ):
        _, examples = prose_and_examples((directory / relative).read_text())
        workflow = next(example for example in examples if "# Workflow:" in example)
        links = re.findall(r"\]\((\.\./references/[^)]+\.md)\)", workflow)
        assert links, relative
        assert not re.search(r"^\d+\. references/", workflow, re.M), relative


def test_api_security_preserves_authored_helper_examples(native_skill):
    harness, directory = native_skill
    text = (directory / "references/api-security.md").read_text()
    prose, examples = prose_and_examples(text)
    paths = load_config(ROOT).harnesses[harness].prose
    helper_directory = paths["secure_api_helper_directory"]
    credentials_file = paths["secure_api_credentials_file"]
    assert "API_HELPER_DIR" not in text and "API_ENV_FILE" not in text
    assert "{{" not in text
    assert "Reuse existing custom locations instead of moving helpers or credentials" in prose
    assert "scripts to author or reuse, not supplied by an AI client or this plugin" in prose
    profile = next(example for example in examples if "## Profile Selection Workflow" in example)
    for operation in (
        '/profile-state" get yourservice',
        '/list-profiles" yourservice',
        '/profile-state" set yourservice',
        '/secure-api.sh" yourservice:<profile> list-items',
    ):
        assert f'"{helper_directory}{operation}' in profile
    assert f'>> "{credentials_file}"' in text
    assert f'source "{credentials_file}"' in text
    for other in {"claude", "copilot", "codex"} - {harness}:
        assert f"/.{other}/" not in text
    assert "Profile Selection Workflow" not in prose
    for request in (
        "curl -s -G", "Content-Type: application/json",
        '-F "field1=value1"', '-F "field2=value2"',
    ):
        assert any(request in example for example in examples)


def test_api_security_examples_follow_custom_prose_paths(native_skill):
    harness_id, _ = native_skill
    cfg = load_config(ROOT)
    harness = cfg.harnesses[harness_id]
    defaults = (
        harness.prose["secure_api_helper_directory"],
        harness.prose["secure_api_credentials_file"],
    )
    harness.prose.update(
        secure_api_helper_directory="/existing API helpers",
        secure_api_credentials_file="/existing credentials/service.env",
    )
    source = (
        ROOT / "src/plugins/authoring-tools/skills/creating-skills"
        / "references/api-security.md.j2"
    )
    text = render_file(make_environment(), source, harness, cfg)
    assert not any(path in text for path in defaults)
    for helper in ("secure-api.sh", "profile-state", "list-profiles"):
        assert f'"/existing API helpers/{helper}"' in text
    assert '>> "/existing credentials/service.env"' in text
    assert 'source "/existing credentials/service.env"' in text


def test_shared_recipes_do_not_prescribe_foreign_or_broken_dependencies(native_skill):
    harness, directory = native_skill
    for path in directory.rglob("*.md"):
        text = frontmatter.load(str(path)).content if path.name == "SKILL.md" else path.read_text()
        assert "use-xml-tags.md" not in text, path
        if path.name != "create-domain-expertise-skill.md":
            assert "skills/create-plans" not in text, path
        assert "No `#`, `##`, or `###` headings" not in text, path
        if path.name not in {"native-format.md", "invocation-and-arguments.md"}:
            if path.name not in {
                "api-security.md", "executable-code.md", "add-reference.md",
                "add-script.md", "add-template.md", "add-workflow.md", "audit-skill.md",
                "create-domain-expertise-skill.md", "create-new-skill.md",
                "upgrade-to-router.md", "verify-skill.md", "SKILL.md",
            }:
                assert not re.search(r"(?:~/)?\.(?:claude|github|copilot|agents|codex)/", text), path
            assert "allowed-tools:" not in text, path
            if path.name not in {
                "common-patterns.md", "skill-structure.md", "audit-skill.md", "create-new-skill.md",
                "SKILL.md",
            } or harness == "codex":
                assert "disable-model-invocation:" not in text, path
            if path.name != "common-patterns.md" or harness != "claude":
                assert "$ARGUMENTS" not in text, path
    verification = (directory / "workflows/verify-skill.md").read_text()
    if harness != "claude":
        assert not re.search(r"WebSearch|WebFetch", verification)
