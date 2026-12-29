"""Stage complete installs and journal every replacement for recoverable rollback.

No third-party imports: recovery must work even when patching dependencies fail.
The journal lives on the target filesystem. It survives SIGKILL/power loss;
ordinary errors, SIGTERM and Ctrl-C roll back before returning.
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
from typing import BinaryIO

LIBS = ("libavcodec.so.60.3.100", "libavformat.so.60.3.100",
        "libavutil.so.58.2.100", "libswscale.so.7.1.100")
LIVE = ("bin/resolve", *(f"libs/{name}" for name in LIBS))
BACKUPS = ("bin/resolve.aac-orig", *(f"libs/_bmd_orig/{name}" for name in LIBS))
STATE = "bin/.aac-fix-state.json"
PATHS = (*LIVE, *BACKUPS, "bin/.resolve.aac-orig.sha256", STATE)
JOURNAL = ".aac-fix-transaction"
COMPLETED = ".aac-fix-completed"


def note(message: str) -> None:
    print(f"    {message}", file=sys.stderr, flush=True)


def wait_until_closed() -> None:
    while True:
        result = subprocess.run(["pgrep", "-x", "resolve"], capture_output=True, text=True)
        if result.returncode == 1:
            return
        if result.returncode != 0:
            raise RuntimeError("Cannot check whether Resolve is running. Install procps and retry.")
        note("[Action required] Close DaVinci Resolve before installing prepared files. "
             f"Running PID(s): {', '.join(result.stdout.split())}")
        if not sys.stdin.isatty():
            raise RuntimeError("Resolve is running. Close it and retry in an interactive terminal.")
        print("Press Enter when ready, or type q and Enter to stop: ",
              end="", file=sys.stderr, flush=True)
        if sys.stdin.readline() != "\n":
            raise RuntimeError("Stopped without installing the prepared files.")


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() if sys.version_info >= (3, 11) \
            else _digest_stream(stream)


def _digest_stream(stream: BinaryIO) -> str:
    checksum = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        checksum.update(chunk)
    return checksum.hexdigest()


def sync_dir(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def discard_journal(root: Path, journal: Path) -> None:
    # First atomically retire the entire journal. An interruption during deletion
    # must never leave half a journal that would be mistaken for pending recovery.
    completed = root / COMPLETED
    os.replace(journal, completed)
    sync_dir(root)
    try:
        shutil.rmtree(completed)
        sync_dir(root)
    except OSError as exc:
        note(f"Files committed. Temporary cleanup will retry on the next operation: {exc}")


def write_json(path: Path, value: dict) -> None:
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    sync_dir(path.parent)


def check_paths(root: Path) -> None:
    # Refuse symlink traversal in privileged copies/recovery, including parents.
    for rel in PATHS:
        path = root / rel
        for item in (path, *path.parents):
            if item == root:
                break
            if item.is_symlink():
                raise RuntimeError(f"Refusing symbolic link: {item}")
        if path.exists() and not path.is_file():
            raise RuntimeError(f"Expected a regular file: {path}")


def read_state(root: Path) -> dict | None:
    path = root / STATE
    if not path.exists():
        return None
    value = json.loads(path.read_text())
    def valid_hashes(hashes: object, paths: tuple[str, ...], exact: bool) -> bool:
        return (isinstance(hashes, dict) and (set(hashes) == set(paths) if exact
                                             else set(hashes) <= set(paths)) and
                all(isinstance(checksum, str) and re.fullmatch(r"[0-9a-f]{64}", checksum)
                    for checksum in hashes.values()))

    if not isinstance(value, dict) or value.get("format") != 1 or \
            not valid_hashes(value.get("installed"), LIVE, True) or \
            not valid_hashes(value.get("original"), BACKUPS, False):
        raise RuntimeError("Invalid install record. Reinstall stock Resolve before continuing.")
    return value


def matches(root: Path, hashes: dict) -> bool:
    return all((root / rel).is_file() and digest(root / rel) == checksum
               for rel, checksum in hashes.items())


def snapshot(root: Path, journal: Path) -> dict:
    """Durable rollback copies; never mutate live files until this is complete."""
    entries = {}
    for index, rel in enumerate(PATHS):
        source = root / rel
        backup = journal / f"before-{index}"
        if source.exists():
            shutil.copy2(source, backup)
            with backup.open("rb") as stream:
                os.fsync(stream.fileno())
            entries[rel] = {"backup": backup.name, "sha256": digest(backup)}
        else:
            entries[rel] = None
    return {"format": 1, "entries": entries,
            "backup_directory_existed": (root / "libs/_bmd_orig").exists()}


def rollback(root: Path, journal: Path) -> None:
    record = json.loads((journal / "journal.json").read_text())
    if record.get("format") != 1 or set(record["entries"]) != set(PATHS):
        raise RuntimeError(f"Invalid recovery journal. Keep {journal} for manual recovery.")
    # Verify ALL backups before restoring even one file. Do not trust journal paths.
    for index, rel in enumerate(PATHS):
        entry = record["entries"][rel]
        if entry is not None:
            expected = f"before-{index}"
            backup = journal / expected
            if entry["backup"] != expected or backup.is_symlink() or \
                    not backup.is_file() or digest(backup) != entry["sha256"]:
                raise RuntimeError(f"Corrupt recovery copy: {backup}. Keep the journal.")
    for index, rel in enumerate(PATHS):
        target = root / rel
        entry = record["entries"][rel]
        if entry is None:
            target.unlink(missing_ok=True)
        else:
            target.parent.mkdir(exist_ok=True)
            # Keep the journal copy intact so recovery itself can be retried.
            # A hard link needs no extra file data space when rollback follows
            # ENOSPC. The journal and targets are on the same filesystem.
            temp = journal / "restore.tmp"
            temp.unlink(missing_ok=True)
            os.link(journal / f"before-{index}", temp)
            os.replace(temp, target)
        if target.parent.exists():
            sync_dir(target.parent)
    if not record.get("backup_directory_existed", True):
        backup_dir = root / "libs/_bmd_orig"
        if backup_dir.is_dir() and not any(backup_dir.iterdir()):
            backup_dir.rmdir()
            sync_dir(backup_dir.parent)
    discard_journal(root, journal)


def commit(root: Path, stage: Path, journal: Path) -> None:
    for rel in PATHS:
        source, target = stage / rel, root / rel
        if source.exists():
            target.parent.mkdir(exist_ok=True)
            with source.open("rb") as stream:
                os.fsync(stream.fileno())
            os.replace(source, target)
        else:
            target.unlink(missing_ok=True)
        if target.parent.exists():
            sync_dir(target.parent)
    # A completed marker distinguishes a successful commit from an interruption
    # during journal cleanup. Recovery must not undo an already completed run.
    write_json(journal / "complete.json", {"complete": True})


def patched(binary: Path) -> bool:
    result = subprocess.run(["readelf", "-lW", str(binary)],
                            capture_output=True, text=True, check=True)
    return sum(line.lstrip().startswith("LOAD ") for line in result.stdout.splitlines()) > 4


def execute(script: Path, operation: str, root: Path, keep: str, extra: list[str],
            installer: Path | None = None, assume_yes: bool = False) -> None:
    check_paths(root)
    completed = root / COMPLETED
    if completed.is_symlink():
        raise RuntimeError(f"Refusing symbolic link: {completed}")
    if completed.exists():
        shutil.rmtree(completed)
        sync_dir(root)
        note("Removed temporary files from the previous completed operation.")
    if operation == "recover":
        journal = root / JOURNAL
        if journal.is_symlink():
            raise RuntimeError(f"Refusing symbolic link: {journal}")
        if not journal.exists():
            note("No interrupted operation to recover.")
        elif (journal / "complete.json").exists():
            discard_journal(root, journal)
            note("Previous operation completed; recovery files cleaned up.")
        elif (journal / "journal.json").exists():
            rollback(root, journal)
            note("Recovered the complete installation from before the interrupted operation.")
        else:
            # Staging was interrupted before the journal was published: no live writes.
            shutil.rmtree(journal)
            sync_dir(root)
            note("Discarded interrupted staging. Installed files were not changed.")
        return
    if (root / JOURNAL).exists():
        raise RuntimeError("An interrupted operation needs recovery. Close Resolve, then run:\n"
                           f"    {script} recover '{root}'\n"
                           "Installation has not continued.")
    from . import repair
    try:
        state = read_state(root)
    except (ValueError, RuntimeError) as exc:
        if operation not in ("apply", "repair"):
            raise
        state = None
        reason = f"The previous install record cannot be trusted: {exc}"
    else:
        reason = None
    is_patched = patched(root / LIVE[0])
    if operation in ("apply", "repair"):
        if state is None and reason is None:
            reason = repair.legacy_reason(root, is_patched)
        elif not is_patched and reason is None:
            reason = repair.legacy_reason(root, False, consider_backups=False)
        if operation == "repair" or installer is not None or reason:
            if keep != "keep":
                raise RuntimeError("Repair requires --originals keep to retain verified originals.")
            note(f"Repair required: {reason or 'an original installer was requested explicitly.'}")
            with repair.prepared_source(root, installer, assume_yes) as source:
                _execute_change(script, "apply", root, keep, extra,
                                state=None, is_patched=False, repair_source=source)
            return
    _execute_change(script, operation, root, keep, extra, state, is_patched)


def _execute_change(script: Path, operation: str, root: Path, keep: str, extra: list[str],
                    state: dict | None, is_patched: bool,
                    repair_source: Path | None = None) -> None:
    if operation == "revert":
        if not state:
            if not is_patched and not any((root / p).exists() for p in BACKUPS):
                note("Already original; nothing to restore.")
                return
            raise RuntimeError("Backups have no version binding. Reinstall stock Resolve; "
                               "restoring these backups could downgrade your installation.")
        if not matches(root, state["installed"]):
            raise RuntimeError("Resolve changed since this fix was installed. Old backups will "
                               "not be restored. Reinstall stock Resolve, then install the fix.")
        original = state.get("original", {})
        if set(original) != set(BACKUPS) or not matches(root, original):
            raise RuntimeError("Original files are missing or corrupt. Reinstall stock Resolve.")
    elif is_patched:
        if not state or not matches(root, state["installed"]):
            raise RuntimeError("Patched binary has no matching install record. Reinstall stock "
                               "Resolve before applying this version of the fix.")
        if set(state.get("original", {})) != set(BACKUPS) or \
                not matches(root, state["original"]):
            raise RuntimeError("A complete verified original set is required to re-apply. "
                               "Run aac-fix repair with the matching original installer.")
    for rel in LIVE:
        if repair_source is None and not (root / rel).is_file():
            raise RuntimeError(f"Missing required file: {root / rel}. Repair Resolve first.")

    journal = root / JOURNAL
    journal.mkdir(mode=0o700)
    stage = journal / "stage"
    stage.mkdir()
    ready = False
    try:
        note(f"Target installation: {root}")
        note("[1/4] Preparing a complete temporary installation and rollback copies.")
        (stage / "bin").mkdir()
        (stage / "libs").mkdir()
        for rel in PATHS:
            source, target = root / rel, stage / rel
            if source.exists():
                target.parent.mkdir(exist_ok=True)
                shutil.copy2(source, target)
        if repair_source is not None:
            for rel in LIVE:
                shutil.copyfile(repair_source / rel, stage / rel)
                (stage / rel).chmod(0o755)
            note("Prepared a clean baseline from the matching installer; old backups are ignored.")
        if operation == "apply" and not is_patched:
            # Fresh stock binary (including an upgrade): discard ALL old backups
            # in staging and capture this installation's binary and libraries.
            if any((stage / rel).exists() for rel in BACKUPS):
                note("Stock binary detected: refreshing backups for this installation.")
            for rel in (*BACKUPS, "bin/.resolve.aac-orig.sha256", STATE):
                (stage / rel).unlink(missing_ok=True)
        detail = ("Locating patch sites and preparing AAC files. This may take a few minutes."
                  if operation == "apply" else "Verifying and preparing original files.")
        note("[2/4] " + detail)
        child = subprocess.Popen([str(script), f"_{operation}", "--originals", keep,
                                  *extra, str(stage)], start_new_session=True)
        try:
            while True:
                try:
                    result = child.wait(timeout=20)
                    break
                except subprocess.TimeoutExpired:
                    note("Still preparing files; installed files have not changed.")
            if result:
                raise RuntimeError("Preparation failed. Installed files have not changed.")
        finally:
            if child.poll() is None:
                os.killpg(child.pid, signal.SIGTERM)
                try:
                    child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    os.killpg(child.pid, signal.SIGKILL)
                    child.wait()
        (stage / STATE).unlink(missing_ok=True)
        if operation == "apply":
            original = {rel: digest(stage / rel) for rel in BACKUPS if (stage / rel).exists()}
            record = {"format": 1, "installed": {rel: digest(stage / rel) for rel in LIVE},
                      "original": original}
            if repair_source is not None:
                from .repair import build_identity
                record["repair_build_identity"] = build_identity(repair_source / LIVE[0])
                record["repair_source_sha256"] = digest(repair_source / LIVE[0])
            write_json(stage / STATE, record)
        if repair_source is not None:
            from .repair import build_identity
            if build_identity(root / LIVE[0]) != build_identity(repair_source / LIVE[0]):
                raise RuntimeError("Resolve changed while preparing repair. No files installed.")
        write_json(journal / "journal.json", snapshot(root, journal))
        ready = True
        wait_until_closed()
        note("[3/4] Installing the complete prepared set.")
        commit(root, stage, journal)
    except BaseException:
        if ready:
            note("Installation interrupted. Restoring the previous complete set...")
            rollback(root, journal)
            note("Previous installation restored. You can retry after fixing the reported problem.")
        else:
            shutil.rmtree(journal)
        raise
    else:
        discard_journal(root, journal)
        note("[4/4] Completed. " + ("Originals kept for uninstall." if keep == "keep"
                                    and operation == "apply" else "Files verified and installed."))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("apply", "revert", "recover", "repair"))
    parser.add_argument("root", type=Path)
    parser.add_argument("--script", type=Path, required=True)
    parser.add_argument("--originals", choices=("keep", "remove"), default="keep")
    parser.add_argument("--no-mkv", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--installer", type=Path, help="matching original .run or extracted tree")
    parser.add_argument("--yes", action="store_true", help="explicitly confirm unattended repair")
    args = parser.parse_args()
    root = args.root.resolve(strict=True)
    extra = (["--no-mkv"] if args.no_mkv else []) + (["--verbose"] if args.verbose else [])

    def interrupted(signum: int, _frame: object) -> None:
        raise KeyboardInterrupt(f"signal {signum}")

    signal.signal(signal.SIGTERM, interrupted)
    try:
        lock = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise RuntimeError("Another install, uninstall or recovery is running. "
                                   "Wait for it to finish, then retry.") from exc
            execute(args.script, args.operation, root, args.originals, extra,
                    args.installer, args.yes)
        finally:
            os.close(lock)
        return 0
    except (OSError, RuntimeError, ValueError,
            subprocess.SubprocessError, KeyboardInterrupt) as exc:
        print(f"[Stopped] {exc}", file=sys.stderr)
        if (root / JOURNAL).exists():
            note(f"Recovery files remain at {root / JOURNAL}. Keep Resolve closed; "
                 "run aac-fix recover before launching it.")
        return 1


if __name__ == "__main__":
    sys.exit(main())
