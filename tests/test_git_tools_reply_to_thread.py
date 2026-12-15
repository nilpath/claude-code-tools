"""Contract tests for the reply CLI with a local fake gh."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "src/plugins/git-tools/skills/gh-address-comments/scripts/reply-to-thread.sh"
)
pytestmark = pytest.mark.skipif(
    not shutil.which("bash") or not shutil.which("jq"), reason="bash and jq are required"
)

FAKE_GH = r'''
import json
import os
import sys
from pathlib import Path

argv = sys.argv[1:]
stdin = sys.stdin.read()
with Path(os.environ["CALLS"]).open("a") as log:
    log.write(json.dumps({"argv": argv, "stdin": stdin}) + "\n")
if argv[:2] == ["auth", "status"]:
    sys.exit(1 if os.environ.get("MODE") == "auth_failure" else 0)
mode = os.environ.get("MODE", "success")
if mode == "failure":
    sys.stderr.write('bad "request"\n')
    sys.exit(1)
if mode == "errors":
    print(json.dumps({"errors": [{"message": 'bad "request"'}]}))
    sys.exit(1)
if mode == "malformed_errors":
    print(json.dumps({"errors": [42]}))
    sys.exit(1)
if mode == "null":
    print(json.dumps({"data": {"addPullRequestReviewThreadReply": {"comment": None}}}))
    sys.exit(0)
body = json.loads(stdin)["variables"]["body"]
if mode == "failure_body":
    sys.stderr.write("Unable to post: " + body)
    sys.exit(1)
if mode == "errors_body":
    print(json.dumps({"errors": [{"message": "Unable to post: " + body}]}))
    sys.exit(1)
if mode == "noise":
    sys.stderr.write("debug output\n")
if mode == "non_json":
    print("not JSON")
    sys.exit(0)
comment = {
    "id": "PRRC_123", "body": "wrong" if mode == "mismatch" else body,
    "url": "https://github.com/acme/repo/pull/1#discussion_r1",
    "author": {"login": "bot"}, "createdAt": "2024-01-15T10:30:00Z",
}
if mode == "missing_id":
    comment["id"] = ""
if mode == "missing_url":
    comment["url"] = ""
if mode == "missing_author":
    comment["author"] = {}
if mode == "two_documents":
    print("{}")
print(json.dumps({"data": {"addPullRequestReviewThreadReply": {"comment": comment}}}))
'''


@pytest.fixture
def cli(tmp_path):
    binary_dir = tmp_path / "bin"
    binary_dir.mkdir()
    fake = binary_dir / "gh"
    fake.write_text(f"#!{sys.executable}\n" + FAKE_GH, encoding="utf-8")
    fake.chmod(0o755)
    calls = tmp_path / "calls.jsonl"
    env = os.environ.copy()
    env.pop("GH_HOST", None)
    env.update(PATH=f"{binary_dir}{os.pathsep}{os.environ['PATH']}", CALLS=str(calls))

    def run(*args, gh_host=None, mode="success"):
        calls.unlink(missing_ok=True)
        invocation_env = dict(env, MODE=mode)
        if gh_host is not None:
            invocation_env["GH_HOST"] = gh_host
        process = subprocess.run(
            [str(SCRIPT), *args], cwd=tmp_path, env=invocation_env,
            capture_output=True, text=True, timeout=10,
        )
        log = [json.loads(line) for line in calls.read_text().splitlines()] if calls.exists() else []
        return process, log

    return run


def assert_not_attempted(process, calls):
    assert process.returncode == 1
    result = json.loads(process.stdout)
    assert result["error"] is True
    assert result["code"] == "INVALID_INPUT"
    assert result["outcome"] == "not_attempted"
    assert "hostname" in result
    assert calls == []


def test_positional_payload_and_output(cli, tmp_path):
    assert os.access(SCRIPT, os.X_OK)
    body = 'Tack, räven 🦊. "quotes", `code`, $(touch NEVER)'
    process, calls = cli("PRRT_123", body)
    assert process.returncode == 0
    assert process.stderr == ""
    assert json.loads(process.stdout) == {
        "id": "PRRC_123",
        "body": '🤖 Automated post by `git-tools`.\n\nTack, räven 🦊. "quotes", `code`, $(touch NEVER)',
        "url": "https://github.com/acme/repo/pull/1#discussion_r1",
        "author": "bot",
        "createdAt": "2024-01-15T10:30:00Z",
    }
    assert [call["argv"] for call in calls] == [
        ["auth", "status", "--hostname", "github.com"],
        ["api", "--hostname", "github.com", "graphql", "--input", "-"],
    ]
    payload = json.loads(calls[1]["stdin"])
    assert payload["variables"] == {
        "threadId": "PRRT_123",
        "body": '🤖 Automated post by `git-tools`.\n\nTack, räven 🦊. "quotes", `code`, $(touch NEVER)',
    }
    assert "addPullRequestReviewThreadReply" in payload["query"]
    assert not (tmp_path / "NEVER").exists()


def test_file_preserves_crlf_and_trailing_newlines(cli, tmp_path):
    body = 'Tack "hej"\r\n`code` and $value\r\n\n'
    path = tmp_path / "body.md"
    path.write_bytes(body.encode())
    process, calls = cli("--body-file", str(path), "PRRT_file")
    assert process.returncode == 0
    assert json.loads(process.stdout)["body"] == '🤖 Automated post by `git-tools`.\n\nTack "hej"\r\n`code` and $value\r\n\n'
    assert json.loads(calls[1]["stdin"])["variables"]["body"] == '🤖 Automated post by `git-tools`.\n\nTack "hej"\r\n`code` and $value\r\n\n'
    assert path.read_bytes() == body.encode()


def test_model_banner(cli):
    process, calls = cli("--model", "gpt-6", "PRRT_123", "Fixed.")
    assert process.returncode == 0
    assert json.loads(process.stdout)["body"] == "🤖 Automated post by `git-tools`, model `gpt-6`.\n\nFixed."
    assert json.loads(calls[1]["stdin"])["variables"]["body"] == "🤖 Automated post by `git-tools`, model `gpt-6`.\n\nFixed."


@pytest.mark.parametrize("body", ["--help", "-text"])
def test_body_can_look_like_an_option(cli, body):
    process, calls = cli("PRRT_123", body)
    assert process.returncode == 0
    assert json.loads(process.stdout)["body"] == "🤖 Automated post by `git-tools`.\n\n" + body
    assert len(calls) == 2


@pytest.mark.parametrize("model", ["", "  ", "bad`model", "bad\nmodel", "bad\x7fmodel", "bad\u200bmodel"])
def test_invalid_model_never_calls_gh(cli, model):
    process, calls = cli("--model", model, "PRRT_123", "Fixed.")
    assert_not_attempted(process, calls)
    assert json.loads(process.stdout)["message"] == "Invalid model."


@pytest.mark.parametrize(
    "body",
    [
        "🤖 Automated post by `git-tools`.\n\nFixed.",
        "🤖 Automated post by `git-tools`, model `old`.\r\n\r\nFixed.",
        "🤖 Automated post by `git-tools`.\n\n🤖 Automated post by `git-tools`, model `old`.\n\nFixed.",
        "🤖 Automated post by `git-tools`, model `old`.\n\n🤖 Automated post by `git-tools`.\n\nFixed.",
    ],
)
def test_leading_banners_are_removed(cli, body):
    process, calls = cli("PRRT_123", body)
    assert process.returncode == 0
    assert json.loads(process.stdout)["body"] == "🤖 Automated post by `git-tools`.\n\nFixed."
    assert json.loads(calls[1]["stdin"])["variables"]["body"] == "🤖 Automated post by `git-tools`.\n\nFixed."


@pytest.mark.parametrize("body", ["", " \t\r\n", "🤖 Automated post by `git-tools`.", "🤖 Automated post by `git-tools`, model `old`.\r\n"])
def test_blank_body_never_calls_gh(cli, body):
    process, calls = cli("PRRT_123", body)
    assert_not_attempted(process, calls)
    assert json.loads(process.stdout)["message"] == "Body must not be blank."


@pytest.mark.parametrize("body,message", [
    (b"\xff", "Body must be valid UTF-8."),
    (b" \t\r\n", "Body must not be blank."),
])
def test_invalid_body_file_never_calls_gh(cli, tmp_path, body, message):
    path = tmp_path / "body"
    path.write_bytes(body)
    process, calls = cli("--body-file", str(path), "PRRT_123")
    assert_not_attempted(process, calls)
    assert json.loads(process.stdout)["message"] == message


def test_nonleading_banner_is_preserved(cli):
    body = "Lead\n🤖 Automated post by `git-tools`.\n\nFixed."
    process, calls = cli("PRRT_123", body)
    assert process.returncode == 0
    expected = "🤖 Automated post by `git-tools`.\n\nLead\n🤖 Automated post by `git-tools`.\n\nFixed."
    assert json.loads(process.stdout)["body"] == expected
    assert json.loads(calls[1]["stdin"])["variables"]["body"] == expected


def test_nonleading_and_invalid_model_banners_are_preserved(cli):
    body = "🤖 Automated post by `git-tools`, model ` `.\n\nText\n🤖 Automated post by `git-tools`."
    process, calls = cli("PRRT_123", body)
    assert process.returncode == 0
    assert json.loads(process.stdout)["body"] == "🤖 Automated post by `git-tools`.\n\n🤖 Automated post by `git-tools`, model ` `.\n\nText\n🤖 Automated post by `git-tools`."
    assert len(calls) == 2


def test_body_sources_are_exclusive_and_file_must_exist(cli, tmp_path):
    path = tmp_path / "body"
    path.write_text("Fixed.")
    assert_not_attempted(*cli("PRRT_123"))
    assert_not_attempted(*cli("--body-file", str(path), "PRRT_123", "also a body"))
    assert_not_attempted(*cli("--body-file", str(tmp_path / "missing"), "PRRT_123"))


@pytest.mark.parametrize(
    "args,gh_host,host",
    [
        ([], None, "github.com"),
        ([], "git.internal", "git.internal"),
        (["--hostname", "override.internal"], "git.internal", "override.internal"),
    ],
)
def test_hostname_reaches_auth_and_api(cli, args, gh_host, host):
    process, calls = cli(*args, "PRRT_123", "Fixed.", gh_host=gh_host)
    assert process.returncode == 0
    assert [call["argv"] for call in calls] == [
        ["auth", "status", "--hostname", host],
        ["api", "--hostname", host, "graphql", "--input", "-"],
    ]


def test_empty_selected_hostname_is_invalid(cli):
    assert_not_attempted(*cli("PRRT_123", "Fixed.", gh_host=""))
    assert_not_attempted(*cli("--hostname", "", "PRRT_123", "Fixed.", gh_host="git.internal"))


@pytest.mark.parametrize(
    "mode,code",
    [
        ("failure", "API_ERROR"), ("errors", "API_ERROR"), ("null", "API_ERROR"),
        ("mismatch", "INVALID_RECEIPT"), ("missing_id", "INVALID_RECEIPT"),
        ("missing_url", "INVALID_RECEIPT"), ("missing_author", "INVALID_RECEIPT"),
        ("non_json", "API_ERROR"), ("two_documents", "API_ERROR"),
        ("malformed_errors", "API_ERROR"),
    ],
)
def test_uncertain_errors_never_retry(cli, mode, code):
    process, calls = cli("PRRT_123", "Fixed.", mode=mode)
    assert process.returncode == 1
    result = json.loads(process.stdout)
    assert result["error"] is True
    assert result["code"] == code
    assert result["outcome"] == "uncertain"
    assert result["hostname"] == "github.com"
    assert result["repair"] == "Inspect the thread on the selected hostname before retrying. A reply may already exist."
    if mode in ("errors", "failure"):
        assert result["detail"] == 'bad "request"' + ("\n" if mode == "failure" else "")
    assert [call["argv"] for call in calls] == [
        ["auth", "status", "--hostname", "github.com"],
        ["api", "--hostname", "github.com", "graphql", "--input", "-"],
    ]


@pytest.mark.parametrize("mode", ["failure_body", "errors_body"])
def test_failure_redacts_sent_body(cli, mode):
    process, calls = cli("--hostname", "git.internal", "PRRT_123", "Fixed.", mode=mode)
    assert process.returncode == 1
    result = json.loads(process.stdout)
    assert result["detail"] == "Unable to post: [reply body omitted]"
    assert result["hostname"] == "git.internal"
    assert result["code"] == "API_ERROR"
    assert result["outcome"] == "uncertain"
    assert len(calls) == 2


def test_missing_jq_error(tmp_path):
    process = subprocess.run(
        [str(SCRIPT), "--hostname", 'git."internal\\host\n', "PRRT_123", "Fixed."],
        cwd=tmp_path, env={**os.environ, "PATH": str(tmp_path)},
        capture_output=True, text=True, timeout=10,
    )
    assert process.returncode == 1
    assert json.loads(process.stdout) == {
        "error": True, "message": "jq not installed. Install jq first.",
        "code": "JQ_NOT_INSTALLED", "outcome": "not_attempted",
    }


def test_success_ignores_stderr(cli):
    process, calls = cli("PRRT_123", "Fixed.", mode="noise")
    assert process.returncode == 0
    assert json.loads(process.stdout)["body"] == "🤖 Automated post by `git-tools`.\n\nFixed."
    assert len(calls) == 2


def test_auth_failure_does_not_post(cli):
    process, calls = cli("--hostname", "git.internal", "PRRT_123", "Fixed.", mode="auth_failure")
    assert process.returncode == 1
    assert json.loads(process.stdout) == {
        "error": True, "message": "gh CLI not authenticated. Run 'gh auth login' first.",
        "code": "AUTH_REQUIRED", "outcome": "not_attempted", "hostname": "git.internal",
    }
    assert [call["argv"] for call in calls] == [["auth", "status", "--hostname", "git.internal"]]


def test_large_body_file(cli, tmp_path):
    path = tmp_path / "large"
    path.write_text("x" * 140000)
    process, calls = cli("--body-file", str(path), "PRRT_123")
    assert process.returncode == 0
    expected = "🤖 Automated post by `git-tools`.\n\n" + "x" * 140000
    assert json.loads(process.stdout)["body"] == expected
    assert json.loads(calls[1]["stdin"])["variables"]["body"] == expected
