# Plan checker

[Installed launcher](../../../bin/nstack), command `check-plan`. Validate the checklist produced by
[Multi-phase plan](../playbooks/multi-phase-plan.md) without executing it.
This command requires neither Python nor Go.

## Run

Use the launcher from this installation. Keep the project working directory.

```bash
"${CLAUDE_PLUGIN_ROOT}/skills/nstack-flow/../../bin/nstack" check-plan <plan.md>
```

The first argument is the plan path; additional arguments are ignored. This
checker does not have a `--help` option. It reads the plan without modifying it.

## Checks and results

The checker validates lexical Markdown structure, not the meaning of the plan.
It checks heading and sub-block order, evidence checkboxes, ten live lanes,
performance items, review-gate fields, the rendered audit-cadence marker and
selected prose rules. Fenced examples are excluded from structural checks;
literal marker searches still inspect raw section bodies.

Stdout contains each PR's checkbox counts and a final problem count. Stderr
contains accumulated `<file>:<line>: <problem>` diagnostics.

| Exit | Meaning |
| --- | --- |
| 0 | No validation problems |
| 1 | Validation problems found |
| 2 | Missing plan path |

A missing argument still prints the historical Python usage line for compatibility.
A file-read failure prints the operating system error on stderr instead of a
Python traceback; it produces no report. Fix the reported problems and rerun before handing back the plan.
A passing result does not execute verification, prove dependency correctness
or authorize implementation.
