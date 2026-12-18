import json
import os
import subprocess


PLUGINS = {"authoring-tools", "documentation", "engineering-workflow", "git-tools", "nstack"}
SUITES = PLUGINS | {"buildkit"}
REGISTRIES = {".claude-plugin/marketplace.json", ".agents/plugins/marketplace.json",
              ".github/plugin/marketplace.json"}
COMMON_ONLY = REGISTRIES | {"README.md", "CHANGELOG.md", "AGENTS.md", "CLAUDE.md",
                            "tools/check_generated.sh", "tests/test_check_generated.py", "tools/pr_conventions.sh"}


def affected(paths):
    suites = set()
    for path in paths:
        parts = path.split("/")
        if parts[:2] in (["src", "plugins"], ["tests", "plugins"]) and len(parts) >= 3:
            owner = parts[2]
        elif len(parts) >= 4 and parts[0] == "dist" and parts[2] == "plugins":
            owner = parts[3]
        elif path in COMMON_ONLY:
            continue
        elif (path.startswith(("tools/buildkit/tests/", "tests/fixtures/native/", ".release/"))
              or path in {"tools/open_release.py", "tools/prepare_release.py", "tools/tag_release.py",
                          "tests/test_simple_release.py", "tests/native_fixture.py", "cliff.toml",
                          ".github/workflows/release.yml", ".github/workflows/release-readiness.yml",
                          ".github/workflows/release-publish.yml", ".github/workflows/ci-exact-release.yml"}):
            owner = "buildkit"
        elif path.startswith(".github/workflows/ci-") and path.endswith(".yml"):
            owner = parts[-1].removeprefix("ci-").removesuffix(".yml")
        else:
            return SUITES
        if owner not in SUITES:
            return SUITES
        suites.add(owner)
        if parts[:2] == ["src", "plugins"] and owner in {"git-tools", "documentation"}:
            suites.add("engineering-workflow")
    return suites


def main():
    base = os.environ.get("PR_BASE") or os.environ.get("PUSH_BASE")
    if not base or base == "0" * 40:
        suites = SUITES
    else:
        comparison = f"{base}...HEAD" if os.environ.get("PR_BASE") else f"{base}..HEAD"
        names = subprocess.check_output(["git", "diff", "--name-only", "--no-renames", "-z", comparison, "--"])
        suites = affected(os.fsdecode(path) for path in names.split(b"\0") if path)
    print("suites=" + json.dumps(sorted(suites)))


if __name__ == "__main__":
    main()
