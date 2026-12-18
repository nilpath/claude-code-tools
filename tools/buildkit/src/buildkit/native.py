"""Reproducible, offline native builds from the selected source checkout."""

from __future__ import annotations

from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

NATIVE_TARGETS = ("darwin-arm64", "darwin-amd64", "linux-arm64", "linux-amd64")


def runtime_pins(artifacts: dict[str, bytes]) -> dict[str, str]:
    if artifacts.keys() != set(NATIVE_TARGETS) or not all(artifacts.values()):
        raise ValueError("Expected one nonempty runtime for every native target")
    return {target: sha256(artifacts[target]).hexdigest() for target in sorted(artifacts)}


def go_version(module: str) -> str:
    versions = re.findall(r"(?m)^go (1\.\d+\.\d+)\s*$", module)
    if len(versions) != 1:
        raise ValueError("runtime/go.mod must declare one exact Go patch version")
    return versions[0]


def compile_native(runtime: Path, schedules: dict[str, str]) -> dict[str, bytes]:
    version = go_version((runtime / "go.mod").read_text())
    compiler = shutil.which("go")
    if compiler is None:
        raise ValueError(f"Native build requires Go {version}")
    with tempfile.TemporaryDirectory(prefix="nilpath-native-") as directory:
        scratch = Path(directory)
        environment = {
            "PATH": os.defpath, "HOME": str(scratch), "TMPDIR": str(scratch),
            "GOCACHE": str(scratch / "cache"), "GOPATH": str(scratch / "gopath"),
            "GOENV": "off", "CGO_ENABLED": "0", "GOWORK": "off",
            "GOTOOLCHAIN": "local", "GOPROXY": "off", "GOSUMDB": "off",
            "GOFLAGS": "", "GOEXPERIMENT": "", "GOAMD64": "v1", "GOARM64": "v8.0",
            "LC_ALL": "C", "TZ": "UTC", "SOURCE_DATE_EPOCH": "0",
        }

        def go(*args: str) -> str:
            process = subprocess.run(
                [compiler, *args], cwd=runtime, env=environment,
                capture_output=True, text=True,
            )
            if process.returncode:
                raise ValueError(f"Native build failed: {process.stderr.strip()}")
            return process.stdout

        actual = go("env", "GOVERSION").strip()
        if actual != f"go{version}":
            raise ValueError(f"Native build requires go{version}, found {actual}")
        flags = "-buildid=" + "".join(
            f" -X 'main.scheduleHourly{client.title()}={value}'"
            for client, value in sorted(schedules.items())
        )
        artifacts = {}
        decoder = json.JSONDecoder()
        for target in NATIVE_TARGETS:
            environment["GOOS"], environment["GOARCH"] = target.split("-")
            dependencies = go("list", "-mod=readonly", "-buildvcs=false",
                              "-deps", "-json", "./cmd/nstack")
            while dependencies.strip():
                package, end = decoder.raw_decode(dependencies.lstrip())
                if not package.get("Standard") and not package.get("Module", {}).get("Main"):
                    raise ValueError(f"Native runtime must be stdlib-only: {package['ImportPath']}")
                dependencies = dependencies.lstrip()[end:]
            output = scratch / f"nstack-{target}"
            go("build", "-mod=readonly", "-buildmode=exe", "-trimpath", "-buildvcs=false",
               "-ldflags", flags, "-o", str(output), "./cmd/nstack")
            artifacts[target] = output.read_bytes()
        return artifacts


def install_native(artifacts: dict[str, bytes], plugin_dir: Path, version: str) -> list[Path]:
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
        raise ValueError("Expected a numeric plugin version for the native launcher")
    output = plugin_dir / "bin"
    output.mkdir(parents=True, exist_ok=True)
    pins = runtime_pins(artifacts)
    cases = "\n".join(f"    {target}) digest={digest} ;;" for target, digest in pins.items())
    template = Path(__file__).with_name("nstack.sh").read_text()
    path = output / "nstack"
    path.write_text(template.replace("@VERSION@", version).replace("@PINS@", cases))
    path.chmod(0o755)
    return [path]
