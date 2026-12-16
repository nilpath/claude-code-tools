#!/bin/sh
set -eu
directory=$(CDPATH= cd -- "${0%/*}" && pwd -P)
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
binary="$directory/nstack-$target"
if [ ! -f "$binary" ] || [ ! -x "$binary" ] || [ -L "$binary" ]; then
    printf '%s\n' "nstack: missing or non-executable target $target at $binary" >&2
    exit 1
fi
exec "$binary" "$@"
