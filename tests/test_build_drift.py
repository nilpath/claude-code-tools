"""Validate fresh source output without changing the installation snapshot."""

from pathlib import Path
import os
import shutil
import subprocess
import sys

import pytest
from buildkit.build import build
from buildkit.native import NATIVE_TARGETS
from buildkit.validate import validate_sources
from paths import RENDERED_ROOT

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_generated_tests_use_a_fresh_temporary_tree():
    assert not RENDERED_ROOT.is_relative_to(REPO_ROOT)
    assert (RENDERED_ROOT / "dist/claude/plugins/git-tools/skills/git-commits/SKILL.md").is_file()


@pytest.mark.native_compiler
def test_repository_native_runtimes_are_packaged(tmp_path):
    modules = sorted((REPO_ROOT / "src/plugins").glob("*/runtime/go.mod"))
    if not modules:
        pytest.skip("No repository plugin declares a native runtime")

    build(REPO_ROOT, out_root=tmp_path)
    for module in modules:
        plugin = module.parents[1].name
        installs = list(RENDERED_ROOT.glob(f"dist/*/plugins/{plugin}"))
        assert installs, f"No installation for {plugin}"
        for install in installs:
            binaries = tmp_path / install.relative_to(RENDERED_ROOT) / "bin"
            for name in ["nstack", *(f"nstack-{target}" for target in NATIVE_TARGETS)]:
                path = binaries / name
                assert path.is_file() and not path.is_symlink() and path.stat().st_size > 0
                assert path.stat().st_mode & 0o777 == 0o755


def test_preview_contains_source_only_changes_and_preserves_committed_output(tmp_path):
    shutil.copytree(REPO_ROOT / "src", tmp_path / "src")
    (tmp_path / "tests").mkdir()
    shutil.copy(REPO_ROOT / "tests/paths.py", tmp_path / "tests/paths.py")
    source = tmp_path / "src/plugins/git-tools/skills/git-commits/SKILL.md.j2"
    source.write_text(source.read_text() + "\nFresh source-only guidance.\n")
    relative = "dist/claude/plugins/git-tools/skills/git-commits/SKILL.md"
    committed = tmp_path / relative
    committed.parent.mkdir(parents=True)
    committed.write_text("Released installation snapshot.\n")
    script = (
        "from paths import RENDERED_ROOT\n"
        f"print((RENDERED_ROOT / {relative!r}).read_text().splitlines()[-1])\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script], cwd=tmp_path, text=True, capture_output=True,
        env={**os.environ, "PYTHONPATH": str(tmp_path / "tests") + os.pathsep
             + str(REPO_ROOT / "tools/buildkit/src")},
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == "Fresh source-only guidance.\n"
    assert committed.read_text() == "Released installation snapshot.\n"


def test_sources_are_valid():
    errors = validate_sources(REPO_ROOT)
    assert not errors, "\n".join(errors)
