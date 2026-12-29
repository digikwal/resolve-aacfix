"""Probe a complete FFmpeg library set in a disposable subprocess."""
from __future__ import annotations

import ctypes
import json
from pathlib import Path
import subprocess
import sys

from .transaction import JOURNAL, LIBS, LIVE, digest, matches, patched, read_state


def probe(directory: Path) -> dict:
    loaded = {}
    for index in (2, 3, 0, 1):  # dependency order: avutil, swscale, avcodec, avformat
        name = LIBS[index]
        path = directory / name
        if not path.is_file():
            return {"state": "unknown", "detail": f"missing {name}"}
        try:
            loaded[name] = ctypes.CDLL(str(path.resolve()))
        except OSError as exc:
            return {"state": "unknown", "detail": f"cannot load {name}: {exc}"}
    try:
        decoder = loaded[LIBS[0]].avcodec_find_decoder
        decoder.argtypes = [ctypes.c_int]
        decoder.restype = ctypes.c_void_p
        return {"state": "aac" if decoder(0x15002) else "stock",
                "detail": "all four libraries load"}
    except AttributeError as exc:
        return {"state": "unknown", "detail": str(exc)}


def check(directory: Path) -> dict:
    try:
        command = [sys.executable, "-m", "aacpatch.health", "--probe", str(directory)]
        result = subprocess.run(command,
                                capture_output=True, text=True, timeout=15, check=True)
        return json.loads(result.stdout)
    except (subprocess.SubprocessError, ValueError) as exc:
        return {"state": "unknown", "detail": f"library check failed: {exc}"}


def status(root: Path, payload: Path) -> int:
    from .installation import version_label
    is_patched = patched(root / LIVE[0])
    print(f"\nAAC fix status: {root}")
    print(f"  Installed    : {version_label(root)}")
    print(f"  Binary       : {'patched' if is_patched else 'original'}")
    result = check(root / "libs")
    ours = sum((payload / name).is_file() and (root / "libs" / name).is_file()
               and digest(payload / name) == digest(root / "libs" / name) for name in LIBS)
    try:
        state = read_state(root)
        bound = bool(state and matches(root, state["installed"]))
    except (OSError, ValueError, RuntimeError):
        bound = False
    print(f"  Libraries    : {result['state']} ({result['detail']})")
    print(f"  This release : {ours}/4 libraries")
    print(f"  Install record: {'matches' if bound else 'absent or does not match'}")
    if (root / JOURNAL).exists():
        print("  Result       : RECOVERY REQUIRED\n"
              "  Next action  : close Resolve; run aac-fix recover with this installation path.")
        return 2
    if is_patched and bound and result["state"] == "aac" and ours in (0, 4):
        print("  Result       : AAC support: ACTIVE\n"
              "  Next action  : start Resolve and test a video clip containing AAC audio.")
        return 0
    if not is_patched and result["state"] == "stock":
        print("  Result       : AAC support: not installed\n"
              "  Next action  : run aac-fix install to enable AAC.")
        return 0
    print("  Result       : AAC support: UNVERIFIED / INCOMPLETE\n"
          "  Next action  : run aac-fix repair with the original installer for this build.\n"
          "                 No files were changed by this check.")
    return 2


def main() -> int:
    if len(sys.argv) == 3 and sys.argv[1] == "--probe":
        print(json.dumps(probe(Path(sys.argv[2]))))
        return 0
    if len(sys.argv) == 3 and sys.argv[1] == "--verify":
        result = check(Path(sys.argv[2]))
        if result["state"] != "aac":
            print(f"[Stopped] AAC library set is unusable: {result['detail']}", file=sys.stderr)
            return 1
        return 0
    if len(sys.argv) != 3:
        print("usage: python -m aacpatch.health RESOLVE_ROOT PAYLOAD_DIR", file=sys.stderr)
        return 2
    try:
        return status(Path(sys.argv[1]), Path(sys.argv[2]))
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"[Stopped] Cannot determine status: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
