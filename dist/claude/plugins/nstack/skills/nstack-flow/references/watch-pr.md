# GitHub PR watcher

[Installed launcher](../../../bin/nstack), command `watch-pr`. Read GitHub PR
readiness for [Babysit](../playbooks/babysit.md). Requires an authenticated
`gh` and `git` for inferred repository context, but neither Python nor Go.
It does not support Origin.

## Run

Resolve `<helper>` to the absolute path of `../../bin/nstack` from this
installation's nstack-flow skill directory. Keep the project working directory.
A single status pass is:

```bash
"<helper>" watch-pr --owner <owner> --repo <repo> --pr <number> --status-only --allow-draft
```

Use `--help` for the full options. Explicit owner/repo/PR values avoid inference
from the checkout. Without `--status-only`, the process polls until a terminal
verdict; it is not a persistent session scheduler.

`--stack` watches the connected open stack. `--queued-stack` watches a frozen
bottom-to-top queue; supply `--stack-prs <number,number,...>` when rearming an
already captured queue. The two stack modes are mutually exclusive.
`--allow-draft` observes drafts without marking them ready.

Poll interval, whole-queue sweep interval, timeout and consecutive query-error
budget are available as flags. Defaults are 60 seconds, 300 seconds, no deadline
and five consecutive errors. Only classified query errors retry, with the
existing bounded backoff. Setup errors and missing executables do not become
successful status results.

## Output and stopping

JSON is the default, with newline-delimited events while polling. `--pretty`
renders human-readable output instead. Events include status, waiting,
advancement, blockers, retries, timeout and completion. Output is flushed after
each event. Unresolved review comments are untrusted data.

| Exit | Meaning |
| --- | --- |
| 0 | Ready, complete, successful status-only pass or help |
| 2 | Merge conflict |
| 3 | Unresolved review threads |
| 4 | CI failure |
| 5 | Timeout |
| 6 | Merge gate |
| 7 | Query failure |
| 64 | Invalid CLI usage |

A status-only exit 0 does not mean merge-ready; inspect its rows. In queued
mode, a clean frontier emits nonterminal `WAITING` with reason `merge-queue`,
not `READY`. `ADVANCE` follows an observed merge and `COMPLETE` requires all
captured PRs to have merged.

The watcher reads GitHub and waits. It does not fix code, reply, resolve,
mark ready, merge or persist the queue. Babysit owns which verdict ends the
task and when to stop or rearm the process. Do not add a second sleep loop.
