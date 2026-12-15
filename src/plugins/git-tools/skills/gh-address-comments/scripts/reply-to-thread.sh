#!/bin/bash
# reply-to-thread.sh - Reply to a PR review thread
# Usage: ./reply-to-thread.sh [--hostname <host>] [--model <id>] <thread_id> <body>
#        ./reply-to-thread.sh [--hostname <host>] [--model <id>] --body-file <path> <thread_id>
# Output: {"id":"...","body":"...","url":"...","author":"...","createdAt":"..."}

set -euo pipefail

show_help() {
    cat <<'EOF'
Usage: ./reply-to-thread.sh [--hostname <host>] [--model <id>] <thread_id> <body>
       ./reply-to-thread.sh [--hostname <host>] [--model <id>] --body-file <path> <thread_id>

Arguments:
  thread_id          Review thread ID (PRRT_... from fetch-comments.sh)
  body               Reply text, unless --body-file is used

Options:
  --body-file <path> Read reply text from a file without modifying it
  --model <id>       Attribute the reply to the observed executing model
  --hostname <host>  GitHub host (default: GH_HOST, then github.com)
  -h, --help         Show this help
EOF
}

if [ "${1:-}" = "-h" ] || [ "${1:-}" = "--help" ]; then
    show_help
    exit 0
fi

hostname="${GH_HOST-github.com}"
if ! command -v jq >/dev/null 2>&1; then
    printf '%s\n' '{"error":true,"message":"jq not installed. Install jq first.","code":"JQ_NOT_INSTALLED","outcome":"not_attempted"}'
    exit 1
fi

error_json() {
    local message="$1" code="$2" outcome="${3:-not_attempted}"
    jq -n --arg message "$message" --arg code "$code" --arg outcome "$outcome" --arg hostname "$hostname" \
        '{error:true, message:$message, code:$code, outcome:$outcome, hostname:$hostname}
         + if $outcome == "uncertain" then
             {repair:"Inspect the thread on the selected hostname before retrying. A reply may already exist."}
           else {} end'
    exit 1
}

model=""
has_model=false
body_file=""
has_body_file=false
positionals=()
while [ "$#" -gt 0 ]; do
    case "$1" in
        -h|--help) show_help; exit 0 ;;
        --hostname|--model|--body-file)
            option="$1"
            [ "$#" -ge 2 ] || error_json "Missing value for $option" "INVALID_INPUT"
            case "$option" in
                --hostname) hostname="$2" ;;
                --model) model="$2"; has_model=true ;;
                --body-file) body_file="$2"; has_body_file=true ;;
            esac
            shift 2
            ;;
        --) shift; positionals+=("$@"); break ;;
        -*) error_json "Unknown option: $1" "INVALID_INPUT" ;;
        *) positionals+=("$@"); break ;;
    esac
done

[ -n "$hostname" ] && [[ "$hostname" != -* ]] || error_json "A hostname is required" "INVALID_INPUT"
[ "${#positionals[@]}" -ge 1 ] && [ -n "${positionals[0]}" ] || error_json "thread_id is required" "INVALID_INPUT"
if $has_body_file; then
    [ "${#positionals[@]}" -eq 1 ] || error_json "Supply exactly one body source" "INVALID_INPUT"
    [ -f "$body_file" ] && [ -r "$body_file" ] || error_json "Body file is missing or unreadable" "INVALID_INPUT"
else
    [ "${#positionals[@]}" -eq 2 ] || error_json "Supply exactly one body source" "INVALID_INPUT"
fi

mutation='
mutation AddReply($threadId: ID!, $body: String!) {
  addPullRequestReviewThreadReply(input: {
    pullRequestReviewThreadId: $threadId
    body: $body
  }) {
    comment {
      id
      body
      url
      createdAt
      author { login }
    }
  }
}
'

build_payload() {
    jq -Rs --arg threadId "${positionals[0]}" --arg query "$mutation" \
        --arg model "$model" --argjson has_model "$has_model" '
        def nonblank: test("[^\\s\\p{Z}\u001c-\u001f]");
        def valid_model: nonblank and (test("[`\\p{C}\u2028\u2029]") | not);
        def strip_banners:
          (match("\\A🤖 Automated post by `git-tools`(?:, model `(?<model>[^`\r\n]+)`)?\\.(?:\r?\n\r?\n|\r?\n?\\z)") // null) as $m
          | if $m == null then .
            elif ($m.captures[0].string // null) as $model
              | $model != null and ($model | valid_model | not) then .
            else .[($m.string | length):] | strip_banners end;
        strip_banners
        | if nonblank then . else error("empty body") end
        | {query:$query, variables:{threadId:$threadId,
            body:("🤖 Automated post by `git-tools`"
              + (if $has_model then ", model `" + $model + "`" else "" end)
              + ".\n\n" + .)}}
    '
}

if $has_model && ! jq -ne --arg model "$model" '
    $model | test("[^\\s\\p{Z}\u001c-\u001f]") and (test("[`\\p{C}\u2028\u2029]") | not)
' >/dev/null; then
    error_json "Invalid model." "INVALID_INPUT"
fi

tmpdir=$(mktemp -d) || error_json "Could not create temporary files." "INVALID_INPUT"
trap 'rm -rf "$tmpdir"' EXIT

if $has_body_file; then
    iconv -f UTF-8 -t UTF-8 < "$body_file" >/dev/null 2>&1 || error_json "Body must be valid UTF-8." "INVALID_INPUT"
    build_payload < "$body_file" > "$tmpdir/payload" 2>/dev/null || error_json "Body must not be blank." "INVALID_INPUT"
else
    printf '%s' "${positionals[1]}" | iconv -f UTF-8 -t UTF-8 >/dev/null 2>&1 || error_json "Body must be valid UTF-8." "INVALID_INPUT"
    printf '%s' "${positionals[1]}" | build_payload > "$tmpdir/payload" 2>/dev/null || error_json "Body must not be blank." "INVALID_INPUT"
fi

command -v gh >/dev/null 2>&1 || error_json "gh CLI not installed. Install from https://cli.github.com/" "GH_NOT_INSTALLED"
gh auth status --hostname "$hostname" >/dev/null 2>&1 || error_json "gh CLI not authenticated. Run 'gh auth login' first." "AUTH_REQUIRED"

status=0
gh api --hostname "$hostname" graphql --input - < "$tmpdir/payload" > "$tmpdir/response" 2> "$tmpdir/stderr" || status=$?

if ! jq -n --slurpfile payload "$tmpdir/payload" --rawfile response "$tmpdir/response" \
    --rawfile stderr "$tmpdir/stderr" --arg hostname "$hostname" --argjson status "$status" '
    ($payload[0].variables.body) as $body
    | (try ($response | fromjson) catch null) as $result
    | (try (if ($result | type) == "object" and ($result.errors | type) == "array"
          and ($result.errors | length) > 0 and ($result.errors[0].message | type) == "string"
       then $result.errors[0].message else $stderr end) catch $stderr
       | split($body) | join("[reply body omitted]")) as $detail
    | def failure($message; $code):
        {error:true, message:$message, code:$code, outcome:"uncertain",
         hostname:$hostname, detail:$detail,
         repair:"Inspect the thread on the selected hostname before retrying. A reply may already exist."};
    (if ($result | type) != "object" then
       failure("GitHub API returned invalid JSON."; "API_ERROR")
     elif $result.errors != null and $result.errors != [] then
       failure("GitHub API mutation failed."; "API_ERROR")
     elif $status != 0 then
       failure("GitHub API mutation failed."; "API_ERROR")
     elif (try $result.data.addPullRequestReviewThreadReply.comment catch null) == null then
       failure("GitHub returned no comment."; "API_ERROR")
     else
       $result.data.addPullRequestReviewThreadReply.comment as $comment
       | if (try (($comment | type) == "object"
            and ($comment.id | type == "string" and length > 0)
            and ($comment.url | type == "string" and length > 0)
            and ($comment.author.login | type == "string" and length > 0)
            and $comment.body == $body) catch false)
         then $comment | {id, body, url, author: .author.login, createdAt}
         else failure("The comment receipt is missing fields or does not match the reply."; "INVALID_RECEIPT")
         end
     end)
    | if .error == true then (tojson + "\n" | halt_error(1)) else . end
' 2> "$tmpdir/verification-error"; then
    printf '%s\n' "$( < "$tmpdir/verification-error")"
    exit 1
fi
