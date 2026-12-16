"""fetch_nstack_trunk.py contract tests. gh is a temporary fake on PATH."""

import json
import os
import subprocess
import sys
from pathlib import Path
from paths import ROOT

SOURCE = (
    ROOT
    / "src/plugins/nstack/skills/nstack-flow/scripts/fetch_nstack_trunk.py"
)
FAKE_GH = """#!/bin/sh
if [ -n "$GH_TOKEN" ]; then echo "HTTP 401: Bad credentials" >&2; exit 1; fi
if [ "$1" = "auth" ]; then echo "  ✓ Logged in to github.com account octo (keyring)"; exit 0; fi
echo "$@"
"""


def run(tmp_path, *args, **env):
    gh = tmp_path / "gh"
    gh.write_text(FAKE_GH)
    gh.chmod(0o755)
    base = {k: v for k, v in os.environ.items() if k not in ("GH_TOKEN", "GITHUB_TOKEN")}
    full_env = {**base, "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}", **env}
    return subprocess.run(
        [sys.executable, str(SOURCE), "--harness", "copilot", *args],
        env=full_env, capture_output=True, text=True,
    )


def test_fetches_trunk_path(tmp_path):
    result = run(tmp_path, "skills/swarm/SKILL.md")
    assert result.returncode == 0
    assert "dist/copilot/plugins/nstack/skills/swarm/SKILL.md?ref=main" in result.stdout


def test_bad_credentials_reports_saved_login_without_leaking_the_token(tmp_path):
    result = run(tmp_path, "skills/swarm/SKILL.md", GH_TOKEN="secret-value")
    error = json.loads(result.stderr)
    assert result.returncode == 1 and error["error"] == "bad_credentials"
    assert error["env_tokens_set"] == ["GH_TOKEN"]
    assert "octo" in error["saved_login"] and "--ignore-env-token" in error["hint"]
    assert "secret-value" not in result.stderr


def test_ignore_env_token_drops_the_token_variables(tmp_path):
    result = run(tmp_path, "skills/swarm/SKILL.md", "--ignore-env-token", GH_TOKEN="secret-value")
    assert result.returncode == 0


def test_rejects_paths_outside_plugin(tmp_path):
    assert run(tmp_path, "../x").returncode == 1
