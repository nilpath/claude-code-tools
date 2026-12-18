#!/bin/sh
set -eu
directory=$(CDPATH= cd -- "${0%/*}" && pwd -P)
export NSTACK_PLUGIN_ROOT="${directory%/*}"
system=$(uname -s)
machine=$(uname -m)
case "$system" in
    Darwin) os=darwin ;;
    Linux) os=linux ;;
    *) printf '%s\n' "nstack: unsupported operating system $system" >&2; exit 1 ;;
esac
case "$machine" in
    arm64|aarch64) arch=arm64 ;;
    x86_64|amd64) arch=amd64 ;;
    *) printf '%s\n' "nstack: unsupported machine $machine" >&2; exit 1 ;;
esac
target="$os-$arch"
case "$target" in
@PINS@
    *) printf '%s\n' "nstack: no runtime for $target" >&2; exit 1 ;;
esac
url="https://github.com/nilpath/nilpath-marketplace/releases/download/nstack/v@VERSION@/nstack-$target"
base=${XDG_CACHE_HOME:-${HOME:+"$HOME/.cache"}}
base=${base%/}
cache=$base/nstack
binary=$cache/v@VERSION@-$digest

fail() {
    printf 'nstack: %s\nURL: %s\nCache: %s\nRetry: "%s" config status\n' "$1" "$url" "$binary" "$0" >&2
    exit 1
}

metadata() {
    case "$os" in
        darwin) stat -f '%u:%Lp' "$1" ;;
        linux) stat -c '%u:%a' "$1" ;;
    esac
}

matches_pinned_digest() {
    checksum_output=$(sha256 < "$1") || return 1
    # Both tools print "<digest>  -" for stdin. Keep only the first field.
    actual_digest=${checksum_output%% *}
    [ "$actual_digest" = "$digest" ]
}

fetch() {
    curl -q --fail --silent --show-error --location --proto '=https' --proto-redir '=https' \
        --max-time "$1" --output "$tmp" "$url"
}

download() {
    budget=30
    start=$(date +%s)
    fetch "$budget" && return 0

    deadline=$((start + budget))
    now=$(date +%s)
    [ "$now" -ge "$start" ] && [ "$now" -lt "$((deadline - 2))" ] || fail "Runtime download failed"
    sleep 1
    # Reserve one second for the clock's whole-second precision.
    now=$(date +%s)
    remaining=$((deadline - now - 1))
    [ "$now" -gt "$start" ] && [ "$remaining" -gt 0 ] || fail "Runtime download timed out"
    fetch "$remaining" || fail "Runtime download failed"
}

validate_cache_path() {
    case "$base" in
        /*) ;;
        *) fail "Set XDG_CACHE_HOME or HOME to an absolute path" ;;
    esac
    parent=$cache
    while [ -n "$parent" ]; do
        [ ! -L "$parent" ] || fail "Unsafe cache symlink"
        case "$parent" in
            */..|*/.) fail "Use an absolute cache path without . or .." ;;
        esac
        parent=${parent%/*}
    done
}

prepare_cache() {
    if "$offline" && [ ! -d "$cache" ]; then
        fail "No verified local runtime for $target"
    fi
    if [ ! -d "$base" ]; then
        mkdir -p "$base" || fail "Cannot create cache parent"
    fi
    # Group and other may read or traverse the parent, but never write to it.
    case "$(metadata "$base")" in
        "$uid":[0-7][0145][0145]) ;;
        *) fail "Unsafe cache parent ownership or permissions" ;;
    esac
    if [ ! -d "$cache" ]; then
        mkdir -p "$cache" || fail "Cannot create private cache"
    fi
    [ "$(metadata "$cache")" = "$uid:700" ] || fail "Cache must be user-owned and mode 700"
}

validate_cache_entry() {
    [ ! -L "$binary" ] || fail "Unsafe cache entry symlink"
    [ -e "$binary" ] || return 0
    [ -f "$binary" ] || fail "Cache entry is not a regular file"
    case "$(metadata "$binary")" in
        "$uid":700|"$uid":500) ;;
        *) fail "Cache entry must be user-owned and mode 700 or 500" ;;
    esac
    [ -x "$binary" ] || fail "Cache entry is not executable"
}

select_checksum_tool() {
    if command -v sha256sum >/dev/null; then
        sha256() { sha256sum; }
    elif command -v shasum >/dev/null; then
        sha256() { shasum -a 256; }
    else
        fail "Install sha256sum or shasum"
    fi
}

install_runtime() {
    tmp=$(mktemp "$cache/.download.XXXXXXXX") || fail "Cannot stage download"
    trap 'rm -f "$tmp"' EXIT
    trap 'exit 1' HUP INT TERM
    download
    [ -f "$tmp" ] && [ ! -L "$tmp" ] && matches_pinned_digest "$tmp" || fail "Runtime SHA-256 mismatch"
    chmod 700 "$tmp" && [ -x "$tmp" ] && mv -f "$tmp" "$binary" || fail "Cannot install executable runtime"
}

(
    umask 077
    case "${1-} ${2-}" in
        "config post-tool-failure") offline=true ;;
        *) offline=false ;;
    esac

    validate_cache_path
    uid=$(id -u)
    prepare_cache
    validate_cache_entry
    select_checksum_tool

    if [ -f "$binary" ] && matches_pinned_digest "$binary"; then
        exit 0
    fi
    "$offline" && fail "No verified local runtime for $target"
    install_runtime
) </dev/null >&2
exec "$binary" "$@"
