from functools import cache
from pathlib import Path
from tempfile import TemporaryDirectory

from buildkit.build import build
from paths import ROOT


@cache
def _native_preview() -> TemporaryDirectory:
    preview = TemporaryDirectory(prefix="nilpath-nstack-native-")
    build(ROOT, out_root=Path(preview.name), native={"nstack"})
    return preview


def native_plugin_dir(client: str) -> Path:
    return Path(_native_preview().name) / "dist" / client / "plugins/nstack"
