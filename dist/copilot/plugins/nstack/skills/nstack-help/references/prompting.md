# Word the prompt

A prompt states the intent and the check for done. The playbook supplies the steps, so a few plain sentences beat a spec.

Code-changing workflows propose and stop for approval by default. The [sign-off contract](../../nstack-flow/references/sign-off.md) owns consent, preparation limits, and continuation. Read it before advising on those boundaries.

## Put in

- The goal. Say what is wrong or what the user wants.
- The done check. It can pass or fail. "Make it better" and a duration are not checks.
- The proof to show. Ask for the real command output, a video of the flow, the stored value, or a before and after number.
- What the user already knows. A symptom, a repro step, a log, or a link saves the agent a search.
- The real constraints. "repro first", "don't change any code yet", "zero behavior change", and "let me review before proceeding" each change what the agent does.

## Leave out

- The how. Say what to achieve, and leave the agent room to find a better way.
- A list of skills or steps. A hand-written order drops or reorders steps the playbook keeps. Name a skill only to override one choice.
- The user's theory of the cause, until the agent restates the problem. A stated guess narrows the search.

## Load the context first

- For a noisy report, ask the agent to restate the underlying issue in its own words and in plain English before it does anything else. A misreading shows up before any code exists.
- In a fresh chat, bring the earlier work on the topic or a decision log. Old chats hold context that the new agent lacks.
- Before a change to unfamiliar code, ask `/nstack:how` for the mechanics and `/nstack:why` for the reasons. An agent with no traced model fixes the symptom at the first plausible spot.
- Ask the agent to make the case for a choice, as in "convince me it fixes the cause and not the symptom". A case is easier to check than a summary.

## Design before the plan

- Never take the first design. Compare scratch designs or disposable diagnostic-only reproductions first. Product prototypes, scaffolds, and production candidates need covering approval or an explicit grant, even in another worktree.
- Let those scratch artifacts answer the open questions. Don't review an abstract plan adversarially, because reviewers invent risks that never happen.
- For a shared package or API, ask for a scratch README or tutorial first, then work back to the code. The doc becomes the target the agent checks itself against.
- Ask for the plan only after the design is settled. Each step of the plan ends in a check.

## Follow up short

- Short follow-ups work when the chat holds the task. "Do it" can approve the displayed proposal when unambiguous. "Continue" alone is not a substitute for recovering matching authority under the sign-off contract.
- Start with "new task" when the subject changes. Otherwise the workflow treats the message as the next step.

## Before stepping away

- Say when you are stepping away. That alone does not waive sign-off. To authorize implementation without the default checkpoint, explicitly grant it for a stated scope, such as "implement this migration autonomously."
- Write done as checks every iteration can run, with a budget. Explicit methods remain selected when you step away. nstack provides bounded active-session work and explicit pickup, not a persistent daemon. For recurring wakeups, give the native `/every` or `/schedule` capability the done predicate.
- Ask for a fresh worktree off a named base.
- Pre-answer what the agent would stop for, such as "don't ask me before committing".
- Ask for a decision log to audit later.
- Give an exit: "if you're truly stuck after a few hours, stop and write up why".
- nstack still pauses for irreversible writes and stops delivery at a draft pull request unless explicitly asked to land through Shipping; stepping away does not authorize a merge.

## Steer in one line

- Restate the goal: "i said the goal is to repro. i did not ask for a fix yet."
- Name the principle: "apply prove it works. show me the real output, not the build log."
- A principle name works because the agent already read the rule. Its reply names the decision the rule changed.
