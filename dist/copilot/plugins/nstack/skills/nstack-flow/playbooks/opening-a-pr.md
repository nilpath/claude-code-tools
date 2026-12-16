### Opening a PR

Read the [sign-off contract](../references/sign-off.md) before preparation or implementation.

Invoked at the end of code-producing playbooks within the user's delivery limits.

**Worktree.** Stop for covering sign-off before product changes. Use the user or workspace-selected base, otherwise the repository default; ask if ambiguous. Keep an existing assigned feature worktree. If on the base branch or no feature worktree is assigned, create a feature branch/worktree from that base before the first commit. Subagents inherit it. Multiple subagent launches on the same branch each get their own worktree, never discard unrelated work between them. Dirty branch with unrelated work: patch out, fresh worktree, apply. Snarled worktree: obtain a decision before any destructive reset.

**Commits.** Commit liberally. Rebase unshared commits into small, ordered commits before opening PRs. Each commit is a future PR: landable, ordered to tell the story. Amend when the fix belongs in a just-made commit. New commit when separable. Commit bodies don't restate the subject. Stage only explicit task paths and preserve unrelated edits. Never force-push or rewrite already-shared commits except for Shipping step 4's retarget and `--force-with-lease` push on the stack's own PR branches after its landing gate.

**PRs.** Run the `deslop` skill (`/deslop`) from nstack over the diff before commit and the `no-comments` skill (`/no-comments`) before review. Write every PR title, description, and commit body with the `technical-writing` skill (`/technical-writing`) (every layer except Diátaxis, and apply the STE vocabulary rules: one word per action, keep articles, a plain verb over `-ing` where one works), then apply the `unslop` skill (`/unslop`).

**Titles.** Conventional Commits `type(scope): subject`, no trailing period. Type such as `feat`, `fix`, `docs`, `refactor`, `test`, `chore`, or `perf`. Scope is the area, such as `nstack` or `nstack-flow`. Subject is short, imperative, and names a real symbol when one carries the change, for example `fix(nstack): retarget opening-a-pr babysit trigger`.

**Descriptions.** The PR body is a one-minute briefing, not a lab notebook, for a reviewer who has the diff. It says why the change exists, what it leaves out, what it could break, and how you proved it works. Write short, simple sentences with few identifiers, no walls of text. The body becomes the squash commit body, so keep that commit under about 40 lines. Use `##` headings, not bold lead-ins, in this order, and drop a section with nothing to say:

- `## Why`: the problem and approach, 1–3 short sentences. No SHAs, rebase genealogy, or "based on main" preamble.
- `## What changed`: 1–3 short bullets. Name a real symbol or path only when it carries the change. Name both sides of a rename or retarget.
- `## Scope`: always. 1–3 short items on what it covers and what it deliberately leaves out (a follow-up, a known gap). No symbols, paths, or file-by-file essay.
- `## Tradeoffs`: only rejected alternatives a reviewer would otherwise ask about. Skip when there was no real choice.
- `## Blast Radius`: 1–2 sentences on who or what it touches and why that is safe or risky. If main is red, state the cost of leaving it red.
- `## Verification`: 1–3 bullets, each a real run path and its outcome. Perf: one primary number with its unit, `before → after`, and a link to the candidate-graft or swarm directory for the rest. No sample-size methodology, swarm recitals, or metric tables.

After the sections, attach videos or screenshots when they prove a claim. Full SHAs, swarm or candidate-graft lane recitals, lever-correction essays, file-by-file checklists, and "CLEAN" verdicts go in a linked artifact, not the body.

**Publication gate.** Publish verified and reviewed work, or an explicitly requested WIP draft that states every verification gap. Do not present incomplete verification as a pass.

**Forge.** Resolve the forge before the first PR operation and keep that choice for create, edit, view, watch, and merge. GitHub CLI (`gh`) is the default. If `command -v origin` succeeds and Origin can resolve the repository, prefer `origin pr ...`. If Origin is absent or cannot resolve the repository, stay on `gh` and record the fallback. Do not require Graphite (`gt`).

**Built-in PR tool.** When the run provides a built-in PR tool, create, edit, and retarget through it, never through a forge CLI. A CLI-made PR misses what the tool tracks. Use the resolved forge for everything the tool does not cover, and for every PR operation when the run has no such tool.

**GitHub CLI publication.** Only when no built-in PR tool is available for this operation and the resolved forge is GitHub CLI, use the [draft publisher](../references/publish-draft.md) with the selected base and prepared title/body. Even when reading this playbook from trunk, take the command from `references/publish-draft.md` in the active, installed nstack-flow skill directory. Stop if that reference or its executable is missing; do not borrow one from another version. A built-in tool failure does not authorize a CLI fallback; follow the host's recovery instructions. Report only a verified publication result; failures remain blocked delivery.

**Size and stacks.** Prefer five narrow PRs to one large PR. A stack is a base-branch chain. The root PR targets trunk. Each child branch rebases onto its parent's exact tip and its PR targets the parent branch. After a parent merges, move its child onto trunk within the user's topology and history limits. Inside Shipping, follow `playbooks/shipping.md` step 4. Without a built-in PR tool, per the resolved forge, create a child with `origin pr create --status draft --base <parent-branch>` or the [draft publisher](../references/publish-draft.md) with `--base <parent-branch>`, and retarget one with `origin pr edit <pr> --base <parent-branch>` or `gh pr edit <pr> --base <parent-branch>`. Branch from trunk only for independent work. Rebase on trunk before substantial stack work.

**Readiness.** Open every PR as a draft. Set `draft: true` through the built-in PR tool. With Origin, select draft status; with `gh`, pass `--draft`. Never mark ready or enable auto-merge. Never merge outside Shipping. Run `origin pr view <number>` or `gh pr view <number>` before you refer to PR status.

**Babysit.** Opening a PR does not start a babysit. Post the URL and keep building. Finish the phase or stack first. Run a separate babysit pass only when the user asks for one after the whole stack exists. A babysit for each new PR stalls the build and spends checks on commits later waves restart. Push back when feedback drifts from intent.

A subagent that opens a PR runs `review-panel`, the `deslop` skill (`/deslop`), and the `no-comments` skill (`/no-comments`), and posts the URL. It returns to the parent without babysitting, unless it is an Autopilot-full or Autopilot-stack owner. That owner's brief assigns observation, not merge authority, and is the ask `playbooks/babysit.md` waits for. The owner starts the loop after its code-ready report, reports merge-ready or STACK-READY per its playbook, and is exempt from the rules here and in `playbooks/babysit.md` that hold babysitting until a whole stack is built.
