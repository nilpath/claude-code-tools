"""Package the real nstack runtime with its product compiler pin."""

import pytest

from buildkit.build import build
from buildkit.native import NATIVE_TARGETS
from paths import ROOT


@pytest.mark.native_compiler
def test_nstack_native_runtime_is_packaged(tmp_path):
    if not (ROOT / "src/plugins/nstack/runtime/go.mod").is_file():
        pytest.skip("The nstack plugin does not declare a native runtime")

    build(ROOT, out_root=tmp_path, native={"nstack"})
    for harness in ("claude", "copilot", "codex"):
        binaries = tmp_path / "dist" / harness / "plugins/nstack/bin"
        for name in ["nstack", *(f"nstack-{target}" for target in NATIVE_TARGETS)]:
            path = binaries / name
            assert path.is_file() and not path.is_symlink() and path.stat().st_size > 0
            assert path.stat().st_mode & 0o777 == 0o755
