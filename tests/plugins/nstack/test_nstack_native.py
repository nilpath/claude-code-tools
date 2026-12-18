"""Exercise the pinned launcher with real builds and a local curl substitute."""

import json
import os
import subprocess
import pytest

from buildkit.native import install_native, runtime_pins
from native_fixture import HOST, VERSION
from .native_preview import _native_preview, native_plugin_dir

pytestmark = pytest.mark.native_compiler


def test_nstack_native_runtime_is_pinned():
    pins = runtime_pins(_native_preview()[1])
    for harness in ("claude", "copilot", "codex"):
        path = native_plugin_dir(harness) / "bin/nstack"
        assert list(path.parent.iterdir()) == [path]
        assert path.stat().st_mode & 0o777 == 0o755
        script = path.read_text()
        assert f"/releases/download/nstack/v{VERSION}/" in script
        for target, digest in pins.items():
            assert f"{target}) digest={digest}" in script


@pytest.fixture
def bootstrap(tmp_path):
    artifacts = _native_preview()[1]
    pins = runtime_pins(artifacts)
    asset = tmp_path / "asset"
    asset.write_bytes(artifacts[HOST])
    curl = tmp_path / "curl"
    curl.write_text("""#!/bin/sh
set -eu
test "$1" = -q
while [ "$#" -gt 0 ]; do
    case "$1" in
        --output) shift; output=$1 ;;
        --max-time) shift; timeout=$1 ;;
        --proto) shift; protocol=$1 ;;
        --proto-redir) shift; redirects=$1 ;;
        https:*) url=$1 ;;
    esac
    shift
done
test "$protocol" = '=https' && test "$redirects" = '=https' || exit 1
printf '%s %s\\n' "$timeout" "$url" >> calls
test -z "$(cat)"
echo 'curl stdout'
case "${MODE-}" in
    offline) echo partial > "$output"; exit 28 ;;
    transient) if [ ! -f retried ]; then touch retried; exit 22; fi; cat asset > "$output" ;;
    corrupt) echo broken > "$output" ;;
    *) cat asset > "$output" ;;
esac
""")
    curl.chmod(0o700)
    base = tmp_path / "cache with spaces"
    binary = base / "nstack" / f"v{VERSION}-{pins[HOST]}"
    url = f"https://github.com/nilpath/nilpath-marketplace/releases/download/nstack/v{VERSION}/nstack-{HOST}"

    def run(command, client="copilot", mode="", cache=base, root=None, payload="{}"):
        return subprocess.run(
            [(root or native_plugin_dir(client)) / "bin/nstack", "config", command],
            cwd=tmp_path, env={"HOME": str(tmp_path), "XDG_CACHE_HOME": str(cache),
                               "PATH": f"{tmp_path}:{os.defpath}", "MODE": mode},
            input=payload, capture_output=True, text=True, timeout=35,
        )

    return run, binary, url, tmp_path / "calls"


def test_first_session_and_offline_reuse(bootstrap):
    run, binary, url, calls = bootstrap
    first = run("session-start")
    assert first.returncode == 0, first.stderr
    assert json.loads(first.stdout)["additionalContext"].startswith("nstack panels")
    assert binary.stat().st_mode & 0o777 == 0o700
    for client in ("claude", "copilot", "codex"):
        assert json.loads(run("status", client, "offline").stdout)["client"] == client
    assert calls.read_text().splitlines() == [f"30 {url}"]


def test_mid_session_update_and_rollback_with_identical_bytes(bootstrap, tmp_path):
    run, binary, url, calls = bootstrap
    assert run("session-start").returncode == 0
    updated = tmp_path / "new install"
    install_native(_native_preview()[1], updated, "99.1.2")
    (updated / "plugin.json").write_text('{"name":"nstack","version":"99.1.2"}')
    payload = json.dumps({"toolName": "task", "toolArgs": {
        "agent_type": "nstack:nstack-agent", "description": "[nstack role=implementer] work", "prompt": "work",
    }})
    hook = run("hook", root=updated, mode="transient", payload=payload)
    assert str(updated) in json.loads(hook.stdout)["modifiedArgs"]["prompt"]
    assert json.loads(run("status", root=updated, mode="offline").stdout)["nstack_version"] == "99.1.2"
    assert json.loads(run("status", mode="offline").stdout)["nstack_version"] == VERSION
    assert len(list(binary.parent.iterdir())) == 2
    new_url = url.replace(f"/v{VERSION}/", "/v99.1.2/")
    first, second, retry = calls.read_text().splitlines()
    assert first == f"30 {url}" and second == f"30 {new_url}"
    timeout, target = retry.split()
    assert target == new_url and 0 < int(timeout) <= 29


def test_failed_cold_start_and_direct_retry(bootstrap):
    run, binary, url, calls = bootstrap
    for command in ("hook", "post-tool-failure", "session-start"):
        result = run(command, mode="offline")
        assert result.returncode and not result.stdout
        assert url in result.stderr and str(binary) in result.stderr and "config status" in result.stderr
    failed = calls.read_text().splitlines()
    assert failed[::2] == [f"30 {url}"] * 2
    assert all(0 < int(line.split()[0]) <= 29 for line in failed[1::2])
    assert "SHA-256 mismatch" in run("status", mode="corrupt").stderr
    assert not list(binary.parent.iterdir())
    assert run("status").returncode == 0
    binary.write_bytes(b"#!/bin/sh\necho unexpected\n")
    assert not run("post-tool-failure").stdout
    assert json.loads(run("status").stdout)["client"] == "copilot"
    assert calls.read_text().splitlines() == failed + [f"30 {url}"] * 3


@pytest.mark.parametrize("elapsed", [12, 30])
def test_retry_shares_download_budget(bootstrap, tmp_path, elapsed):
    run, _, url, calls = bootstrap
    clock = tmp_path / "date"
    clock.write_text(f"""#!/bin/sh
if [ -f paused ]; then echo {100 + elapsed + 1}
elif [ -f calls ]; then echo {100 + elapsed}
else echo 100
fi
""")
    clock.chmod(0o700)
    pause = tmp_path / "sleep"
    pause.write_text('#!/bin/sh\ntest "$1" = 1 && touch paused\n')
    pause.chmod(0o700)
    assert run("status", mode="offline").returncode
    expected = [f"30 {url}"]
    if elapsed == 12:
        expected.append(f"16 {url}")
    assert calls.read_text().splitlines() == expected
    assert (tmp_path / "paused").exists() == (elapsed == 12)


def test_unsafe_cache_paths_never_fetch(bootstrap, tmp_path):
    run, binary, _, calls = bootstrap
    assert run("status", cache="relative").returncode
    link = tmp_path / "linked"
    link.symlink_to(tmp_path)
    assert run("status", cache=link / "nested").returncode
    assert not (tmp_path / "nested").exists()
    binary.parent.mkdir(parents=True, mode=0o755)
    binary.parent.chmod(0o755)
    assert run("status").returncode
    binary.parent.chmod(0o700)
    binary.symlink_to(tmp_path / "asset")
    assert run("status").returncode
    binary.unlink()
    binary.parent.rmdir()
    binary.parent.symlink_to(tmp_path)
    assert run("status").returncode
    assert not calls.exists()


def test_concurrent_first_use(bootstrap):
    from concurrent.futures import ThreadPoolExecutor

    run, binary, _, _ = bootstrap
    with ThreadPoolExecutor(max_workers=4) as pool:
        for result in pool.map(run, ["status"] * 4):
            assert result.returncode == 0, result.stderr
            assert json.loads(result.stdout)["client"] == "copilot"
    assert list(binary.parent.iterdir()) == [binary]
    assert binary.read_bytes() == _native_preview()[1][HOST]


@pytest.mark.parametrize("root", [None, "relative", "invalid", "wrong-plugin"])
def test_runtime_rejects_unrecognized_root(bootstrap, tmp_path, root):
    run, binary, _, _ = bootstrap
    assert run("status").returncode == 0
    env = {"HOME": str(tmp_path)}
    if root:
        env["NSTACK_PLUGIN_ROOT"] = root if root == "relative" else str(tmp_path)
        (tmp_path / "plugin.json").write_text(
            "{" if root == "invalid" else '{"name":"other","version":"1"}')
    result = subprocess.run([binary, "config", "status"], cwd=tmp_path, env=env,
                            text=True, capture_output=True)
    assert result.returncode and json.loads(result.stdout)["errors"][0]["code"] == "unknown_distribution"
