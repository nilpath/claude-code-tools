# Prompts worth copying

Swap in the real paths, skills, and done checks. Informal wording works.

Code-changing prompts below propose and stop for approval by default. The [sign-off contract](../../nstack-flow/references/sign-off.md) owns consent and continuation. Read it before adapting approval or autonomy wording.

## Understand

- `/nstack:nstack-flow read <thread>. restate the underlying issue in your own words, in plain english.`
- `/nstack:nstack-flow investigate why <symptom>. give me what we know, what data you used, and your best hypotheses. don't change any code yet.`
- `use /nstack:how to understand <subsystem>. then use /nstack:why to find out why it broke recently.`
- `/nstack:nstack-flow read the decision log, find what's done on this branch, and continue. don't redo finished work.`

## Build

- Bug: `/nstack:nstack-flow <symptom>. repro first, then fix and verify.`
- Bug in an app: `/nstack:nstack-flow repro this with /verify-<app>. if it repros on main, fix it and show me a video as proof.` Use the project's actual verification skill command.
- Bug with a cheap test: `/nstack:nstack-flow repro <bug> first. if there's a cheap test path, /nstack:tdd it. then fix and rerun.`
- Feature: `/nstack:nstack-flow add <behavior>. <current output> stays byte-identical. verify both.`
- Refactor: `/nstack:nstack-flow move <code> into one module, zero behavior change. record the current output first and prove it's unchanged after.`
- Perf: `/nstack:nstack-flow <operation> takes <time> on <fixture>. trace it, fix the measured cause, show me before and after.`

## Design and plan

- `/nstack:nstack-flow compare a few scratch designs for <feature>. keep diagnostic-only reproductions outside the product tree. propose any product prototype separately for approval.`
- `/nstack:nstack-flow we need <feature>. /nstack:architect it for design only, and answer open questions with diagnostic-only reproductions outside product source. let me review before proceeding.`
- `/nstack:nstack-flow draft a tutorial in scratch for how i would use <new package> first. then explain why it beats the current one.`
- `ask /nstack:candidate-graft for a second opinion on this thread and our approach.`
- `/nstack:architect with checkpoint: design <change>. stop and show me before implementing.`

## Review and deliver

- `/nstack:review-panel the whole branch, but skeptically. don't change anything yet. no nitpicks unless it's a real bug or regression.` Read the dismissals too.
- `/nstack:swarm check every package under <dir> against its check script. one worker per package. one report.`
- `/nstack:nstack-flow finish <change> as a draft pr. small ordered commits, evidence in the description.` Publication stays draft-only.
- `/nstack:nstack-flow babysit <repo>#<pr> for 20 minutes. check CI and reviews; propose uncovered fixes. do not post comments.` Marking ready and auto-merge remain manual. Merging remains manual outside [Shipping](../../nstack-flow/playbooks/shipping.md). Observation does not grant fixing or rerun authority.

## Away and back

- `/nstack:nstack-flow im going to bed. implement <goal> autonomously, without the default sign-off checkpoint, in a fresh worktree off <base>. done means <checks>. keep a decision log. don't ask me before committing. stop after 30 minutes or on a blocker.` The explicit scoped implementation grant waives the default checkpoint, not stepping away. The matching method remains selected; recurring wakeups use the client's native scheduling instructions.
- `/nstack:nstack-flow multi-phase-plan <migration>. plan only, with unit dependencies and evidence checks.`
- `/nstack:nstack-flow orchestrate the approved <plan-path>, at most two workers. local verified commits only.`
- `/nstack:nstack-flow pause-safely. preserve dirty files and proof, then write a pickup handoff.`
- `/nstack:nstack-flow session-pickup from <handoff-path>. reconcile actual authority and current workspace before continuing.`
- `/nstack:nstack-flow worktree-cleanup. preview targets only; do not remove anything without exact approval.`
- `/nstack:show-me-your-work catch me up on what you did last night.` Read its Attention section first.
