"""Generated nstack inventory and instruction wiring, not runtime model obedience."""

from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import frontmatter
import pytest
import yaml

from paths import ROOT, RENDERED_ROOT
from .native_preview import native_plugin_dir

HARNESSES = ("claude", "copilot", "codex")
VERSION = yaml.safe_load((ROOT / "src" / "plugins" / "nstack" / "plugin.yaml").read_text())["version"]
SKILLS = {
    "architect",
    "benchmark-checklist",
    "candidate-graft",
    "control-cli",
    "control-ui",
    "create-verification-skill",
    "deslop",
    "figure-it-out",
    "how",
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
    "review-panel",
    "setup-nstack",
    "show-me-your-work",
    "swarm",
    "tdd",
    "technical-writing",
    "typescript-best-practices",
    "unslop",
    "why",
}
AGENT_FILES = {
    "claude": ("agents/implementation/nstack-agent.md", "agents/implementation/nstack-reader.md", "agents/review/comment-sicko.md"),
    "copilot": (
        "com.github.copilot/agents/nstack-agent.agent.md",
        "com.github.copilot/agents/nstack-reader.agent.md",
        "com.github.copilot/agents/comment-sicko.agent.md",
    ),
    "codex": ("agents/nstack-agent.toml", "agents/nstack-reader.toml", "agents/comment-sicko.toml"),
}
HOOK_FILES = {
    "claude": "hooks/hooks.json",
    "copilot": "com.github.copilot/hooks/hooks.json",
    "codex": "hooks/hooks.json",
}
HOOK_DIRS = {"claude": "hooks", "copilot": "com.github.copilot/hooks", "codex": "hooks"}


def hook_command(harness: str, command: str) -> str:
    result = f'"$CLAUDE_PLUGIN_ROOT/bin/nstack" config {command}'
    return result if command == "post-tool-failure" else result + " || true"
MANIFESTS = {
    "claude": ".claude-plugin/plugin.json",
    "copilot": "plugin.json",
    "codex": ".codex-plugin/plugin.json",
}
SKILL_ROLES = {
    "how": {"how-explorer", "how-explainer"},
    "why": {"why-investigator", "why-synthesizer"},
    "swarm": {"swarm-worker"},
    "candidate-graft": {"candidate-graft-runner", "candidate-graft-judge"},
    "architect": {"architect-runner"},
    "review-panel": {"review-panel-reviewer"},
    "nstack-flow": {"implementer", "implementer-hard", "judgment"},
    "maintain-verification-skill": {"how-explorer"},
}
LINK_RE = re.compile(r"\]\(([^)#\s]+)(?:#[^)]*)?\)")
def routed_playbooks(text: str) -> list[str]:
    section = text.split("## Playbooks\n", 1)[1]
    return re.findall(r"^- \[[^]]+\]\(playbooks/([a-z-]+\.md)\)", section, re.M)


def plugin_dir(harness: str) -> Path:
    return RENDERED_ROOT / "dist" / harness / "plugins" / "nstack"


@pytest.mark.parametrize("harness", HARNESSES)
def test_inventory(harness):
    root = plugin_dir(harness)
    skills = {p.parent.name for p in (root / "skills").glob("*/SKILL.md")}
    assert skills == SKILLS
    for agent in AGENT_FILES[harness]:
        assert (root / agent).is_file()
    coordinator = root / "skills" / "nstack-flow"
    routes = routed_playbooks((coordinator / "SKILL.md").read_text())
    assert len(routes) == 16 and len(routes) == len(set(routes))
    assert {p.name for p in (coordinator / "playbooks").iterdir()} == set(routes)
    source = ROOT / "src" / "plugins" / "nstack" / "skills" / "nstack-flow"
    authored = {p.name.removesuffix(".j2") for p in (source / "playbooks").iterdir()}
    assert authored == set(routes)
    assert routes == routed_playbooks((source / "SKILL.md.j2").read_text())
    assert (root / "README.md").is_file()


@pytest.mark.parametrize("harness", HARNESSES)
def test_manifest_version(harness):
    manifest = json.loads((plugin_dir(harness) / MANIFESTS[harness]).read_text())
    assert manifest["version"] == VERSION


def test_codex_manifest_lists_the_agents():
    manifest = json.loads((plugin_dir("codex") / MANIFESTS["codex"]).read_text())
    assert manifest["components"]["agents"] == ["agents/comment-sicko.toml", "agents/nstack-agent.toml", "agents/nstack-reader.toml"]
    writer, reader = (tomllib.loads((plugin_dir("codex") / f).read_text()) for f in AGENT_FILES["codex"][:2])
    assert (writer["name"], reader["name"]) == ("nstack-agent", "nstack-reader")
    assert "model" not in writer and "model" not in reader
    assert "model_reasoning_effort" not in writer and "model_reasoning_effort" not in reader
    assert reader["sandbox_mode"] == "read-only" and "sandbox_mode" not in writer


@pytest.mark.parametrize("harness", HARNESSES)
def test_hooks_run_the_script_at_launch_and_session_start(harness):
    hooks = json.loads((plugin_dir(harness) / HOOK_FILES[harness]).read_text())["hooks"]
    if harness == "copilot":
        (launch,) = hooks["preToolUse"]
        (start,) = hooks["sessionStart"]
        assert (launch["matcher"], launch["bash"]) == ("task", hook_command(harness, "hook"))
        assert start["bash"] == hook_command(harness, "session-start")
    else:
        (group,) = hooks["PreToolUse"]
        assert group["matcher"] == ("Agent" if harness == "claude" else "spawn_agent")
        assert group["hooks"][0]["command"] == hook_command(harness, "hook")
        assert hooks["SessionStart"][0]["hooks"][0]["command"] == hook_command(harness, "session-start")
        assert "postToolUseFailure" not in hooks and "PostToolUseFailure" not in hooks


@pytest.mark.parametrize("harness, entrypoint", [
    *[(harness, entrypoint) for harness in HARNESSES for entrypoint in ("hook", "session-start")],
    ("copilot", "post-tool-failure"),
])
@pytest.mark.parametrize("shell", ["sh", "bash"])
def test_hooks_call_only_the_installed_command_and_preserve_failure_policy(tmp_path, harness, entrypoint, shell):
    hooks = json.loads((plugin_dir(harness) / HOOK_FILES[harness]).read_text())["hooks"]
    if harness == "copilot":
        event = {"hook": "preToolUse", "session-start": "sessionStart", "post-tool-failure": "postToolUseFailure"}[entrypoint]
        command = hooks[event][0]["bash"]
    else:
        event = "PreToolUse" if entrypoint == "hook" else "SessionStart"
        command = hooks[event][0]["hooks"][0]["command"]
    root = tmp_path / "plugin with spaces"
    stub = root / "bin/nstack"
    stub.parent.mkdir(parents=True)
    stub.write_text("#!/bin/sh\nprintf '%s\\n' \"$@\"\nIFS= read -r payload\nprintf '%s\\n' \"$payload\"\nexit 23\n")
    stub.chmod(0o755)
    proc = subprocess.run(
        [shutil.which(shell), "-c", command], text=True, capture_output=True,
        input="hook payload\n",
        env={"PATH": str(tmp_path / "no tools"), "CLAUDE_PLUGIN_ROOT": str(root), "HOME": str(tmp_path)},
    )
    assert proc.stdout.splitlines() == ["config", entrypoint, "hook payload"]
    assert proc.returncode == (23 if entrypoint == "post-tool-failure" else 0)
    assert proc.stderr == ""


@pytest.mark.native_compiler
def test_rendered_copilot_failure_command_delivers_json_and_preserves_errors(tmp_path):
    root = tmp_path / "plugin with spaces"
    shutil.copytree(native_plugin_dir("copilot"), root)
    hooks = json.loads((root / HOOK_FILES["copilot"]).read_text())["hooks"]
    (registration,) = hooks["postToolUseFailure"]
    command = registration["bash"]
    assert registration == {
        "type": "command",
        "bash": hook_command("copilot", "post-tool-failure"),
        "timeoutSec": 15,
    }
    env = {}
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "uname").symlink_to(shutil.which("uname"))
    env["PATH"] = str(bin_dir)
    env["CLAUDE_PLUGIN_ROOT"] = str(root)
    env["HOME"] = str(tmp_path / "home")
    bash = shutil.which("bash")
    args = {
        "agent_type": "nstack:nstack-agent",
        "description": "[nstack role=review-panel-reviewer seat=2] Work.",
        "prompt": "Work.", "model": "caller-model",
    }
    before = subprocess.run(
        [bash, "-c", hooks["preToolUse"][0]["bash"]], env=env, text=True, capture_output=True,
        input=json.dumps({"toolName": "task", "toolArgs": args}),
    )
    assert (before.returncode, before.stderr) == (0, "")
    effective = json.loads(before.stdout)["modifiedArgs"]
    assert (effective["model"], effective["agent_type"]) == ("gpt-6.1-sol", "nstack:nstack-reader")
    error = ('Model "gpt-6.1-sol" is not allowed by policy. '
             'Allowed model globs from host allowedModels: "diagnostic-parent". Fallback model: "diagnostic-parent".')
    after = subprocess.run(
        [bash, "-c", command], env=env, text=True, capture_output=True,
        input=json.dumps({"toolName": "task", "toolArgs": effective, "error": error}),
    )
    assert (after.returncode, after.stderr) == (0, "")
    guidance = json.loads(after.stdout)["additionalContext"]
    assert "review-panel-reviewer seat 2 failed model selection." in guidance
    assert "Model in failure task arguments: gpt-6.1-sol." in guidance
    assert json.dumps(error) in guidance
    broken = subprocess.run([bash, "-c", command], env=env, text=True, capture_output=True, input="{broken")
    assert (broken.returncode, broken.stdout) == (1, "")
    assert "nstack post-tool-failure error:" in broken.stderr


LAUNCH_SYNTAX = {
    "claude": 'Agent(subagent_type="nstack:implementation:nstack-agent")',
    "copilot": "agent type `nstack:nstack-agent`",
    "codex": "`spawn_agent` with `agent_type` `nstack-agent`",
}


@pytest.mark.parametrize("harness", HARNESSES)
def test_delegating_skills_inline_the_launch(harness):
    root = plugin_dir(harness)
    assert not (root / "skills" / "nstack-flow" / "references" / "delegation.md").exists()
    for skill in (set(SKILL_ROLES) - {"architect"}) | {"setup-nstack"}:
        text = (root / "skills" / skill / "SKILL.md").read_text()
        assert LAUNCH_SYNTAX[harness] in text, skill
    for skill in ("candidate-graft", "review-panel"):
        assert "`nstack panels`" in (root / "skills" / skill / "SKILL.md").read_text(), skill


@pytest.mark.parametrize("harness", HARNESSES)
def test_specialist_skills_carry_only_the_launch_sentence(harness):
    shared_rules = (
        "never set a model or effort yourself",
        "Briefs must stand alone",
        "don't do the delegated work yourself",
        "If the line is missing",
        "return the result to that caller",
    )
    for skill in ("how", "why", "swarm", "candidate-graft", "review-panel", "architect"):
        text = (plugin_dir(harness) / "skills" / skill / "SKILL.md").read_text()
        for rule in shared_rules:
            assert rule not in text, f"{skill} repeats {rule!r}"


@pytest.mark.parametrize("harness", HARNESSES)
def test_only_setup_knows_about_the_hook_internals(harness):
    root = plugin_dir(harness)
    leaks = []
    for md in sorted((root / "skills").rglob("*.md")):
        if md.relative_to(root / "skills").parts[0] == "setup-nstack":
            continue
        text = md.read_text()
        if re.search(r"""(?:bin/nstack|<helper>)["'`]?\s+config\b|command `config`""", text):
            leaks.append(f"{md.relative_to(root)}: config command")
        for token in ("nstack_config", "hooks.json", "[nstack-hook]", "models.json", "nstack-reader"):
            if token in text:
                leaks.append(f"{md.relative_to(root)}: {token}")
    assert leaks == []


@pytest.mark.parametrize("harness", ("claude", "copilot"))
def test_agents_have_no_fixed_model_and_reader_is_read_only(harness):
    writer, reader = (frontmatter.load(plugin_dir(harness) / f) for f in AGENT_FILES[harness][:2])
    assert (writer["name"], reader["name"]) == ("nstack-agent", "nstack-reader")
    for post in (writer, reader):
        assert "model" not in post.metadata
        assert "[nstack-hook]" in post.content
    tools = reader["tools"]
    if harness == "claude":
        assert tools == "Read, Glob, Grep"
    else:
        assert tools == ["read", "search"]


@pytest.mark.parametrize("harness", ("claude", "copilot"))
def test_only_explicit_program_coordinators_may_launch_children(harness):
    writer = frontmatter.load(plugin_dir(harness) / AGENT_FILES[harness][0])
    launch_tool = "Agent" if harness == "claude" else "agent"
    assert launch_tool in writer["tools"]
    assert "You are operating as nstack-flow's full agent style" in writer.content
    assert "Read the nstack-flow skill's `SKILL.md` in full before doing any work" in writer.content
    assert "Use the absolute path your parent gave you" in writer.content
    assert "active plugin's path supplied by the verified nstack hook" in writer.content
    assert "a missing catalog entry does not mean nstack is absent" in writer.content
    assert "including its inline Principles index" in writer.content
    assert "Spawn a fresh nstack-agent for each new task" in writer["description"]
    assert "is_background" not in writer.metadata
    flow = (plugin_dir(harness) / "skills/nstack-flow/SKILL.md").read_text()
    assert "Orchestrate may explicitly assign a bounded program coordinator" in flow
    assert "ordinary workers and read-only specialists remain non-spawning" in flow


def test_registries_route_to_nstack():
    claude = json.loads((RENDERED_ROOT / ".claude-plugin" / "marketplace.json").read_text())
    copilot = json.loads((RENDERED_ROOT / ".github" / "plugin" / "marketplace.json").read_text())
    codex = json.loads((RENDERED_ROOT / ".agents" / "plugins" / "marketplace.json").read_text())
    by_name = lambda reg: {p["name"]: p for p in reg["plugins"]}  # noqa: E731
    assert by_name(claude)["nstack"]["source"] == "./dist/claude/plugins/nstack"
    assert by_name(claude)["nstack"]["version"] == VERSION
    assert by_name(copilot)["nstack"]["source"] == "dist/copilot/plugins/nstack"
    assert by_name(copilot)["nstack"]["version"] == VERSION
    assert by_name(codex)["nstack"]["source"]["path"] == "./dist/codex/plugins/nstack"


@pytest.mark.parametrize("harness", HARNESSES)
def test_markdown_links_resolve(harness):
    root = plugin_dir(harness)
    broken = []
    for md in root.rglob("*.md"):
        for target in LINK_RE.findall(md.read_text()):
            if target.startswith(("http://", "https://", "mailto:")) or not target.endswith((".md", "/")):
                continue
            if not (md.parent / target).exists():
                broken.append(f"{md.relative_to(root)} -> {target}")
    assert broken == []


@pytest.mark.parametrize("harness", HARNESSES)
def test_each_helper_has_one_local_usage_reference(harness):
    root = plugin_dir(harness)
    skills = root / "skills"
    scripts = [
        path for path in skills.glob("*/scripts/**/*")
        if path.is_file() and path.suffix in {".py", ".sh"}
    ]
    forwarder = skills / "nstack-flow/scripts/fetch_nstack_trunk.py"
    scripts.remove(forwarder)
    assert not any(forwarder.name in path.read_text() for path in skills.rglob("*.md"))
    references = {
        path: {(path.parent / link).resolve() for link in LINK_RE.findall(path.read_text())}
        for path in skills.glob("*/references/*.md")
    }
    readme_targets = {
        (root / link).resolve() for link in LINK_RE.findall((root / "README.md").read_text())
    }
    helpers = [(script, script.relative_to(skills).parts[0], None) for script in scripts]
    helpers.extend((
        (root / "bin/nstack", "setup-nstack", '`"<helper>" config roles`'),
        (root / "bin/nstack", "nstack-flow", '/../../bin/nstack" fetch-nstack-trunk --harness'),
        (root / "bin/nstack", "nstack-flow", '/../../bin/nstack" orch --store'),
        (root / "bin/nstack", "nstack-flow", '"<helper>" publish-draft --base'),
        (root / "bin/nstack", "nstack-flow", '/../../bin/nstack" reply-thread --hostname'),
    ))
    for executable, skill_name, invocation in helpers:
        owners = [
            path for path, targets in references.items() if executable.resolve() in targets
            and (invocation is None or invocation in path.read_text())
        ]
        assert len(owners) == 1, (executable, invocation, owners)
        owner = owners[0]
        skill = skills / skill_name
        assert owner.parent == skill / "references", (executable, owner)
        assert owner.resolve() in readme_targets, owner
        callers = [
            path for path in skill.rglob("*.md")
            if "references" not in path.relative_to(skill).parts
        ]
        assert any(
            owner.resolve() in {(path.parent / link).resolve() for link in LINK_RE.findall(path.read_text())}
            for path in callers
        ), owner


@pytest.mark.parametrize("harness", HARNESSES)
def test_help_catalog_covers_bundled_skills(harness):
    text = (plugin_dir(harness) / "skills" / "nstack-help" / "SKILL.md").read_text()
    targets = set(re.findall(r"\]\(\.\./([^/]+)/SKILL\.md\)", text))
    expected = {name for name in SKILLS if not name.startswith("principle-")} - {"nstack-help"}
    assert targets == expected
    principle_count = len({path.parent.name for path in (plugin_dir(harness) / "skills").glob("principle-*/SKILL.md")})
    assert f"lists all {principle_count}." in text
    readme = (plugin_dir(harness) / "README.md").read_text()
    assert f"{principle_count} `principle-*` skills" in readme
    assert "For a help question, don't start the work." in text
    assert "https://github.com/nilpath/nilpath-marketplace/blob/main/src/plugins/nstack/" in text
    assert "skills/<name>/SKILL.md.j2" in text
    assert "draft pull request" in text


@pytest.mark.parametrize("harness", HARNESSES)
def test_principle_index_matches_bundled_principles(harness):
    root = plugin_dir(harness)
    flow = (root / "skills" / "nstack-flow" / "SKILL.md").read_text()
    principles = flow.split("**Core**", 1)[1].split("## Autonomy", 1)[0]
    principle_entries = re.findall(
        r"^- \*\*(.+?)(?:\.\*\*|\*\* \(\*\*(principle-[a-z0-9-]+)\*\*\)\.)",
        principles,
        re.M,
    )
    principle_bullets = re.findall(r"^- .+$", principles, re.M)
    assert len(principle_entries) == len(principle_bullets)
    destinations = [
        override or f"principle-{re.sub(r'[^a-z0-9]+', '-', title.lower()).strip('-')}"
        for title, override in principle_entries
    ]
    assert len(destinations) == len(set(destinations))
    indexed = set(destinations)
    discovered = {path.parent.name for path in (root / "skills").glob("principle-*/SKILL.md")}
    assert indexed == discovered


@pytest.mark.parametrize("harness", HARNESSES)
def test_help_examples_use_client_native_commands(harness):
    root = plugin_dir(harness) / "skills" / "nstack-help"
    prefix = "$" if harness == "codex" else "/nstack:"
    text = "\n".join(path.read_text() for path in root.rglob("*.md"))
    for name in ("nstack-help", "nstack-flow", "setup-nstack", "how", "why", "review-panel"):
        assert f"{prefix}{name}" in text
    commands = set(re.findall(r"(?:/nstack:|\$)([a-z][a-z0-9-]*)", text))
    assert commands - {"verify-", "principle-"} <= SKILLS
    assert "/poteto-mode" not in text
    assert "/setup-pstack" not in text
    if harness == "codex":
        assert "/nstack:" not in text
        assert "Trust nstack's plugin hook once with `/hooks`" in text
    elif harness == "copilot":
        assert "copilot plugin install nstack@nilpath-marketplace" in text
        assert "slash commands are not expanded" in text
    else:
        assert "/plugin install nstack" in text


@pytest.mark.parametrize("harness", HARNESSES)
def test_help_guidance_routes_to_the_shared_sign_off_contract(harness):
    skills = plugin_dir(harness) / "skills"
    contract = skills / "nstack-flow" / "references" / "sign-off.md"
    help_root = skills / "nstack-help"
    for relative in ("SKILL.md", "references/prompting.md", "references/recipes.md"):
        path = help_root / relative
        text = path.read_text()
        targets = {(path.parent / link).resolve() for link in LINK_RE.findall(text)}
        assert contract.resolve() in targets, relative
        assert "stop for approval by default" in text or "stop for user approval by default" in text
    help_text = (help_root / "SKILL.md").read_text()
    handoff = next(line for line in help_text.splitlines() if line.startswith("A message that asks for work"))
    assert "[`nstack-flow`](../nstack-flow/SKILL.md)" in handoff
    assert "including its default sign-off boundary" in handoff
    assert "does not waive that checkpoint" in handoff
    assert "Nested architect returns design only to the coordinator" in help_text
    assert "even under an outer autonomy waiver" in help_text
    recipes = (help_root / "references" / "recipes.md").read_text()
    prefix = "$" if harness == "codex" else "/nstack:"
    assert f"{prefix}architect with checkpoint:" in recipes
    assert "implement <goal> autonomously, without the default sign-off checkpoint" in recipes


@pytest.mark.parametrize("harness", HARNESSES)
def test_no_template_or_foreign_harness_syntax(harness):
    root = plugin_dir(harness)
    foreign = {
        "claude": ["update_plan", "the todo list"],
        "copilot": ["Agent(subagent_type", "TodoWrite", "AskUserQuestion", "update_plan", "CLAUDE_PLUGIN_ROOT"],
        "codex": ["Agent(subagent_type", "TodoWrite", "AskUserQuestion", "CLAUDE_PLUGIN_ROOT"],
    }[harness]
    for md in root.rglob("*.md"):
        text = md.read_text()
        assert "{{" not in text and "{%" not in text, md
        for token in foreign:
            assert token not in text, f"{md.relative_to(root)} contains {token!r}"


@pytest.mark.parametrize("harness", HARNESSES)
def test_scripts_are_executable(harness):
    root = plugin_dir(harness)
    for path in (
        root / "skills" / "nstack-flow" / "scripts" / "fetch_nstack_trunk.py",
        root / "skills" / "nstack-flow" / "scripts" / "watch-pr" / "watch_pr.py",
        root / "skills" / "nstack-flow" / "scripts" / "worktree-audit.sh",
    ):
        assert path.is_file() and os.access(path, os.X_OK), path


@pytest.mark.parametrize("harness", HARNESSES)
def test_converted_helpers_use_only_stdlib_and_run_without_site_packages(harness, tmp_path):
    flow = plugin_dir(harness) / "skills" / "nstack-flow"
    scripts = flow / "scripts"
    cases = (
        ("check_plan.py", [], 2),
        ("watch-pr/watch_pr.py", ["--help"], 0),
    )
    for name, args, expected_exit in cases:
        path = scripts / name
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                assert node.level == 0, (name, node.module)
                modules = [node.module]
            else:
                continue
            for module in modules:
                assert module and module.split(".")[0] in sys.stdlib_module_names, (name, module)
        result = subprocess.run(
            [sys.executable, "-I", "-S", str(path), *args],
            cwd=tmp_path, env={"PATH": str(tmp_path), "HOME": str(tmp_path)},
            capture_output=True, text=True, timeout=10,
        )
        assert result.returncode == expected_exit, (name, result.stdout, result.stderr)
        assert "Traceback" not in result.stderr
    assert not list(scripts.rglob("*.ts"))
    assert not list(scripts.rglob("*.mjs"))
    for name in ("bootstrap.ts", "package.json", "bun.lock", "watch-pr/tsconfig.json"):
        assert not (scripts / name).exists()
    for path in (flow / "playbooks").glob("*.md"):
        text = path.read_text()
        for legacy in ("scripts/check-plan.mjs", "scripts/orch/orch.ts", "scripts/watch-pr/watch-pr"):
            assert legacy not in text, path
    for playbook, reference in (
        ("multi-phase-plan.md", "check-plan.md"),
        ("orchestrate.md", "orch.md"),
        ("babysit.md", "watch-pr.md"),
        ("shipping.md", "watch-pr.md"),
    ):
        path = flow / "playbooks" / playbook
        targets = {(path.parent / link).resolve() for link in LINK_RE.findall(path.read_text())}
        assert (flow / "references" / reference).resolve() in targets, playbook


@pytest.mark.parametrize("harness", HARNESSES)
def test_generated_checker_works_without_other_runtimes(harness, tmp_path):
    scripts = plugin_dir(harness) / "skills" / "nstack-flow" / "scripts"
    env = {"PATH": str(tmp_path), "HOME": str(tmp_path)}

    def run(script, *args):
        return subprocess.run(
            [sys.executable, "-I", "-S", str(scripts / script), *args],
            cwd=tmp_path, env=env, capture_output=True, text=True, timeout=10,
        )

    plan = tmp_path / "plan.md"
    fixtures = Path(__file__).parent / "fixtures/python/checker"
    data = (fixtures / "valid.input").read_bytes()
    if harness != "claude":
        data = data.replace(b"/loop 1h", b"native recurring automation every 1h")
    plan.write_bytes(data)
    expected = json.loads((fixtures / "valid.expected.json").read_text())
    checked = run("check_plan.py", str(plan))
    assert checked.returncode == expected["exit"] == 0
    assert checked.stdout == expected["stdout"].replace("<PLAN>", str(plan))
    assert checked.stderr == expected["stderr"].replace("<PLAN>", str(plan))


@pytest.mark.parametrize("harness", HARNESSES)
@pytest.mark.native_compiler
def test_generated_store_runs_without_interpreters(harness, tmp_path):
    root = native_plugin_dir(harness)
    assert not (root / "skills/nstack-flow/scripts/orch/orch.py").exists()
    tools = tmp_path / "os tools"
    tools.mkdir()
    (tools / "uname").symlink_to(shutil.which("uname"))
    store = tmp_path / "store"

    def run(*args):
        return subprocess.run(
            [root / "bin/nstack", "orch", "--store", str(store), *args],
            cwd=tmp_path, env={"PATH": str(tools), "HOME": str(tmp_path)},
            capture_output=True, text=True, timeout=5,
        )

    initialized = run("init")
    assert initialized.returncode == 0, initialized.stderr
    added = run("--json", "unit", "add", "u1", "--track", "feature")
    assert added.returncode == 0, added.stderr
    assert json.loads(added.stdout) == {
        "id": "u1", "track": "feature", "state": "pending",
        "branch": "", "pr": "", "sha": "", "brief": "",
    }
    assert (store / "units.tsv").read_text() == (
        "id\ttrack\tstate\tbranch\tpr\tsha\tbrief\nu1\tfeature\tpending\t\t\t\t\n"
    )
    missing = run("--json", "ledger", "check", "42", "abc")
    assert missing.returncode == 2
    assert missing.stderr == ""
    assert json.loads(missing.stdout) == {"pr": "42", "sha": "abc", "verdict": "NOT-VERIFIED"}
    assert not (store / ".orch.lock").exists()


@pytest.mark.parametrize("harness", HARNESSES)
@pytest.mark.native_compiler
def test_role_catalog_matches_the_skills(harness, tmp_path):
    root = native_plugin_dir(harness)
    helper = root / "bin/nstack"
    proc = subprocess.run(
        [str(helper), "config", "roles"],
        capture_output=True, text=True, check=True, env={"PATH": os.defpath, "HOME": str(tmp_path)},
    )
    catalog = {role["id"] for role in json.loads(proc.stdout)["roles"]}
    assert not (root / HOOK_DIRS[harness] / "roles").exists()
    used = set().union(*SKILL_ROLES.values())
    assert used == catalog
    for skill, roles in SKILL_ROLES.items():
        text = (root / "skills" / skill / "SKILL.md").read_text()
        for role in roles:
            assert f"`{role}`" in text or f"role={role}" in text, f"{skill} does not name role {role}"
        assert "[nstack role=" in text, f"{skill} does not show a launch marker"


@pytest.mark.parametrize("harness", HARNESSES)
def test_component_names_are_unique_across_the_marketplace(harness):
    plugins = RENDERED_ROOT / "dist" / harness / "plugins"
    skills = [p.parent.name for p in plugins.glob("*/skills/*/SKILL.md")]
    assert len(skills) == len(set(skills)), sorted(s for s in skills if skills.count(s) > 1)
    agents = [p.name.split(".")[0] for p in plugins.glob("*/**/agents/**/*") if p.is_file() and p.suffix in {".md", ".toml"}]
    assert len(agents) == len(set(agents)), sorted(a for a in agents if agents.count(a) > 1)


@pytest.mark.parametrize("harness", HARNESSES)
def test_coordinator_has_poteto_style_sections(harness):
    text = (plugin_dir(harness) / "skills" / "nstack-flow" / "SKILL.md").read_text()
    headings = re.findall(r"^## (.+)$", text, re.M)
    for heading in ("Non-negotiables", "Principles", "Autonomy", "Subagents", "Writing the reply", "Comments", "Playbooks"):
        assert heading in headings
    assert "[nstack role=" in text


@pytest.mark.parametrize("harness", HARNESSES)
def test_execution_entries_require_the_same_sign_off_contract(harness):
    """Protect required-read wiring, not runtime consent enforcement."""
    skills = plugin_dir(harness) / "skills"
    contract = skills / "nstack-flow" / "references" / "sign-off.md"
    assert contract.is_file()
    entries = {
        "nstack-flow/SKILL.md": "## Non-negotiables",
        "nstack-flow/playbooks/feature.md": "1. `how`",
        "nstack-flow/playbooks/bug-fix.md": "1. Reproduce",
        "figure-it-out/SKILL.md": "## Phase A",
        "architect/SKILL.md": "## Start",
        "candidate-graft/SKILL.md": "## Phase A",
        "show-me-your-work/SKILL.md": "## The format",
        "principle-build-the-lever/SKILL.md": "- Do the first unit",
        "principle-never-block-on-the-human/SKILL.md": "- Proceed",
        "principle-foundational-thinking/SKILL.md": "**Scaffold first.**",
    }
    for name in routed_playbooks((skills / "nstack-flow" / "SKILL.md").read_text()):
        if name not in {"investigation.md", "pause-safely.md"}:
            first_step = "**Worktree.**" if name == "opening-a-pr.md" else "1. "
            entries.setdefault(f"nstack-flow/playbooks/{name}", first_step)
    for relative, first_step in entries.items():
        path = skills / relative
        text = path.read_text()
        required = re.search(r"Read the \[sign-off contract\]\(([^)]+)\)", text)
        assert required is not None, f"{relative} needs an active required-read link"
        assert (path.parent / required[1]).resolve() == contract.resolve(), relative
        assert required.start() < text.index(first_step), relative
    question = yaml.safe_load((ROOT / "src" / "harnesses" / f"{harness}.yaml").read_text())["prose"]["ask_user"]
    assert question in contract.read_text()


@pytest.mark.parametrize("harness", HARNESSES)
def test_bounded_handoffs_transmit_owner_authority_without_a_second_checkpoint(harness):
    skills = plugin_dir(harness) / "skills"
    contract = (skills / "nstack-flow" / "references" / "sign-off.md").read_text()
    handoff = contract.split("## Delegated execution\n", 1)[1].split("## Default checkpoint", 1)[0]
    coordinator = (skills / "nstack-flow" / "SKILL.md").read_text()
    launch = coordinator.split("Before any implementing launch,", 1)[1].split("\n\n", 1)[0]
    bug_fix = (skills / "nstack-flow" / "playbooks" / "bug-fix.md").read_text()
    bug_brief = re.search(r"^4\. (.+)$", bug_fix, re.M)[1]
    custom = (skills / "figure-it-out" / "SKILL.md").read_text()
    custom_brief = custom.split("## Phase C:", 1)[1].split("## Phase D:", 1)[0]
    for field in ("attributable", "approval or grant", "context or evidence", "scope", "exclusions", "stop conditions"):
        for brief in (handoff, launch, bug_brief, custom_brief):
            assert field in brief, f"{harness} handoff lacks {field}"
    assert handoff.index("The coordinator validates") < handoff.index("The delegate executes")
    assert "without requesting user approval again" in handoff
    assert "human reply channel is not a fresh checkpoint" in handoff
    assert "BLOCKED to the coordinator" in handoff and "cannot self-authorize" in handoff
    checkpoint = contract.split("## Default checkpoint", 1)[1].split("## Explicit grants", 1)[0]
    assert "If the coordinator has no user reply channel" in checkpoint
    assert "An authorized delegate follows the bounded handoff" in checkpoint
    continuation = contract.split("## Execution, changes, and continuation", 1)[1]
    assert "coordinator must recover the actual proposal, attributable user approval or grant" in continuation
    assert "previous worker activity, or a bare claim" in continuation
    delegate_resume = continuation.split("A continuing delegate", 1)[1]
    assert "bounded brief and current workspace" in delegate_resume
    assert "return BLOCKED to the coordinator" in delegate_resume


@pytest.mark.parametrize("harness", HARNESSES)
def test_helper_writes_respect_governed_scope_and_scratch_path_precedence(harness):
    skills = plugin_dir(harness) / "skills"
    actions = {
        "principle-foundational-thinking": "**Scaffold first.**",
        "principle-never-block-on-the-human": "- Proceed",
        "principle-build-the-lever": "- Do the first unit",
    }
    for skill, action in actions.items():
        text = (skills / skill / "SKILL.md").read_text()
        boundary = text.split("Read the [sign-off contract]", 1)[1].split("\n\n", 1)[0]
        assert "inside a workflow governed by it" in boundary, skill
        assert "Outside governed workflows" in boundary and "no sign-off checkpoint" in boundary, skill
        assert text.index(boundary) < text.index(action), skill
    lever = (skills / "principle-build-the-lever" / "SKILL.md").read_text()
    assert lever.index("only to authorized implementation") < lever.index("- Do the first unit")
    diff_requirement = next(line for line in lever.splitlines() if "in the diff" in line)
    assert diff_requirement.startswith("- During governed preparation,")
    assert diff_requirement.index("No product diff is required") < diff_requirement.index("Otherwise, applying this principle")
    commit = next(line for line in lever.splitlines() if line.startswith("- Commit the lever"))
    assert "caller's commit limits" in commit and "covering implementation authority" in commit
    trail = (skills / "show-me-your-work" / "SKILL.md").read_text()
    location = trail.split("## Where it lives", 1)[1].split("## Rules", 1)[0]
    assert location.index("preapproval logs in assigned scratch paths outside product source") < location.index("`decisions.tsv`")
    assert location.index("caller-assigned path takes precedence") < location.index("`decisions.tsv`")
    assert "one log rather than starting a second trail" in location
    promotion = next(line for line in location.splitlines() if "promote a scratch log" in line)
    assert promotion.startswith("In governed workflows,")
    assert "covering authority" in promotion and "covering implementation authority" in promotion
    assert "caller's write, commit, and delivery limits" in promotion
    assert "Standalone use does not acquire a sign-off checkpoint" in trail


@pytest.mark.parametrize("harness", HARNESSES)
def test_custom_workflow_gate_and_encoding_corrections_stay_in_scope(harness):
    text = (plugin_dir(harness) / "skills" / "figure-it-out" / "SKILL.md").read_text()
    loop = text.split("## Phase C:", 1)[1].split("## Phase D:", 1)[0]
    gate = next(line for line in loop.splitlines() if "If the gate itself is wrong" in line)
    assert "only when covering authority includes that correction" in gate
    final = text.split("## Phase E:", 1)[1]
    assert final.index("Within approved scope") < final.index("encode recurring corrections")
    assert "CI gate, a lint rule, a check, or a script" in final
    for instruction in (gate, final):
        assert "Report and propose out-of-scope" in instruction and "separately" in instruction


@pytest.mark.parametrize("harness", HARNESSES)
def test_compact_bug_fix_proposals_keep_required_execution_steps(harness):
    skills = plugin_dir(harness) / "skills"
    contract = (skills / "nstack-flow" / "references" / "sign-off.md").read_text()
    proportion = contract.split("## Proportionate proposals", 1)[1].split("## Execution,", 1)[0]
    bug_fix = (skills / "nstack-flow" / "playbooks" / "bug-fix.md").read_text()
    steps = {int(number): body for number, body in re.findall(r"^(\d+)\. (.+)$", bug_fix, re.M)}
    for instruction in (proportion, steps[3]):
        assert "only unnecessary preapproval architecture fan-out" in instruction
        assert all(step in instruction for step in ("implementer", "verification", "review-panel"))
    assert "required implementer delegation" in proportion and "does not permit inline fallback" in proportion
    assert "mandatory for both fix sizes" in steps[4]
    coordinator = (skills / "nstack-flow" / "SKILL.md").read_text()
    assert "Never do the delegated work inline." in steps[4] and "Never do the delegated work inline." in coordinator
    assert "blocked" in steps[4] and "BLOCKED" in steps[4]
    assert (
        bug_fix.index("3. Plan the fix")
        < bug_fix.index("4. Within that authority, delegate implementation")
        < bug_fix.index("5. Verify on the same surface")
        < bug_fix.index("7. Run the **review-panel** skill")
    )


@pytest.mark.parametrize("harness", HARNESSES)
def test_pending_proposal_replies_do_not_require_completion_results(harness):
    skills = plugin_dir(harness) / "skills"
    coordinator = (skills / "nstack-flow" / "SKILL.md").read_text()
    reply = coordinator.split("## Writing the reply", 1)[1].split("## Comments", 1)[0]
    contract = (skills / "nstack-flow" / "references" / "sign-off.md").read_text()
    checkpoint = contract.split("## Default checkpoint", 1)[1].split("## Explicit grants", 1)[0]
    assert "While awaiting sign-off, present the proposal required by the sign-off contract and end the turn" in reply
    assert "end the turn without launching implementing workers" in checkpoint
    assert "Completion-only reporting does not apply yet" in reply
    assert "On completion, keep every section the playbook's reply names" in reply
    delivery = next(line for line in reply.splitlines() if "Include a PR link" in line)
    assert delivery.startswith("When a playbook completes, report its actual results")
    assert "only when authorized delivery produced one" in delivery
    assert "Never invent a fix, verification result, review outcome, or PR" in delivery


@pytest.mark.parametrize("harness", HARNESSES)
def test_nested_design_handoffs_keep_execution_with_the_coordinator(harness):
    skills = plugin_dir(harness) / "skills"
    for relative in (
        "nstack-flow/playbooks/feature.md",
        "nstack-flow/playbooks/bug-fix.md",
        "figure-it-out/SKILL.md",
    ):
        text = (skills / relative).read_text()
        assert re.search(r"`?architect`?.{0,100}design.only", text, re.I), relative
        assert "sign-off" in text and "approval" in text, relative
    architect = (skills / "architect" / "SKILL.md").read_text()
    agree = architect.split("## Phase C: Agree\n", 1)[1].split("## Phase D:", 1)[0]
    assert all(term in agree.lower() for term in ("nested", "return", "coordinator", "waiver", "design only"))
    runner = skills / "architect" / "references" / "runner-prompt.md"
    runner_text = runner.read_text()
    targets = {(runner.parent / link).resolve() for link in LINK_RE.findall(runner_text)}
    assert (skills / "architect" / "SKILL.md").resolve() in targets
    assert "artifact-only" in runner_text and "scratch" in runner_text
    assert "Do not implement" in runner_text


@pytest.mark.parametrize("harness", HARNESSES)
def test_candidate_authority_covers_both_launch_and_promotion(harness):
    text = (plugin_dir(harness) / "skills" / "candidate-graft" / "SKILL.md").read_text()
    frame = text.split("## Phase A: Frame", 1)[1].split("## Phase B:", 1)[0]
    launch = text.split("## Phase B: Fan out", 1)[1].split("## Phase C:", 1)[0]
    graft = text.split("## Phase E: Graft", 1)[1].split("## Phase F:", 1)[0]
    assert "design-only" in frame and "code-producing" in frame
    assert "approval" in frame and "standalone" in frame.lower()
    assert "authority" in launch and "brief" in launch
    assert "authority" in graft and "promot" in graft
    assert launch.index("Check authority") < launch.index("Spawn all")
    assert graft.index("check that matching authority") < graft.index("Fold each graft")


@pytest.mark.parametrize("harness", HARNESSES)
def test_active_defaults_cannot_bypass_the_shared_contract(harness):
    skills = plugin_dir(harness) / "skills"
    stale_defaults = {
        "architect/SKILL.md": (
            "Agree (opt-in)",
            "Default: proceed directly to implementation",
            "No human checkpoint",
            "ship as its own commit either way",
        ),
        "figure-it-out/SKILL.md": (
            "Reversible work proceeds",
            "Then execute the design.",
        ),
        "nstack-flow/SKILL.md": (
            '**Session overrides:** "Don\'t stop" / "going to bed"',
            "**Just do it.**",
        ),
        "principle-never-block-on-the-human/SKILL.md": (
            "Since code changes are reversible and reviewable",
            "Reversible actions (write code, edit notes, split tasks) should proceed",
        ),
        "architect/references/rationale-template.md": ("Phase D sign-off", "if a checkpoint was opted into"),
        "nstack-help/SKILL.md": (
            "and do the work under it",
            "implements right after it settles the design",
            "ask for a checkpoint when the user wants to approve",
        ),
        "nstack-help/references/prompting.md": (
            'Say "im going to bed" or "im stepping away" so the agent stops asking',
            '"do it", "continue", and "keep going until done" are whole prompts once the chat holds the task',
        ),
    }
    for relative, forbidden in stale_defaults.items():
        text = (skills / relative).read_text()
        for phrase in forbidden:
            assert phrase not in text, f"{relative} still says {phrase!r}"
    readme = (plugin_dir(harness) / "README.md").read_text()
    assert "unless you ask for a checkpoint" not in readme
    assert "sign-off" in readme


@pytest.mark.parametrize("harness", HARNESSES)
def test_expanded_methods_keep_one_index_and_shared_owners(harness):
    skills = plugin_dir(harness) / "skills"
    flow = skills / "nstack-flow"
    text = (flow / "SKILL.md").read_text()
    routes = routed_playbooks(text)
    assert routes[:8] == [
        "pause-safely.md", "session-pickup.md", "babysit.md", "shipping.md", "opening-a-pr.md",
        "worktree-cleanup.md", "multi-phase-plan.md", "orchestrate.md",
    ]
    assert "do not override a supported method" in text
    assert "PR-status request (babysit" not in text
    assert "Prepare existing work for draft publication" in text
    assert "bounded workers and child coordinators with verified integration" in text
    assert "flat root-owned dispatch" not in text
    assert "shared draft publisher" not in text
    for path in (plugin_dir(harness) / "README.md", skills / "nstack-help" / "SKILL.md"):
        document = path.read_text()
        assert "nstack-flow/SKILL.md#playbooks" in document
        assert "does not babysit" not in document
        assert "or monitors CI" not in document
    assert not (flow / "references" / "delivery.md").exists()
    publication = (flow / "playbooks" / "opening-a-pr.md").read_text()
    assert "**GitHub CLI publication.**" in publication
    assert "Only when no built-in PR tool is available for this operation" in publication
    assert "Stage only explicit task paths" in publication
    assert "Publish verified and reviewed work" in publication
    assert "Keep an existing assigned feature worktree" in publication
    assert "../references/publish-draft.md" in publication
    assert "one primary number" in publication
    for document in skills.rglob("*.md"):
        assert "references/delivery.md" not in document.read_text(), document
    for name in routes:
        document = (flow / "playbooks" / name).read_text()
        assert not re.search(r"\bgh pr ready\b", document)
        if name != "shipping.md":
            assert not re.search(r"\b(?:gh|origin) pr merge\b", document)
        assert not re.search(r"\bgit (?:reset --hard|push --force)\b", document)
        assert "grok-" not in document
        if harness != "claude":
            assert "/loop" not in document
    assert not (flow / "scripts" / "run_state.py").exists()
    assert not (flow / "references" / "run-contract.md").exists()
    benchmark = (skills / "benchmark-checklist" / "SKILL.md").read_text()
    assert "../nstack-flow/playbooks/perf-issue.md" in benchmark
    assert "../nstack-flow/playbooks/hillclimb.md" in benchmark
    assert "**Opening a PR** playbook" not in benchmark
    assert "../nstack-flow/playbooks/opening-a-pr.md" in benchmark


@pytest.mark.parametrize("harness", HARNESSES)
def test_shipping_keeps_the_approved_landing_gate_and_native_helpers(harness):
    flow = plugin_dir(harness) / "skills" / "nstack-flow"
    path = flow / "playbooks" / "shipping.md"
    document = path.read_text()
    targets = {(path.parent / link).resolve() for link in LINK_RE.findall(document)}
    for reference in ("watch-pr.md", "sign-off.md"):
        assert (flow / "references" / reference).resolve() in targets
    assert "Read the [sign-off contract](../references/sign-off.md) before preparation or implementation." in document
    schedule = {
        "claude": "the native `/loop` command in dynamic mode",
        "copilot": "the native `/every` or `/schedule` capability",
        "codex": "the host's exposed native recurring-automation capability",
    }[harness]
    assert (
        f"**Landing gate.** First confirm the host can provide {schedule} for step 5. "
        "If it cannot, report the verified run and stop without merging. "
        "Report the verified run, its ceiling, each verdict with its head SHA, "
        "and any draft that lowered the ceiling. Wait for the operator's go. One go covers the run. "
        "The go covers the run's patches as reported. A PR whose patch changed needs a new verdict and a new go."
    ) in document
    assert document.index("3. **Re-check") < document.index("**Landing gate.**") < document.index("4. **Land bottom-up")
    assert (
        "The post names the head and parent SHAs the verdict covers, each scenario it ran "
        "with the outcome, and what it did not check. Post text only."
    ) in document
    assert (
        "A draft PR ends the run the same way a missing verdict does, because marking ready "
        "stays the operator's action."
    ) in document
    assert (
        "Before each merge, confirm its checks are green and its head is the verdict SHA, "
        "or a head this step pushed whose verdict survives step 3's patch-id rule."
    ) in document
    assert "`gh pr merge <pr> --squash --match-head-commit <sha>`, where `<sha>` is the head you just confirmed." in document
    assert "push with `--force-with-lease`" in document
    assert "each a fresh `nstack-agent` on the `judgment` role in its own worktree at the PR head" in document
    assert {
        "claude": 'launched with `Agent(subagent_type="nstack:implementation:nstack-agent")` with `[nstack role=judgment]` at the start of `description` and the brief as `prompt`',
        "copilot": "launched with the task tool with agent type `nstack:nstack-agent`, `[nstack role=judgment]` at the start of the description, and the brief as the prompt",
        "codex": "launched with `spawn_agent` with `agent_type` `nstack-agent` and a `message` that starts with `[nstack role=judgment]`, followed by the brief",
    }[harness] in document
    assert f"under {schedule}" in document
    skill = (flow / "SKILL.md").read_text()
    assert "Nothing merges before an independent per-PR verdict and the landing gate" in skill
    assert "Nothing gets armed" not in skill
    for forbidden in ("--auto", "cursor-team-kit", "Cursor cloud agent", "scripts/watch-pr/watch-pr"):
        assert forbidden not in document
    sign_off = (flow / "references" / "sign-off.md").read_text()
    assert "A session grant or autonomy waiver does not replace the landing gate." in sign_off
    assert "outside Shipping's landing clause" not in sign_off
    publication = (flow / "playbooks" / "opening-a-pr.md").read_text()
    assert "Inside Shipping, follow `playbooks/shipping.md` step 4." in publication
    assert "Marking ready, merging and auto-merge remain manual" not in (ROOT / "README.md").read_text()


@pytest.mark.parametrize("harness", HARNESSES)
def test_method_outcomes_do_not_manufacture_authority_or_evidence(harness):
    flow = plugin_dir(harness) / "skills" / "nstack-flow"
    babysit = (flow / "playbooks" / "babysit.md").read_text()
    for boundary in ("Stop for covering sign-off before product fixes", "--allow-draft", "Never add a second sleep loop"):
        assert boundary in babysit
    refactor = (flow / "playbooks" / "refactoring.md").read_text()
    assert "Stop for covering sign-off before writing it, and write it before any structure moves" in refactor
    evaluation = (flow / "playbooks" / "eval.md").read_text()
    assert "../../candidate-graft/SKILL.md#phase-b-fan-out" in evaluation
    assert "../../candidate-graft/SKILL.md#phase-c-cross-judge" in evaluation
    comparison = flow.parent / "candidate-graft" / "references" / "comparison.md"
    assert not comparison.exists(), comparison
    assert "parent's transcript" in evaluation
    assert "mark protocol adherence unverified" in evaluation
    assert "independent configured judge seat" in evaluation
    cleanup = (flow / "playbooks" / "worktree-cleanup.md").read_text()
    assert cleanup.index("Get explicit approval of exact targets") < cleanup.index("5. Prune")
    assert "host's lifecycle tool for host-managed worktrees" in cleanup
    assert "Never remove the current or main workspace" in cleanup
    orchestrate = (flow / "playbooks" / "orchestrate.md").read_text()
    assert "spawns its own workers and verifiers" in orchestrate
    assert "Use isolated local workers/worktrees" in orchestrate
    assert "Marking ready and merging remain the operator's actions" in orchestrate
    plan = (flow / "playbooks" / "multi-phase-plan.md").read_text()
    assert "inside the installed nstack-flow skill" in plan
    assert f"--harness {harness}" in plan
    assert "FETCH skills/nstack-flow/playbooks/<execution playbook>.md" in plan
    assert "bin/nstack" not in plan
    assert "--ignore-env-token" in plan
    assert "If a required read fails, stop" in plan
    assert "git show origin/main:<control skill path>" in plan
    if harness != "claude":
        assert "native recurring automation every 1h" in plan
        assert "Stop if the host cannot provide the recurring automation" in plan
    pause = (flow / "playbooks" / "pause-safely.md").read_text()
    assert "Read the [sign-off contract]" not in pause
    assert "Only within the user's commit limits and covering authority" in pause
    assert "Otherwise preserve them uncommitted" in pause


@pytest.mark.parametrize("harness", HARNESSES)
def test_review_triage_guidance_is_generic_but_bugbot_evidence_stays_specific(harness):
    skills = plugin_dir(harness) / "skills"
    flow = skills / "nstack-flow"
    triage = (flow / "references" / "review-triage.md").read_text()
    assert triage.startswith("# Automated review triage\n")
    assert "Classify each automated-review thread before acting:" in triage
    assert "Upstack or stack-local usage a review bot cannot see" in triage
    assert 'a review bot claims "the test no longer' in triage
    assert "Under covering sign-off, fix it in the lowest owning PR" in triage
    assert "Bugbot's logic-bug findings against that code have been consistently legitimate" in triage
    assert "six Bugbot passes" in triage and "eight Bugbot passes" in triage
    assert not (flow / "references" / "bugbot-triage.md").exists()
    for document in skills.rglob("*.md"):
        assert "bugbot-triage.md" not in document.read_text(), document
    coordinator = (flow / "SKILL.md").read_text()
    assert "references/review-triage.md" in coordinator
    babysit = (flow / "playbooks" / "babysit.md").read_text()
    assert '"address review comments"' in babysit
    assert "**Automated findings are triaged skeptically, always.**" in babysit
    assert "use the watcher's Bugbot pass count" in babysit
    assert "../references/reply-thread.md" in babysit
    assert "gh api --method POST" not in babysit
    assert "origin pr thread reply <thread-id> <pr> --body-file <reply-file>" in babysit
    assert "[comment helper reference](reply-thread.md)" in triage
    plan = (flow / "playbooks" / "multi-phase-plan.md").read_text()
    assert "Triage every automated-review and security-reviewer comment" in plan
    assert "Automated review triage done." in plan


@pytest.mark.parametrize("harness", HARNESSES)
def test_no_legacy_skill_identifiers_remain_in_instruction_markdown(harness):
    skills = plugin_dir(harness) / "skills"
    legacy = re.compile(r"\barena\b|\binterrogate\b|poteto-mode|poteto-agent|setup-pstack|pstack/skills/", re.IGNORECASE)
    for path in skills.rglob("*.md"):
        text = path.read_text()
        if path == skills / "nstack-flow/playbooks/eval.md":
            blinding = next(line for line in text.splitlines() if line.startswith("- No `eval`"))
            assert "`arena`" in blinding and "`candidate-graft`" in blinding
            text = text.replace(blinding, "")
        assert not legacy.search(text), path
    publication = (skills / "nstack-flow/playbooks/opening-a-pr.md").read_text()
    assert "fix(pstack)" not in publication
    assert "fix(nstack)" in publication
