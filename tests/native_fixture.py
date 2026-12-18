from hashlib import sha256
from pathlib import Path
import platform
import shutil

import yaml

FIXTURE = Path(__file__).parent / "fixtures/native/runtime"
VERSION = yaml.safe_load((Path(__file__).parents[1] / "src/plugins/nstack/plugin.yaml").read_text())["version"]
ARCH = {"aarch64": "arm64", "x86_64": "amd64"}.get(platform.machine(), platform.machine())
HOST = f"{platform.system().lower()}-{ARCH}"


def preseed(home: Path, artifacts: dict[str, bytes], tools: Path | None = None) -> Path:
    if tools:
        for name in ("stat", "id", "sha256sum" if shutil.which("sha256sum", path="/usr/bin:/bin") else "shasum"):
            link = tools / name
            if not link.exists():
                link.symlink_to(shutil.which(name, path="/usr/bin:/bin"))
    content = artifacts[HOST]
    cache = home / ".cache/nstack"
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    binary = cache / f"v{VERSION}-{sha256(content).hexdigest()}"
    if not binary.exists():
        binary.write_bytes(content)
        binary.chmod(0o700)
    return binary


def add_runtime(root: Path, plugin: str) -> Path:
    runtime = root / "src/plugins" / plugin / "runtime"
    shutil.copytree(FIXTURE, runtime)
    return runtime
