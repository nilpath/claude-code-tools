# Release a plugin

Merge ordinary source changes first. Then run `make release` to start the **Prepare release**
workflow on `main`. A GitHub App that you set up once opens a non-draft PR with
the version bump, changelog, and generated files. Review and approve the PR.
After CI passes and the approved tree matches a trusted rebuild, the App
squash-merges the PR. GitHub Actions tags the squash and publishes one plugin
release. For nstack only, that release includes four runtime assets.

## Set up releases

Before you deploy the release scripts and workflows to `main`, finish every
release PR that a person opened. The new workflow handles only PRs that the App
opens. Pause production releases until you complete the setup and test recovery.

Install the declared dependencies:

```sh
make install
```

The Make targets use `~/.virtualenvs/nilpath-marketplace` by default. Set
`VENV=/path/to/environment` to use another environment. The dependencies include
git-cliff 2.13.1 and editable buildkit. CI uses Python 3.11 and uv 0.12.23.

A repository admin completes these steps once. No script changes these settings.

1. Register a private GitHub App with webhooks disabled. Install it only on this
   repository. Grant **Contents** and **Pull requests** read and write access so
   that the App can push the release commit, open the PR, and squash-merge it.
   Grant no workflow-editing permission and no ruleset bypass. If the workflow
   needs broader App permissions, stop and review the design instead.
2. Create a `release` environment and limit its deployment branches to `main`.
   Add no required reviewers. The PR approval is the only human approval.
3. Set the repository variables `RELEASE_APP_ID` to the App ID and
   `RELEASE_APP_BOT` to the App's `<app-slug>[bot]` login. Add the App's private
   key to the `release` environment as the secret `RELEASE_APP_PRIVATE_KEY`.
   Record the App's permission names and installation scope, never secret values.
4. In the `main` ruleset, require `pr-title` and `test-static` from **GitHub Actions**.
   Require branches to be up to date before merging. Require one approval,
   including approval of the latest push. Allow only squash merges.
   Keep `release-ready` optional until you see GitHub Actions report it on
   both ordinary and release PRs. Then require it from **GitHub Actions** before
   relying on the exact-tree and approval checks to prevent an early manual merge.
5. Test dispatch, CI, approval, and recovery in a separately authorized
   disposable repository. Then allow real release requests.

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

The **PR readiness** workflow reports the `release-ready` commit status for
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

`BUMP` accepts `major`, `minor`, or `patch`. The command checks that fetched
`origin/main` contains `tools/reconcile_release.py` and a valid plugin version,
so it works only after the deploy. It then uses your `gh` login, which needs
permission to run workflows here, to start `release.yml` on `main` and prints a
link to the workflow's runs. It never pushes a branch or changes your current
branch, index, or uncommitted files.

1. Open **Prepare release** and find your plugin and bump. Its summary links the release PR.
2. Inspect the PR's version, changelog, current-version README fields, and
   installation files for each client.
3. Approve the PR's latest commit, before or after CI finishes. Do not merge the
   PR, convert it to a draft, or push to its branch. For nstack, approval also
   authorizes public distribution of all four runtime executables.
4. After the App squash-merges the PR, inspect the squash commit, the
   `<plugin>/v<version>` tag, and the published release. Do not publish other
   draft releases by hand.

### Follow a release in Actions

**PR readiness** checks ordinary PRs. It skips the App's release PRs because only
**Release publication** can report `release-ready` for a prepared release.
**Release review** signals a submitted, edited, or dismissed review. A green
signal does not mean the reviewer approved the release.

Filter Actions by **Release publication**. The title says what triggered the
run. Open its summary to see what the run did.

| Run title | What to look for |
|---|---|
| `CI finished · release/nstack-v0.5.0` | **Waiting** names the missing requirement. No retry is needed while waiting for approval. |
| `Review finished · release/nstack-v0.5.0` | **Published and verified** links the release and identifies the squash commit. |
| `Check after merge · PR #84` | **Verified existing release** confirms the release was already public. If publication stopped after squash, this run can finish it instead. |

CI and review can finish in either order. Both trigger the same checks on
`release/**` branches. The merge also triggers a check so recovery works even
if the earlier run stopped. A green run can mean **Waiting**. On failure,
inspect the failed step and follow the recovery instructions below.

Only a human with the **Maintain** or **Admin** repository role can approve a
release. The workflow checks GitHub's `role_name` directly. Write, custom roles,
and missing role names do not qualify, regardless of `permission`.

The approval must cover the current head after the final push, while the PR is
open. Only each reviewer's latest decision by submission time applies. A later
comment does not replace an approval, and a dismissed approval does not count.
A human with Write, Maintain, or Admin permission can still block the squash by
requesting changes, even when another reviewer approved.

Do not add features, tooling changes, or hand-edited generated content to a
release PR. Merge those separately first. The release check accepts only one
version bump and its exact derived files, whatever the branch name.

Preparation renders all plugin metadata into a temporary directory, then copies
only the selected plugin's client directories and registry entries into the PR.
It compiles native code only for that plugin, so an unrelated plugin's pending
runtime needs no Go and changes no promoted files. Other plugins' installed bytes
and versions stay unchanged even if their sources have pending changes, and
marketplace metadata is preserved. The new release section goes below the
changelog's heading and introduction, above the unchanged history.

The notes cover selected-plugin and shared-rendering changes since the previous
plugin-version tag. Before the first tag, `.release/baselines.toml` supplies the
reviewed historical anchor. It is not a second version authority.

This command does not support marketplace-metadata releases, unanchored initial
releases, or multi-plugin batches.

### Verify and recover an nstack runtime

PR checks build offline. After approval and CI, `reconcile` rebuilds from the
protected base, including each client's hourly schedule, and compares the entire
candidate tree. Each generated `bin/` contains only the executable `nstack`
launcher, pinned to the plugin version and each target's SHA-256. Release preparation
removes the old executable siblings only from the selected plugin's trees.
Missing runtime targets block readiness. `release-ready` does not guarantee
that downloads are available: a new installation can see a 404 between the
squash and publication.

After the squash, the workflow stages the four raw `nstack-<target>` assets on
the `nstack/v<version>` draft alongside the reviewed notes. It requires all four
uploaded SHA-256 digests to match the trusted rebuild before publishing. The
launcher downloads from `releases/download/nstack/v<version>/nstack-<target>`.
Each version gets its own files even if their bytes match a previous version.

Look for four `verified` records in the **Release publication** job log, each with an anonymous
download URL and SHA-256. The job retries download failures for up to 60 seconds
per asset. A digest mismatch fails immediately. Re-run the failed job, not
`make release`. It uploads only missing files to a matching draft. Published
releases are verify-only.

If GitHub returns HTTP 502 during upload, it can leave an empty `starter`
placeholder. On a rerun, the workflow checks the exact nstack draft, tag,
approval and asset identity again. It can delete only that unchanged,
zero-byte placeholder by ID, then rereads the draft before uploading the
trusted bytes. Conflicting, duplicate or malformed assets stop recovery.
Never delete a completed upload, overwrite an asset or move a tag.

## Recover a failed release

### Replace a stale request

If `main` advances or someone pushes to the release branch before the squash,
retrying the job cannot fix the stale PR. Start a new request:

1. Close the PR, if one exists.
2. Confirm that the `release/<plugin>-v<version>` branch holds no work to keep,
   then delete the remote branch. Closing the PR does not delete it, and a new
   dispatch refuses a branch that still points at a closed PR's head.
3. Run `make release` again. Do not rebase generated output by hand.

### Re-run before the squash

Fix the reported problem, then use GitHub Actions' **Re-run jobs** on the failed
run. Do not run `make release` again. A dispatch re-run keeps its original `main`
commit and reuses the App's branch or PR when their files match, so a lost push
or PR response never creates a second release commit. A run that waits for
approval or CI does not fail, so it needs no re-run.

### Re-run after the squash

Do not run `make release` again. The version bump is already on `main`, so a
new request would bump the version again. Fix the reported problem and select
**Re-run jobs** on the failed run.

The workflow checks the approval, CI results, repository rules, and generated
files again. It verifies that the App created the squash commit and that its
only parent is the original `main` commit. If a person merged the PR, the
workflow refuses to tag or publish the release. If the pre-merge approval or
CI results no longer qualify, the run fails with
`Release is already squashed but publication is blocked`.

GitHub can reject a release on a historical commit whose workflows differ from
`main`. The workflow never retries with a newer commit or broader credentials.

## Trust and verification

Release jobs use code from `main`. They never check out the release PR or
restore its caches or artifacts. `open_release_pr` uses the commit at the tip
of `main` when the workflow started.

The read-only `resolve` job runs after a release PR merges or a CI or review
workflow finishes. `release-review.yml` signals a review change without
checking out code. `resolve` skips forks, branches outside `release/`, and
manual or push-triggered CI runs. For a workflow event, it verifies the
workflow ID, event type, repository, branch, and head commit. If the run lists
no PR, `resolve` looks up the branch and head commit. Exactly one App PR must
match. Closed, unmerged PRs do not trigger release work.

`reconcile` checks out the release commit's parent, reads the release commit
only as Git data, and compares its files with a fresh render. It acts only on
the head and base that `resolve` found and stops if either changed. GitHub has
no transaction that covers the squash, tag, and publication, so `reconcile`
rereads the live PR, reviews, CI, `main`, and the `main` rules before each write
and rechecks the tag and release text just before publication. The App's token
squash-merges the approved head without auto-merge. The workflow's
`GITHUB_TOKEN` posts `release-ready` just before the squash, then tags and
publishes. A new change request or dismissed approval stops the next write but
does not undo an earlier one. `reconcile` jobs for one PR never overlap, and a
new one never cancels a running one.

CI counts only from a `ci.yml` `pull_request` run on the release head and base
whose `pr-title`, `test-static`, and `exact-release / verify` jobs succeed. A
missing run or a run waiting for workflow approval does not count. After a
partial re-run, each required job's latest attempt counts, and a failed latest
run or job never falls back to an older success. After the squash, only the
latest run created before the merge counts, with its last attempt that started
before the merge. Each required job must have completed before the merge, by the
job's completion time, not the run's changing `updated_at`.

The `main` rules must still require setup step 4's status checks, up-to-date
branches, and approvals. Every required check must come from GitHub Actions,
integration ID `15368`, and be `pr-title`, `test-static`, `release-ready`, or
`exact-release / verify`. Any other required check or source stops releases.

Tags use `<plugin>/v<version>`, point at the PR's `merge_commit_sha`, and do not
trigger preparation. Before the squash, an existing tag or release with the
target name stops the request. After the squash, the workflow accepts a tag only
at that commit and never moves one. It reuses a release only when the tag,
target, name, notes and expected assets match, with no prerelease flag, and it
publishes a matching draft. An edited draft or release stops recovery, and
drafts for other tags stay untouched.

The App pushes one release commit whose only parent is the dispatch's `main`
commit. The push uses `--force-with-lease=refs/heads/<branch>:`, so Git creates
the branch only if it does not exist and never replaces history. Because commit
authorship does not prove who pushed, the repository activity log must show the
App creating the branch, from forty zeros to the release commit, before the PR
opened. A later push, even of the same SHA, or a missing entry stops the request.
`open_release_pr` checks this before it reuses a branch or opens a PR. After the
squash, `reconcile` ignores log entries from after the merge.

The release tests need no GitHub App. Run them locally:

```sh
export PATH="${VENV:-$HOME/.virtualenvs/nilpath-marketplace}/bin:$PATH"
export PYTHONPATH="$PWD/tools/buildkit/src"
pytest tests/test_simple_release.py tests/test_ci_suites.py
make test-static-no-go
```

These tests use disposable local Git repositories, git-cliff, and a fake GitHub
API. They do not prove GitHub event delivery, token permissions, ruleset
enforcement, or real publication. Setup step 5 covers those.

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
shared non-native preview does not compile native code. Native tests preseed
temporary caches from the build or use a local curl substitute. A newly built
version need not be public yet. For recovery on a released installation, follow
[First use and offline recovery](../src/plugins/nstack/README.md#first-use-and-offline-recovery).

Before replacing a Python command, compare bytes and Git modes from cold builds
on two independent runners. Install and run the binary in each supported client
on each proposed platform. [`NATIVE_TARGETS`](../tools/buildkit/src/buildkit/native.py)
lists build targets, not verified platforms. Stop if signing changes the bytes.
Record permissions, quarantine behavior, runtime performance, repository growth,
and runner costs for review. Include screenshots and a video.
