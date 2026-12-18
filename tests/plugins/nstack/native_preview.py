from functools import cache
from pathlib import Path
from tempfile import TemporaryDirectory

from buildkit.build import build
from native_fixture import preseed
from paths import ROOT


@cache
def _native_preview() -> tuple[TemporaryDirectory, dict[str, bytes]]:
    preview = TemporaryDirectory(prefix="nilpath-nstack-native-")
    result = build(ROOT, out_root=Path(preview.name), native={"nstack"})
    return preview, result.artifacts["nstack"]


def native_plugin_dir(client: str) -> Path:
    return Path(_native_preview()[0].name) / "dist" / client / "plugins/nstack"


def seed_runtime(home: Path, tools: Path | None = None) -> Path:
    return preseed(home, _native_preview()[1], tools)
