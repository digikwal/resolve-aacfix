"""Read installed version metadata and show a startup summary without launching Resolve."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
import subprocess
import sys

from .repair import legacy_reason
from .transaction import JOURNAL, LIVE, matches, patched, read_state

VERSION = rb"[1-9][0-9]{0,2}\.[0-9]{1,3}\.[0-9]{1,3}"
RELEASE = re.compile(rb"\x00release/(?P<version>" + VERSION +
                     rb")\x00(?P=version)\.(?P<build>[0-9]{1,6})\x00")
EDITION = re.compile(rb"\x00(?P<version>" + VERSION +
                     rb")\.(?P<build>[0-9]{1,6})_(?P<edition>studio|free)\x00")
CHUNK_SIZE = 4 * 1024 * 1024
OVERLAP = 1024


@dataclass(frozen=True)
class InstalledVersion:
    version: str
    build: int
    edition: str | None

    @property
    def label(self) -> str:
        edition = f" {self.edition}" if self.edition else ""
        unknown = "; edition unknown" if self.edition is None else ""
        return f"DaVinci Resolve{edition} {self.version} (build {self.build}{unknown})"


def detect(binary: Path) -> InstalledVersion | None:
    candidates: dict[tuple[str, int], set[str]] = {}
    tail = b""
    try:
        with binary.open("rb") as stream:
            if stream.read(6) != b"\x7fELF\x02\x01":
                return None
            stream.seek(0)
            for chunk in iter(lambda: stream.read(CHUNK_SIZE), b""):
                data = tail + chunk
                for match in RELEASE.finditer(data):
                    key = (match["version"].decode("ascii"), int(match["build"]))
                    candidates.setdefault(key, set())
                    if len(candidates) > 1:
                        return None
                for match in EDITION.finditer(data):
                    # Corroborate the edition token with its nearby plain build
                    # string. Dependency version numbers and filenames alone
                    # must never be treated as Resolve's installed version.
                    plain = b"\x00" + match["version"] + b"." + match["build"] + b"\x00"
                    nearby = data[max(0, match.start() - 256):match.end() + 256]
                    if plain not in nearby:
                        continue
                    key = (match["version"].decode("ascii"), int(match["build"]))
                    edition = "Studio" if match["edition"] == b"studio" else "Free"
                    candidates.setdefault(key, set()).add(edition)
                    if len(candidates) > 1:
                        return None
                tail = data[-OVERLAP:]
    except OSError:
        return None
    if len(candidates) != 1:
        return None
    (version, build), editions = next(iter(candidates.items()))
    edition = next(iter(editions)) if len(editions) == 1 else None
    return InstalledVersion(version, build, edition)


def version_label(root: Path) -> str:
    found = detect(root / LIVE[0])
    return found.label if found else "unknown (no unambiguous embedded version found)"


def patch_label(root: Path) -> str:
    if (root / JOURNAL).exists():
        return "recovery required; previous operation was interrupted"
    try:
        state = read_state(root)
        is_patched = patched(root / LIVE[0])
        if is_patched:
            if state and matches(root, state["installed"]):
                return "patched; install record matches (use status to check library loading)"
            return "legacy/unverified patch; repair required"
        reason = legacy_reason(root, False, consider_backups=state is None)
        return "partial/unverified installation; repair required" if reason else "not installed"
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        return "unknown/unverified; use status or repair"


def show(root: Path, *, installed: str | None = None) -> None:
    print("\nResolve installation", file=sys.stderr, flush=True)
    print(f"  Installed : {installed or version_label(root)}\n"
          f"  Location  : {root}", file=sys.stderr, flush=True)
    print(f"  AAC status: {patch_label(root)}\n", file=sys.stderr, flush=True)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python -m aacpatch.installation RESOLVE_ROOT")
    show(Path(sys.argv[1]))
