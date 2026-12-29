#!/usr/bin/env bash
# Verify a release archive in isolation, using only its own vendored dependencies.
set -euo pipefail
ARCHIVE="$(readlink -f "${1:?usage: $0 RELEASE.tar.gz}")"
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT
tar -xzf "$ARCHIVE" -C "$STAGE" --no-same-owner --no-same-permissions
packages=("$STAGE"/resolve-aacfix-*)
[ "${#packages[@]}" = 1 ] && [ -d "${packages[0]}" ] || {
    echo 'expected exactly one release package directory' >&2
    exit 1
}
PKG="${packages[0]}"
( cd "$PKG" && sha256sum --quiet -c SHA256SUMS )
mkdir -p "$STAGE/target/bin" "$STAGE/target/libs"
cp /bin/bash "$STAGE/target/bin/resolve"
out="$(env -u PYTHONPATH "$PKG/aac-patch-tree" status "$STAGE/target" 2>&1)" || true
echo "$out"
grep -q 'Binary.*original' <<< "$out"
set +e
env -u PYTHONPATH "$PKG/aac-patch-tree" apply "$STAGE/target" \
    < /dev/null > "$STAGE/apply.log" 2>&1
result=$?
set -e
cat "$STAGE/apply.log"
test "$result" -ne 0
grep -q 'Original installer required' "$STAGE/apply.log"
test ! -e "$STAGE/target/bin/resolve.aac-tmp"
test ! -e "$STAGE/target/bin/resolve.aac-orig"
test ! -e "$STAGE/target/.aac-fix-transaction"
cmp /bin/bash "$STAGE/target/bin/resolve"
echo 'Release smoke test passed: manifest, isolated startup and safe refusal.'
