# Fetch a bundled file from trunk

[Installed launcher](../../../bin/nstack), command `fetch-nstack-trunk`.
Prints one bundled nstack file from the marketplace `main` branch.
Requires an authenticated `gh`, but neither Python nor Go.

## Run

```bash
"${CLAUDE_PLUGIN_ROOT}/skills/nstack-flow/../../bin/nstack" fetch-nstack-trunk --harness claude <path under plugins/nstack>
```

The path is relative to `plugins/nstack/`, such as `skills/swarm/SKILL.md`. The
file goes to stdout. Resolve the launcher relative to this installed skill, not
the working directory. If a saved plan calls `python3 ".../fetch_nstack_trunk.py"`,
replace that part with the quoted launcher path above followed by `fetch-nstack-trunk`.
Keep the harness, path, hostname and `main` ref unchanged. On a fetch failure,
the command exits 1 and prints one JSON object to stderr. If a read fails,
stop. Do not substitute another ref or a local copy.

## Fix bad credentials

An invalid `GH_TOKEN` or `GITHUB_TOKEN` can take precedence over a working saved
`gh` login. After a `401`, the command reports `bad_credentials`, the names of the
variables that are set (never their values), and `saved_login`, the result of
checking the saved login without them.

If `saved_login` is the account you intend to use, rerun with
`--ignore-env-token`. That option removes both variables for that one call. Do
not guess which tool set them.
