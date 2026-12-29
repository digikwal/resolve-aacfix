#!/usr/bin/env bash
# Functional smoke test. Build-time only: requires gcc and matching FFmpeg headers.
set -euo pipefail
HERE="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
LIBS="$(readlink -f "${1:?usage: $0 LIB_DIR INCLUDE_DIR}")"
INCLUDE="$(readlink -f "${2:?matching FFmpeg include directory required}")"
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT
for lib in "$LIBS"/*.so.*; do ln -s "$lib" "$STAGE/$(basename "$lib")"; done
ln -sf "$LIBS/libavcodec.so.60.3.100" "$STAGE/libavcodec.so.60"
ln -sf "$LIBS/libavutil.so.58.2.100" "$STAGE/libavutil.so.58"
gcc -Wall -Wextra -Werror -I "$INCLUDE" "$HERE/ffmpeg-smoke.c" \
    -L "$STAGE" -Wl,-rpath,"$STAGE" \
    -l:libavcodec.so.60 -l:libavutil.so.58 -o "$STAGE/check-aac"
"$STAGE/check-aac"
