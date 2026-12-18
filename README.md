# nilpath-marketplace

A marketplace for my AI coding-agent extensions. Skills and agents are authored once under `src/` and built for **Claude Code**, **GitHub Copilot CLI**, and **Codex**. Inspired by [EveryInc/compound-engineering-plugin](https://github.com/EveryInc/compound-engineering-plugin).

Native Copilot use inside VS Code is not supported. Copilot CLI in a VS Code terminal is still CLI usage.

## Plugins

| Plugin | Version | Contents | Claude Code | Copilot | Codex |
| --- | --- | --- | --- | --- | --- |
| **git-tools** | 0.9.0 | 6 git/gh workflow skills | ✅ | ✅ | ✅ |
| **engineering-workflow** | 0.8.3 | research→plan→implement→review pipeline: 5 skills, 10 agents, context7 MCP | ✅ | ✅¹ | ✅¹ |
| **documentation** | 0.8.0 | writing-documentation + mermaid skills, doc-writer/doc-auditor agents | ✅ | ✅¹ | ✅¹ |
| **authoring-tools** | 0.9.0 | Native creating-skills; Claude-only creating-agents | ✅ | Source³ | Source³ |
| **nstack** | 0.5.0 | Engineering backbone adapted from pstack: coordinator with sixteen playbooks and standard-library Python helpers, 8 workflow skills plus 24 imported principles, 4 nstack-local principle adaptations, and 15 supporting skills (51 total), 3 agents, per-role models via a hook² | ✅ | ✅ | ✅ |

¹ The orchestrator skills (researching, planning, executing-plan, performing-code-review, writing-documentation) are adapted per harness: subagent dispatch, todo tracking, and user questions render in each harness's native mechanism. They degrade gracefully on Copilot/Codex (chat questions instead of structured question UI, no parallel exploration fan-out).

² nstack is independent of the other plugins. A plugin hook applies the model, and effort where supported, for each delegated role from built-in defaults or your overrides; it needs Python 3.11+, and Codex users must trust the hook once with `/hooks`. See [the nstack README](src/plugins/nstack/README.md).

³ Creating-skills now targets all three CLIs in source. Copilot and Codex installation trees and registry entries remain release-owned and will be updated by release preparation, not ordinary source changes.

Nstack includes pstack's babysitting, experiment, planning, orchestration, pause/pickup and cleanup procedures. The released orchestration, PR-watch and plan-checking helpers use Python 3.11's standard library without pip packages, Bun or Node. In source, all three run through the installed native launcher without Python or Go; the Bash worktree audit is unchanged. The [method index](src/plugins/nstack/skills/nstack-flow/SKILL.md.j2#playbooks) owns the complete inventory. Product changes still require an approved proposal or explicit scoped grant. "Going to bed" alone does not waive sign-off. Marking ready and auto-merge remain manual, and merging happens only inside Shipping after its landing gate; native runtime compliance is not proved by rendered-document tests.

Dependencies: `engineering-workflow` uses skills from `git-tools` and the doc-writer agent from `documentation` — install them together.

## Manual-only skills

Selected skills require explicit user invocation; they must not be loaded automatically by the model or another workflow. Common entry points are below; see the [nstack skill catalog](src/plugins/nstack/README.md#skills) for its full explicit-only inventory.

| Skill | Claude Code | Copilot CLI | Codex |
| --- | --- | --- | --- |
| `researching` | `/engineering-workflow:researching` | `/researching` | `$researching` |
| `planning` | `/engineering-workflow:planning` | `/planning` | `$planning` |
| `creating-skills` | `/authoring-tools:creating-skills` | Registered command in `/skills` (source³) | `$creating-skills` (source³) |
| `creating-agents` | `/authoring-tools:creating-agents` | Not distributed | Not distributed |
| `nstack-flow` | `/nstack:nstack-flow` | `/nstack:nstack-flow` (CLI) | `$nstack-flow` |
| `setup-nstack` | `/nstack:setup-nstack` | `/nstack:setup-nstack` (CLI) | `$setup-nstack` |
| `nstack-help` | `/nstack:nstack-help` | `/nstack:nstack-help` (CLI) | `$nstack-help` |
| `python-best-practices` | `/nstack:python-best-practices` | `/nstack:python-best-practices` | `$python-best-practices` |

`creating-skills` authors native skills for the running client. It preserves repository source ownership and does not support cross-client authoring. `creating-agents` remains Claude-only. Claude and Copilot express manual-only selection with `disable-model-invocation: true` in skill frontmatter; Codex uses `policy.allow_implicit_invocation: false` in each skill's `agents/openai.yaml` sidecar. Actual runtime behavior needs client verification.

The nstack Copilot commands above were observed in Copilot CLI 1.0.95, which registers plugin skills under a plugin namespace (`nstack:<skill>`). In that version, non-interactive prompt mode (`copilot -p`) passes slash text to the model without expanding the skill, so run `nstack-flow` and `setup-nstack` from an interactive session.

After the design specification is approved and committed, `researching` shows the user the planning command with the actual feature path, then stops. The user must invoke planning explicitly; researching never invokes it automatically.

**Enforcement takes priority over compatibility.** Copilot CLI retains the manual-only flag. CLI runtime support for these flagged skills is not guaranteed. Open issues [github/copilot-cli#4438](https://github.com/github/copilot-cli/issues/4438) and [github/copilot-cli#4637](https://github.com/github/copilot-cli/issues/4637) report inconsistent explicit invocation and `Skill not found` errors, including a slash-command path that can load instructions while another lookup reports failure. Do not remove the flag or switch to the Claude distribution as a workaround.

Skill approvals are separate from agent tool availability. Claude script rules retain their command scopes. Copilot skill approval emission remains disabled after local permission checks found headless and portable-path limitations. Codex strips skill tool declarations. See [skill permissions](ai_docs/skill-permissions.md) for the evidence, manual approval behavior, and rerunnable verifier.

## Install

**Claude Code:**

```bash
/plugin marketplace add nilpath/nilpath-marketplace
/plugin install git-tools          # or engineering-workflow, documentation, authoring-tools, nstack
```

**GitHub Copilot CLI:** register the marketplace and install the Copilot plugins:

```bash
copilot plugin marketplace add nilpath/nilpath-marketplace
copilot plugin install git-tools@nilpath-marketplace
copilot plugin install documentation@nilpath-marketplace
copilot plugin install engineering-workflow@nilpath-marketplace
copilot plugin install nstack@nilpath-marketplace
```

Copilot CLI uses `.github/plugin/marketplace.json`, which points to `dist/copilot/plugins/<plugin>/`. The [official CLI plugin reference](https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-plugin-reference) documents support for this registry location and Agent Plugins 1.0 manifests. The [official CLI skills guide](https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/add-skills) documents explicit `/skill-name` requests. Installation-format support does not guarantee runtime invocation of the manual-only skills; see the caveat above.

**Codex:**

```bash
codex plugin marketplace add git@github.com:nilpath/nilpath-marketplace.git
codex plugin install git-tools
```

## How it works

Everything under `dist/`, plus the three root registry files (`.claude-plugin/marketplace.json` for Claude Code, `.github/plugin/marketplace.json` for Copilot CLI, `.agents/plugins/marketplace.json` for Codex), is **generated**. Never edit it. The single source of truth is `src/`:

```text
src/
├── harnesses/                  # per-harness config: tool-name maps, model tiers, schemas
├── marketplace.yaml            # marketplace metadata + shared plugin defaults
└── plugins/<plugin>/
    ├── plugin.yaml             # name, version, description, optional MCP servers
    ├── README.md               # copied into every harness tree
    ├── skills/<name>/          # SKILL.md.j2 + references/ templates/ scripts/
    └── agents/<cat>/<name>.md.j2

dist/
├── claude/plugins/<plugin>/    # Claude plugin trees (.claude-plugin/, skills/, agents/)
├── copilot/plugins/<plugin>/   # Agent Plugins 1.0 trees (plugin.json, skills/, com.github.copilot/agents/)
└── codex/plugins/<plugin>/     # Codex plugin trees (.codex-plugin/, skills/, agents/*.toml)
```

Sources use a harness-neutral vocabulary — canonical tool names (`shell(git:*)`, `file-read`, `subagent(x)`), model tiers (`small`–`xlarge`), and reasoning levels (`minimal`–`max`) — which `tools/buildkit` translates per harness.

## Development

```bash
make install          # venv + deps + buildkit
make check            # validate sources
make test-static      # test a fresh temporary render
```

Native packaging tests also need the exact Go patch declared in
`tests/fixtures/native/runtime/go.mod`. The nstack suite builds its native helpers
with the product pin in `src/plugins/nstack/runtime/go.mod`, not the fixture's
pin. The released 0.3.0 hook and plan checker still use Python.
See [native build verification](ai_docs/release-workflow.md#verify-native-packaging)
for an isolated render and the remaining platform gates.

CI always checks the marketplace as a whole, then runs the buildkit and plugin
workflows affected by the changed paths. Plugin-specific tests live in
`tests/plugins/<plugin>/`; buildkit tests live in `tools/buildkit/tests/`.
Shared buildkit or harness changes run every suite. The `test-static` required
check aggregates their results. `make test-static` still runs everything locally;
`make test-static-no-go` excludes only compiler-dependent static tests.

**`dist/` and the root registry files are release-owned.** Ordinary PRs cannot change their content, paths, or modes. To change a skill, agent, or manifest:

1. Edit the source under `src/`.
2. Run `make test-static`. Tests inspect current sources without updating installation files.
3. Commit sources only. Release preparation updates versions and generated output together.

After merging a plugin's changes, open its release PR:

```bash
make release PLUGIN=nstack BUMP=minor
```

The command starts **Prepare release** on `main` and leaves your checkout
unchanged. Follow the link in the run summary to the GitHub App's release PR.
Review the version bump, changelog, and generated files. If you have the
Maintain or Admin repository role, approve the latest commit. Once CI passes and the
App confirms your approval, it squash-merges the PR. GitHub Actions tags the
squash commit and publishes the plugin's release. Open **Release publication**
to see whether the run is waiting, published the release, or verified an existing one.

See [ai_docs/release-workflow.md](ai_docs/release-workflow.md) for setup and recovery.
