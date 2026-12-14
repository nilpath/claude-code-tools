"""Disposable native source used only by packaging and release tests."""

from pathlib import Path
import shutil

FIXTURE = Path(__file__).parent / "fixtures/native/runtime"


def add_runtime(root: Path, plugin: str) -> Path:
    runtime = root / "src/plugins" / plugin / "runtime"
    shutil.copytree(FIXTURE, runtime)
    return runtime
