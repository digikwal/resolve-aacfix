"""Read-only signature and ABI check, including newer Resolve Studio 21.x builds."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys

from .additive import resolve_addresses, resolve_mkv
from .elfmap import ElfMap
from .transaction import LIBS, digest

LATEST_TARGET = "21.2.2"
EXPECTED_SONAMES = ("libavcodec.so.60", "libavformat.so.60",
                    "libavutil.so.58", "libswscale.so.7")


def inspect(root: Path) -> dict:
    binary = root / "bin/resolve"
    geometry = ElfMap(binary)
    if geometry.machine != "EM_X86_64" or geometry.is_pie:
        raise RuntimeError("Expected the Linux x86-64 non-PIE Resolve Studio binary.")
    data = binary.read_bytes()
    quicktime = resolve_addresses(data, geometry)
    matroska = resolve_mkv(data, geometry)
    for name, soname in zip(LIBS, EXPECTED_SONAMES, strict=True):
        lib = root / "libs" / name
        result = subprocess.run(["readelf", "-dW", str(lib)],
                                check=True, text=True, capture_output=True)
        if f"[{soname}]" not in result.stdout:
            raise RuntimeError(f"Unsupported library ABI: {lib}; expected {soname}")
    return {"latest_target": LATEST_TARGET, "binary_sha256": digest(binary),
            "quicktime": quicktime, "matroska": matroska,
            "result": "signatures-and-abi-match",
            "playback_tested": False}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    from .installation import show, version_label
    installed = version_label(args.root)
    if not args.json:
        show(args.root, installed=installed)
    try:
        result = inspect(args.root)
    except (OSError, ValueError, LookupError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"[Stopped] Compatibility check failed: {exc}\n"
              "No files changed. Keep the original installation and report this output.",
              file=sys.stderr)
        return 1
    result["installed_version"] = installed
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(f"Compatibility check (latest target: Studio {LATEST_TARGET})\n"
              "  QuickTime sites : all located\n"
              "  Matroska sites  : all located\n"
              "  Library ABI     : matches\n"
              f"  Binary SHA-256  : {result['binary_sha256']}\n"
              "  Result          : ready for patch preparation; no files changed.\n"
              "  Playback        : still requires a functional test in Resolve.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
