# Release a plugin

Merge ordinary source changes first. `make release` dispatches the protected-main
Release workflow. Its summary links a fully prepared, non-draft PR authored by the
release App. Inspect the notes and installation files, then approve the final push
once. After exact CI passes, the App requests a squash under normal rules.
The workflow tags and publishes only that plugin's release at the exact squash SHA.
No runner waits for a human.

## Set up releases

Deploy the release scripts and workflows to `main` before using the command.
The command checks fetched `origin/main`, not an unmerged local implementation.
Use an existing `gh` login with permission to dispatch Actions workflows.
The local command never pushes a release branch.

Install the declared dependencies:

```sh
make install
```

The Make targets use `~/.virtualenvs/nilpath-marketplace` by default.
Set `VENV=/path/to/environment` to use another environment.
The dependency declarations supply git-cliff 2.13.1 and editable buildkit.
CI uses Python 3.11 and uv 0.12.23.

Complete this one-time admin setup before enabling release requests. These are
instructions, not changes made by the scripts.

1. Finish legacy human-authored release PRs. Freeze production release requests
   during cutover. The new finalizer deliberately refuses those PRs.
2. Register a private GitHub App with webhooks disabled. Install it only on this
   repository. Grant **Contents** and **Pull requests** read and write access.
   Grant no workflow-editing permission and no ruleset bypass.
3. Create the `release` Actions environment. Restrict it to protected `main`.
   Do not add a second environment reviewer gate.
4. Set repository variables `RELEASE_APP_ID` to the App ID or client ID accepted
   by `actions/create-github-app-token`, and `RELEASE_APP_BOT` to its exact
   `<app-slug>[bot]` login. Set the environment secret `RELEASE_APP_PRIVATE_KEY`.
   Record permission names and installation scope, never secret values.
5. Require `pr-title`, `test-static`, a strictly up-to-date branch, one human
   approval, approval of the latest push, and squash merging on `main`.
   Observe the readiness reporter on ordinary and release PRs before adding
   required `release-ready` from the **GitHub Actions** integration.
6. Verify dispatch, CI, review wakeups, and recovery in a separately authorized
   disposable repository before unfreezing production requests.

The App token pushes the complete prepared commit, opens the PR, and requests
the expected-head squash. It never approves its own PR. The Actions token reports
readiness and tags and publishes the matching release. No admin bypass or
persistent auto-merge setting is used. A missing or approval-required CI run is
not a passing check. If these operations need broader App permissions, stop and
review the design rather than granting them.

## Develop an ordinary change

1. Edit shipping sources under `src/`.
2. Run `make test-static`.
3. Commit sources without version bumps or generated installation files.

`make check` validates sources. Tests inspect a fresh temporary build, so pending
source changes do not require changing committed `dist/`.
The low-level `nilpath-build check` compares all committed output with a full
fresh build. It is not the ordinary PR gate or a per-plugin release check.
Likewise, `make build` is a full render, not the release command.

CI validates the PR title, checks generated paths, and runs common static tests
on every PR. `tools/ci_suites.py` selects additional suites from the changed
paths, including both sides of renames. Each plugin has a callable workflow
under `.github/workflows/` and tests under `tests/plugins/<plugin>/`. Buildkit
has its own workflow. Changes to git-tools or documentation sources also run
engineering-workflow, which uses both. Shared renderer, harness, test setup,
or unknown paths select all suites; a manual run selects all suites too.
The required `test-static` job fails if a selected suite fails, is cancelled,
or does not run. Do not register the individual, intentionally skippable
workflows as required checks.

The generated-file guard covers `dist/`, `.claude-plugin/marketplace.json`,
`.agents/plugins/marketplace.json`, and `.github/plugin/marketplace.json`.
It rejects additions, deletions, renames, content changes, and mode changes.

The Release workflow also reports an optional `release-ready` commit status for
ordinary PR heads, including fork heads. It reads the live PR base, head, branch,
and changed-file count, then reads every file page and both sides of renames.
It posts success only for an open PR targeting `main` whose head matches the
event and whose changes avoid the generated paths above. Branches named
`release/*` never receive ordinary-head success.

The reporter rechecks the PR snapshot before posting. Missing metadata, incomplete
file lists, more than 3,000 changed files, or API errors fail the reporter without
posting success. Generated changes receive no status. A previous status on an
older commit is not removed.

The reporter runs on PR open, push, reopen, and edit events. It has a separate
per-PR concurrency group and never starts release preparation.
Its token has only PR-read and commit-status-write access. It checks out no code
and uses no GitHub App credentials. The read-only exact-release CI remains
unchanged. Reconciliation reports release success with the same Actions producer.
The reporter does not enable a required status or change repository settings.

Check the guard locally against a fetched base:

```sh
sh tools/check_generated.sh origin/main
```

Use a Conventional Commit PR title, such as
`feat(nstack): add a verification skill`. Allowed types are `feat`, `fix`, `perf`,
`refactor`, `revert`, `docs`, `deps`, `chore`, `ci`, `test`, `style`, and `build`.

```sh
tools/pr_conventions.sh --title "feat(nstack): add a verification skill"
```

The title script also accepts `PR_NUMBER=123 tools/pr_conventions.sh` to fetch a
title through `gh`. Keep the PR title as the squash commit title.
Git-cliff uses commit messages for release notes, not to choose version bumps.

Model-backed tests remain separate. Run `make test-behavioral` with the required
credentials when checking skill behavior. Static CI needs no model credentials.

## Open and review a release PR

Choose one plugin and one semantic-version increment:

```sh
make release PLUGIN=nstack BUMP=minor
```

`BUMP` accepts `major`, `minor`, or `patch`. The command checks fetched
`origin/main` for the deployed App path and selected plugin, then dispatches
`release.yml` on `main`. It reports the workflow page. Select your request's run
there. The run summary contains its prepared PR URL.
Your current branch, index, and uncommitted files stay unchanged.

1. Inspect the PR's version, changelog, current-version README fields, and
   installation files for each client.
2. Approve that final push as a human with repository write, maintain, or admin
   permission. Bot reviews and approval of an older head do not count.
3. Inspect the resulting squash, `<plugin>/v<version>` tag, and published release.
   Do not click Merge or publish another draft.

CI and approval can finish in either order. The last event wakes a short trusted
run that rereads both. A current changes-requested review from an eligible human
blocks the release.
Dismissed approvals do not authorize it. A later comment does not dismiss an
otherwise current approval. Review submission times determine the latest decision,
not review IDs assigned when a pending review began.
The review must identify the exact PR head and follow its recorded branch creation.
Recovery also requires that approval to predate the merge.

Do not add features, tooling changes, or hand-edited generated content to a
release PR. Merge those changes separately before opening the release PR.
The release check accepts only one version bump and its exact derived files.
A branch name alone never permits generated-file changes.

Preparation renders all plugin metadata into a temporary directory, then copies only
the selected plugin's client directories and registry entries into the PR.
It compiles native code only for that selected plugin. An unrelated plugin's
pending runtime does not require Go or affect promoted files.
Other plugins' installed bytes and versions remain unchanged even if their
sources have pending changes. Marketplace metadata is preserved.
The changelog's heading and introduction stay at the top, followed by the new
release section and unchanged historical sections.

The notes use the previous plugin-version tag as their history anchor.
Before the first tag, `.release/baselines.toml` supplies the reviewed historical
anchor. It is not a second version authority.
Notes include selected-plugin and shared-rendering changes, excluding changes
that affect only another plugin. Existing changelog history stays intact.

Marketplace-metadata releases, unanchored initial releases, multi-plugin batches,
and external runtime asset publication are not supported by this command.
Runtime executables remain bundled in the selected plugin's generated trees.

## Recover a failed release

Use GitHub Actions' **Re-run jobs** on the original failed run after resolving
its reported problem. Do not run `make release` again to recover a failure.
A dispatch rerun retains its original `github.sha`, even after main advances.
It reconstructs the original exact tree and adopts only an identical App branch
or PR. A lost push or PR response does not create another prepared commit.
A merged request returns its original PR URL rather than requesting another bump.

If main advances before squash, the request stops. Open a fresh release request
from current main instead of rebasing generated output by hand.

To replace a stale request, close its PR first. Inspect the old release branch
and confirm that its work can be discarded. Remove any retained temporary
worktree if one exists, then delete the old remote release branch before a fresh
dispatch. A closed PR remains part of collision detection. Retrying the same
version requires explicit retirement of the old request, not silent branch reuse.
Closing a PR alone does not delete its branch. The scripts do not delete it.
If a fresh dispatch stops after creating a different exact App head, retrying that
dispatch can adopt the new branch. It cannot adopt a retired PR's old head.

Branch writes use explicit Git ref preconditions. Creation requires an absent
remote branch. There is one prepared App commit directly on the protected base.
No PR-triggered job adds another preparation commit. The empty
`--force-with-lease` precondition creates only an absent branch. It cannot replace
existing history.

Commit authorship alone does not prove who pushed. Repository activity must show
the configured App creating `refs/heads/release/...` from forty zeros to the exact
prepared head before the PR opened. A later push, including a push of the same
SHA, stops the request. Missing activity evidence stops it too. Branch adoption
checks the same evidence before opening a PR. Merged recovery examines activity
through the merge time, so later branch deletion or reuse cannot replace the
original identity.

Tags use `<plugin>/v<version>` and identify the merged PR's `merge_commit_sha`.
They do not trigger preparation. Retrying tagging accepts an existing tag only
when it already points at that merge commit. A conflicting tag fails and is
never moved. A pre-existing target tag or release blocks an unmerged request.
After squash, only a release with that exact tag, target SHA, name, notes,
no assets, and no prerelease flag can be reused. A matching draft is published.
Edited drafts stop recovery. Historical drafts for other tags stay untouched.

The App's merged event and trusted CI or review wakeups use the same per-PR
reconciler without canceling an active write. After a lost squash response or a
failure before publication, rerun by the original PR identity. Recovery rechecks
App provenance, exact reviewed head, eligible human review, CI provenance, one
squash parent, and the protected reconstruction. It uses the PR's actual
`merge_commit_sha`, never a later main tip. A merged state alone is not approval.
Missing authorization after squash fails the job with a publication-blocked
diagnostic. It is not a successful waiting result.

GitHub can reject a release against a historical commit when its workflows differ
from current main. The workflow does not substitute a newer commit or add broader
credentials to work around that failure.

## Trust and verification

Dispatch checks out its captured protected-main commit. A read-only resolver
checks out protected main and verifies the wake's source workflow ID, event,
repository, branch, and exact head. Job conditions skip unrelated main pushes,
manual CI runs, fork runs, and nonrelease branches before allocating a runner.
Closed unmerged requests do not reconcile. The checkout-free `release-review.yml` is only
a signal. The resolver fetches no artifacts and runs no candidate code.
If the source run has no PR association, live same-repository branch and exact-SHA
lookup must identify one App PR. Missing or ambiguous identities stop the run.

Reconciliation is bound to the resolver's base and head. It independently verifies
protected ancestry and rejects a changed head or parent before rendering.
It checks out the original protected parent, not the PR. It reads the
candidate only as Git data and reconstructs the complete tree using the existing
renderer. It restores no candidate caches or artifacts. Only the selected plugin
can require Go. Every release effect rechecks the live PR, main, reviews, and CI.
CI must come from the canonical `ci.yml` PR run for that head and base, with
successful `pr-title`, `test-static`, and `exact-release / verify` jobs.
Partial reruns use the latest execution of each required job, including unchanged
successful jobs from earlier attempts. Recovery selects the latest run created
before merge and requires each effective job to have completed before merge.
It reads historical attempts when a rerun starts after merge. Such a rerun cannot
replace a failed pre-merge attempt or invalidate an earlier successful one.
A mutable run `updated_at` timestamp is not completion evidence. A failed latest
run or required job cannot fall back to an older success.
The reconciler does not wait on its own `release-ready` status.
Rules must require strict freshness and approval of the latest push. Required
checks must name the GitHub Actions integration, ID `15368`. The optional
`exact-release / verify` requirement is supported alongside the two standard
checks and `release-ready`. Unknown check names or producers stop the run for a policy review.
Ordinary PR CI and exact verification remain read-only.

No GitHub transaction covers the review read, squash, tag, and publication.
Normal repository rules still enforce the App's expected-head squash.
The finalizer rechecks the tag and release text immediately before publication.
A concurrent revocation can stop the next effect without undoing an earlier one.

Run the local behavioral checks without a live App:

```sh
export PATH="${VENV:-$HOME/.virtualenvs/nilpath-marketplace}/bin:$PATH"
export PYTHONPATH="$PWD/tools/buildkit/src"
pytest tests/test_simple_release.py tests/test_ci_suites.py
make test-static-no-go
```

These tests use disposable local Git repositories, git-cliff, and fake GitHub
services. They cover ordering, current reviews, exact CI, conflicting identities,
lost responses, stale requests, and merged recovery. They do not prove hosted
event delivery, token permissions, branch rules, or public publication behavior.
Those checks require separate authorization and fixture evidence.

## Verify native packaging

Install the exact Go version in [`tests/fixtures/native/runtime/go.mod`](../tests/fixtures/native/runtime/go.mod).
From the repository root, build and test the fixture in a temporary directory.
The tests leave committed `dist/` and your installed plugins untouched.

```sh
proof=$(mktemp -d)
export PATH="${VENV:-$HOME/.virtualenvs/nilpath-marketplace}/bin:$PATH"
export PYTHONPATH="$PWD/tools/buildkit/src"
pytest -q --basetemp="$proof/build" \
	tools/buildkit/tests/test_buildkit.py tests/test_simple_release.py \
	-k 'native or unrelated_release_never_needs_go'
```

The tests compare file bytes and executable modes across cold builds. They run
each client's `bin/nstack` without Python or Go on `PATH`. Release verification
rejects a changed byte or mode. An unrelated plugin release needs no Go compiler.
To find the fixture launchers after the tests pass, run:

```sh
find "$proof/build" -path '*/first install/dist/*/plugins/nstack/bin/nstack'
```

Use the Go version in `src/plugins/nstack/runtime/go.mod` to run
`pytest -q tests/plugins/nstack/ -m native_compiler`. This checks the packaged
product launcher and runs its config commands with isolated settings. The
shared test preview does not compile native code.

Before replacing a Python command, compare bytes and Git modes from cold builds
on two independent runners. Install and run the binary in each supported client
on each proposed platform. [`NATIVE_TARGETS`](../tools/buildkit/src/buildkit/native.py)
lists build targets, not verified platforms. Stop if signing changes the bytes.
Record permissions, quarantine behavior, runtime performance, repository growth,
and runner costs for review. Include screenshots and a video.
