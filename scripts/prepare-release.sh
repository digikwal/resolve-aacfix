#!/usr/bin/env bash
# semantic-release prepare hook: package and verify before any release tag/publication.
set -euo pipefail
HERE="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
ROOT="$(dirname "$HERE")"
VERSION="${1:?usage: $0 SEMVER}"
[[ "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.-]+)?$ ]] || {
    echo "invalid release version: $VERSION" >&2
    exit 1
}
OUT="$ROOT/dist/github"
# Prevent an old local archive being uploaded alongside the new release. CI
# checks out a fresh tree; local users must move their earlier generated bundle.
[ ! -e "$OUT" ] || {
    echo "Move the existing $OUT directory before preparing another release." >&2
    exit 1
}
"$HERE/make-release.sh" -o "$OUT" "$VERSION"
"$HERE/smoke-release.sh" "$OUT/resolve-aacfix-$VERSION-linux-x86_64.tar.gz"
