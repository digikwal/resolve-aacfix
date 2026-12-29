"""Identify legacy AAC installs and obtain matching pristine files without executing installers."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import re
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
from typing import Iterator

from .transaction import BACKUPS, LIBS, LIVE, digest, note

STOCK_MARKER = b"--disable-decoder='aac"


def contains(path: Path, marker: bytes) -> bool:
    tail = b""
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            data = tail + chunk
            if marker in data:
                return True
            tail = data[-len(marker):]
    return False


def legacy_reason(root: Path, is_patched: bool, *, consider_backups: bool = True) -> str | None:
    if is_patched:
        return "The binary is patched, but there is no verified install record."
    if consider_backups and any((root / rel).exists() for rel in BACKUPS):
        return "Unbound backups from an older patch were found."
    for name in LIBS:
        path = root / "libs" / name
        if not path.is_file():
            return f"A required library is missing: {name}."
        try:
            check_elf(path)
        except (OSError, ValueError, RuntimeError) as exc:
            return f"A required library is damaged: {name} ({exc})."
        if not contains(path, STOCK_MARKER):
            return f"The library set contains modified or unrecognized files: {name}."
    return None


def readelf(*arguments: str) -> subprocess.CompletedProcess:
    return subprocess.run(["readelf", *arguments], capture_output=True, text=True,
                          env={**os.environ, "LC_ALL": "C"}, timeout=30)


def build_identity(binary: Path) -> str:
    # Resolve does not always ship a GNU build ID. e9patch changes executable
    # instructions/ELF headers, leaving .rodata intact. Hashing that entire large
    # section identifies the build even when the binary has old trampolines.
    result = readelf("-n", str(binary))
    ids = set(re.findall(r"Build ID:\s*([0-9a-fA-F]{16,})", result.stdout))
    if len(ids) == 1:
        return "gnu:" + next(iter(ids)).lower()
    if len(ids) > 1:
        raise RuntimeError("Multiple build IDs found; cannot identify a safe repair source.")
    sections = readelf("-SW", str(binary))
    found = re.findall(r"\[\s*\d+\]\s+\.rodata\s+PROGBITS\s+[0-9a-f]+\s+"
                       r"([0-9a-f]+)\s+([0-9a-f]+)\b", sections.stdout, re.IGNORECASE)
    if len(found) != 1:
        raise RuntimeError("Cannot identify this Resolve build. Reinstall stock Resolve.")
    offset, size = (int(value, 16) for value in found[0])
    if size < 1024 * 1024 or offset + size > binary.stat().st_size:
        raise RuntimeError("Build fingerprint section is truncated. Reinstall stock Resolve.")
    checksum = hashlib.sha256()
    with binary.open("rb") as stream:
        stream.seek(offset)
        remaining = size
        while remaining:
            chunk = stream.read(min(remaining, 1024 * 1024))
            if not chunk:
                raise RuntimeError("Binary truncated while reading its build fingerprint.")
            checksum.update(chunk)
            remaining -= len(chunk)
    return "rodata-sha256:" + checksum.hexdigest()


def check_elf(path: Path, *, executable: bool = False) -> None:
    result = readelf("-lW", str(path))
    if result.returncode:
        raise RuntimeError(f"Invalid ELF file in the repair source: {path.name}")
    loads = [line.split() for line in result.stdout.splitlines()
             if line.lstrip().startswith("LOAD ")]
    if not loads or (executable and len(loads) != 4):
        raise RuntimeError(f"Repair source must contain a stock, unpatched ELF: {path.name}")
    if any(int(fields[1], 16) + int(fields[4], 16) > path.stat().st_size
           for fields in loads):
        raise RuntimeError(f"Truncated ELF file in the repair source: {path.name}")


def squashfs_offset(installer: Path) -> int:
    with installer.open("rb") as stream:
        header = stream.read(16 * 1024 * 1024)
    size = installer.stat().st_size
    candidates = []
    start = 0
    while True:
        offset = header.find(b"hsqs", start)
        if offset < 0:
            break
        start = offset + 1
        if offset + 96 > len(header):
            continue
        block_size = struct.unpack_from("<I", header, offset + 12)[0]
        major, minor = struct.unpack_from("<HH", header, offset + 28)
        used = struct.unpack_from("<Q", header, offset + 40)[0]
        if (major, minor) == (4, 0) and 4096 <= block_size <= 1024 * 1024 and \
                block_size & (block_size - 1) == 0 and 96 <= used <= size - offset:
            candidates.append(offset)
    if len(candidates) != 1:
        raise RuntimeError("Not an unambiguous, complete SquashFS/AppImage installer. "
                           "Use the original Linux .run file or its extracted directory.")
    return candidates[0]


def extract_member(installer: Path, offset: int, relative: str, target: Path) -> None:
    # -cat writes only stdout: archive paths/symlinks cannot choose host write paths.
    with target.open("xb") as output, tempfile.TemporaryFile() as errors:
        child = subprocess.Popen(["unsquashfs", "-cat", "-o", str(offset),
                                  str(installer), relative], stdout=output, stderr=errors,
                                 start_new_session=True)
        try:
            while True:
                try:
                    result = child.wait(timeout=20)
                    break
                except subprocess.TimeoutExpired:
                    note(f"Still extracting {relative}; installed files have not changed.")
            if result:
                errors.seek(0)
                detail = errors.read(4096).decode(errors="replace").strip()
                raise RuntimeError(f"Cannot extract {relative}: {detail}")
        finally:
            if child.poll() is None:
                os.killpg(child.pid, signal.SIGTERM)
                try:
                    child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    os.killpg(child.pid, signal.SIGKILL)
                    child.wait()
    target.chmod(0o755)


def extract_source(source: Path, destination: Path) -> None:
    if source.is_dir() and not (source / "bin/resolve").is_file():
        installers = sorted(source.glob("*.run"))
        if len(installers) != 1:
            raise RuntimeError("Choose one .run file or a directory with exactly one installer.")
        source = installers[0]
    installer = source if source.is_file() else None
    if installer and not shutil.which("unsquashfs"):
        raise RuntimeError("Install squashfs-tools (unsquashfs) in another terminal, then retry.")
    offset = squashfs_offset(installer) if installer else None
    for rel in LIVE:
        target = destination / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        note(f"Reading original {rel}.")
        if installer:
            extract_member(installer, offset, rel, target)
        else:
            original = source / rel
            if original.is_symlink() or any(parent.is_symlink() for parent in original.parents):
                raise RuntimeError(f"Symbolic link in extracted repair source: {original}")
            if not original.is_file():
                raise RuntimeError(f"Original file missing from repair source: {original}")
            shutil.copyfile(original, target)
            target.chmod(0o755)


def validate_source(source: Path, expected_build: str) -> None:
    if build_identity(source / LIVE[0]) != expected_build:
        raise RuntimeError("Installer build does not match the installed Resolve binary. "
                           "Choose the exact same Studio version/build; no downgrade is allowed.")
    for rel in LIVE:
        check_elf(source / rel, executable=rel == LIVE[0])
    if any(not contains(source / "libs" / name, STOCK_MARKER) for name in LIBS):
        raise RuntimeError("Repair source contains modified/AAC-enabled libraries. "
                           "Provide an original Blackmagic installer.")
    # Verify the supported instruction layouts and library ABI using the same
    # checks as the read-only compatibility command. Never locate by version text.
    from .compatibility import inspect
    inspect(source)


def ask_path() -> Path:
    if not sys.stdin.isatty():
        raise RuntimeError("Original installer required. Run interactively, or supply "
                           "--installer /path/to/Studio_Linux.run --yes for unattended repair.")
    print("\n[Action required] Provide the original installer for this exact Studio build.\n"
          "Enter the .run path, its directory, or an extracted installer tree.\n"
          "Installer path (q to stop): ", end="", file=sys.stderr, flush=True)
    answer = sys.stdin.readline().strip()
    if not answer or answer.lower() == "q":
        raise RuntimeError("Repair cancelled. Installed files were not changed.")
    if len(answer) >= 2 and answer[0] == answer[-1] and answer[0] in "\"'":
        answer = answer[1:-1]
    return Path(answer).expanduser().resolve()


def confirm(root: Path, source: Path, identity: str, assume_yes: bool) -> None:
    changed = [rel for rel in LIVE if not (root / rel).is_file() or
               digest(root / rel) != digest(source / rel)]
    print(f"\nRepair plan for {root}\n"
          f"  Matching build : {identity}\n"
          f"  Original set   : verified; {len(changed)}/5 installed files differ or are missing\n"
          "  Scope          : Resolve binary and four FFmpeg libraries\n"
          "  Next           : rebuild the AAC fix from these originals in a temporary tree\n"
          "  Backups        : replace old unbound backups with this verified original set\n"
          "  On failure     : restore the previous installation, including its old backups",
          file=sys.stderr, flush=True)
    if assume_yes:
        note("Repair explicitly confirmed by --yes.")
        return
    if not sys.stdin.isatty():
        raise RuntimeError("Repair awaits confirmation. Run interactively, or add --yes "
                           "with --installer to confirm this repair explicitly.")
    while True:
        print("Type REPAIR and press Enter to continue, or q to stop: ",
              end="", file=sys.stderr, flush=True)
        answer = sys.stdin.readline()
        if not answer or answer.strip().lower() == "q":
            raise RuntimeError("Repair cancelled. Installed files were not changed.")
        if answer.strip() == "REPAIR":
            return


@contextmanager
def prepared_source(root: Path, installer: Path | None,
                    assume_yes: bool = False) -> Iterator[Path]:
    identity = build_identity(root / LIVE[0])
    note(f"Original repair source must match Resolve build {identity}.")
    while True:
        selected = installer if installer is not None else ask_path()
        with tempfile.TemporaryDirectory(prefix="aac-fix-originals-") as temporary:
            source = Path(temporary)
            try:
                extract_source(selected.expanduser().resolve(), source)
                validate_source(source, identity)
            except (OSError, ValueError, LookupError,
                    RuntimeError, subprocess.SubprocessError) as exc:
                if not sys.stdin.isatty():
                    raise
                note(f"Source rejected: {exc}\n    No installed files changed. "
                     "Correct the source or install the missing tool, then provide its path again.")
                installer = None
                continue
            confirm(root, source, identity, assume_yes)
            yield source
            return
