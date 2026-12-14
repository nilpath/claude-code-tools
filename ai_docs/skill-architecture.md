# Skill Architecture

Quick reference for skill structure. For detailed guidance, use: `/create-skill`

## Authored Sources and Generated Output

Author skills under `src/plugins/<plugin>/skills/<skill>/`. The required `SKILL.md.j2` entry point declares `targets:` and renders to `SKILL.md` in each selected harness's generated tree. Edit sources, not `dist/`; [build.py](../tools/buildkit/src/buildkit/build.py) renders the output using the [Claude](../src/harnesses/claude.yaml), [Copilot](../src/harnesses/copilot.yaml), and [Codex](../src/harnesses/codex.yaml) configurations.

Supporting files with a `.j2` suffix are rendered per harness and lose that suffix in output. If a supporting template renders to empty or whitespace-only content, the build omits it **before creating its output parent directory**. This rule does not skip non-template files (copied verbatim, with their mode preserved) or the required `SKILL.md.j2` entry point.

For example, the researching and planning `agents/openai.yaml.j2` templates render only for Codex. Their generated `agents/openai.yaml` metadata and its parent directory are absent from the Claude and Copilot skill output.

### Harness-native prose

The `prose:` map in each harness configuration supplies native wording to
templates. Use `{{ schedule }}` for the available scheduling mechanism and
`{{ schedule_hourly }}` for the hourly plan marker. The plan and its checker
consume the same marker: buildkit links each harness's value into the native
checker, which selects it using the installed manifest, not the project directory.

These strings adapt native mechanism names without adding scheduling policy
or renderer logic. Preserve the calling playbook's cadence and stopping rules.
Follow the native scheduler's instructions for schedule management.
A rendered instruction is not proof that the capability exists.

### Skill tool examples

`skill_tools([...])` returns a list of native tool entries using the existing
skill-specific translation policy. It does not emit a frontmatter key or YAML
formatting. Keep those at the call site, inside the appropriate harness branch:

```jinja
{% if harness == "claude" %}
allowed-tools: {{ skill_tools(['shell(gh *)']) | join(', ') }}
{% endif %}
```

The helper preserves the configured scope behavior and returns an empty list
when skill-approval emission is disabled, as it currently is for Copilot and
Codex. The caller must omit the field on those harnesses rather than emit an
empty approval field. Translation warnings fail rendering when emission is
enabled, so examples cannot silently lose requested entries. Unknown canonical
tools fail as they do in ordinary frontmatter.

### Harness model recommendations

Jinja templates can read `model_map`, the current harness's existing `models.map`.
For example, `model_map['small']` is either a model string or an ordered fallback
list; keep that distinction rather than treating a string as a list of characters.
This exposes configured values directly, without nearest-tier fallback. A missing
tier fails rendering under `StrictUndefined`.

Creating-skills uses the mapping for its testing guidance and checklist. Present
the configured models and fallback alternatives as suggestions, ask the user
which models to test, and wait for their choice. Do not select a fallback
automatically; availability still depends on the actual CLI/account.

## Directory Structure

```mermaid
flowchart TD
    SKILL[SKILL.md<br/>Entry Point] --> REF[references/]
    SKILL --> TEMP[templates/]
    SKILL --> WORK[workflows/]
    SKILL --> SCRIPT[scripts/]

    REF --> R1[syntax-guide.md]
    REF --> R2[common-patterns.md]

    TEMP --> T1[starter.md]
    TEMP --> T2[advanced.md]

    WORK --> W1[create.md]
    WORK --> W2[edit.md]

    SCRIPT --> S1[validate.sh]
    SCRIPT --> S2[automate.sh]
```

## Progressive Disclosure Pattern

```mermaid
flowchart LR
    subgraph "Always Loaded"
        SKILL[SKILL.md<br/>~300 lines]
    end

    subgraph "Loaded On Demand"
        REF1[reference-1.md<br/>~50 lines]
        REF2[reference-2.md<br/>~50 lines]
        WORK[workflow.md<br/>~100 lines]
    end

    SKILL -->|"See [reference]()"| REF1
    SKILL -->|"See [reference]()"| REF2
    SKILL -->|"Follow [workflow]()"| WORK
```

## Quick Reference

| Component | Purpose | Line Limit |
|-----------|---------|------------|
| SKILL.md | Entry point with quick start | ~500 |
| references/ | Syntax guides, patterns | ~50 each |
| templates/ | Copy-paste starters | varies |
| workflows/ | Step-by-step guides | ~100 each |
| scripts/ | Automation (executed, not loaded) | ~200 each |

## Naming Conventions

| Type | Pattern | Examples |
|------|---------|----------|
| Skill name | `creating-*`, `managing-*` | `creating-agents`, `git-commits` |
| References | `*-syntax.md`, `*-patterns.md` | `common-patterns.md` |
| Workflows | `create-*.md`, `edit-*.md` | `create-new.md` |
| Scripts | `validate-*.sh` | `validate-diagram.sh` |

## Explicit Invocation Configuration

The selected skills below require explicit user invocation, not automatic model selection. User commands remain enabled by configuration; disabling model invocation is not intended to disable user invocation.

| Skills | Targets | Automatic-invocation control |
|--------|---------|------------------------------|
| `creating-agents` | Claude only (`targets: [claude]`) | `disable-model-invocation: true` in rendered skill frontmatter |
| `creating-skills` | Claude, Copilot CLI, Codex | Claude/Copilot frontmatter flag; Codex skill-local policy |
| `researching`, `planning` | Claude, Copilot CLI, Codex | Claude/Copilot frontmatter flag; Codex skill-local policy |

Sources: [creating-agents](../src/plugins/authoring-tools/skills/creating-agents/SKILL.md.j2), [creating-skills](../src/plugins/authoring-tools/skills/creating-skills/SKILL.md.j2), [researching](../src/plugins/engineering-workflow/skills/researching/SKILL.md.j2), and [planning](../src/plugins/engineering-workflow/skills/planning/SKILL.md.j2).

For shared templates, emit the frontmatter flag only for Claude and Copilot:

```jinja
{% if harness in ["claude", "copilot"] %}
disable-model-invocation: true
{% endif %}
```

Both harness configurations allow this skill field. Codex does not; its equivalent control is in the skill-local `agents/openai.yaml`, authored as a supporting template:

```jinja
{% if harness == "codex" -%}
policy:
  allow_implicit_invocation: false
{% endif -%}
```

See the [researching metadata template](../src/plugins/engineering-workflow/skills/researching/agents/openai.yaml.j2) and [planning metadata template](../src/plugins/engineering-workflow/skills/planning/agents/openai.yaml.j2). This metadata configures skill invocation; it is not a standalone plugin agent.

Explicit commands are `/authoring-tools:creating-agents` and `/authoring-tools:creating-skills` on Claude. For researching/planning, use `/engineering-workflow:researching` or `/engineering-workflow:planning` on Claude, `/researching` or `/planning` on Copilot, and `$researching` or `$planning` on Codex. Researching shows the planning command at handoff and stops rather than invoking planning automatically.

Creating-skills uses `$creating-skills` on Codex and the registered command shown by `/skills` on Copilot CLI. It authors for the running client only. Personal and project destinations come from harness `prose.skill_personal_directory` and `prose.skill_project_directory`; native instructional examples use explicit Jinja branches in its native-format reference. Model testing recommendations read the exposed `model_map`. Ordinary authored skills use native files; declared repository source ownership takes precedence. The authored skill's policy is chosen independently from the manual-only authoring workflow.

**Copilot CLI caveat:** The shared Copilot output retains the flag, prioritizing automatic-invocation enforcement over known CLI manual-invocation issues. [github/copilot-cli#4438](https://github.com/github/copilot-cli/issues/4438) reports explicit requests failing with `Skill not found`; [github/copilot-cli#4637](https://github.com/github/copilot-cli/issues/4637) reports slash-command instructions loading while a separate lookup emits that error. These reports describe different runtime paths: the configuration expresses manual-only intent, but does not guarantee successful explicit invocation in every CLI version.

## See Also

- [Skill permissions](skill-permissions.md)
- [Agent Architecture](agent-architecture.md)
- [Release Workflow](release-workflow.md)
- [Official Skills Docs](https://code.claude.com/docs/en/skills)
