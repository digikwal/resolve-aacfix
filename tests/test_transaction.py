"""Installation safety across upgrades, failed writes, and interrupted commits."""
from pathlib import Path
import subprocess

import pytest

from aacpatch import transaction as tx


@pytest.fixture
def root(tmp_path, monkeypatch):
    # These synthetic byte strings test transaction writes rather than ELF/codec
    # recognition. Legacy detection with real ELF fixtures lives in test_repair.
    monkeypatch.setattr("aacpatch.repair.legacy_reason", lambda _root, _patched, **_kw: None)
    tree = tmp_path / "resolve"
    (tree / "bin").mkdir(parents=True)
    (tree / "libs").mkdir()
    for rel in tx.LIVE:
        (tree / rel).write_bytes(b"new stock " + rel.encode())
    return tree


@pytest.fixture
def patcher(tmp_path):
    script = tmp_path / "patcher"
    script.write_text('''#!/usr/bin/env python3
import pathlib, shutil, sys
r = pathlib.Path(sys.argv[-1])
libs = ("libavcodec.so.60.3.100", "libavformat.so.60.3.100",
        "libavutil.so.58.2.100", "libswscale.so.7.1.100")
live = ("bin/resolve", *("libs/"+x for x in libs))
bak = ("bin/resolve.aac-orig", *("libs/_bmd_orig/"+x for x in libs))
if sys.argv[1] == "_apply":
    for a,b in zip(live,bak):
        if sys.argv[3] == "keep" and not (r/b).exists():
            (r/b).parent.mkdir(exist_ok=True)
            shutil.copy2(r/a,r/b)
        (r/a).write_bytes(b"patched " + a.encode())
else:
    for a,b in zip(live,bak):
        (r/b).replace(r/a)
''')
    script.chmod(0o755)
    return script


def files(root):
    return {p: (root / p).read_bytes() for p in tx.PATHS if (root / p).is_file()}


def apply(root, patcher, monkeypatch, is_patched=False):
    monkeypatch.setattr(tx, "patched", lambda _path: is_patched)
    tx.execute(patcher, "apply", root, "keep", [])


def test_install_and_revert_restore_entire_set(root, patcher, monkeypatch):
    before = files(root)
    apply(root, patcher, monkeypatch)
    assert tx.matches(root, tx.read_state(root)["installed"])
    assert set(tx.read_state(root)["original"]) == set(tx.BACKUPS)
    monkeypatch.setattr(tx, "patched", lambda _path: True)
    tx.execute(patcher, "revert", root, "keep", [])
    assert files(root) == before
    assert not (root / tx.JOURNAL).exists()


def test_upgrade_refreshes_every_old_backup(root, patcher, monkeypatch):
    expected = files(root)
    for rel in tx.BACKUPS:
        path = root / rel
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"old Resolve version")
    apply(root, patcher, monkeypatch)
    for live, backup in zip(tx.LIVE, tx.BACKUPS, strict=True):
        assert (root / backup).read_bytes() == expected[live]


def test_revert_refuses_to_downgrade_after_vendor_upgrade(root, patcher, monkeypatch):
    apply(root, patcher, monkeypatch)
    (root / tx.LIVE[0]).write_bytes(b"vendor upgrade")
    before = files(root)
    with pytest.raises(RuntimeError, match="changed since"):
        tx.execute(patcher, "revert", root, "keep", [])
    assert files(root) == before


@pytest.mark.parametrize("fail_at", range(len(tx.PATHS)))
def test_every_commit_write_failure_rolls_back(root, patcher, monkeypatch, fail_at):
    before = files(root)
    replace = tx.os.replace
    count = 0

    def fail_once(source, target):
        nonlocal count
        if Path(source).is_relative_to(root / tx.JOURNAL / "stage"):
            if count == fail_at:
                count += 1
                raise OSError("simulated disk-full/rename failure")
            count += 1
        return replace(source, target)

    monkeypatch.setattr(tx.os, "replace", fail_once)
    # Some metadata files are absent and are removed rather than replaced.
    try:
        apply(root, patcher, monkeypatch)
    except OSError:
        assert files(root) == before
    else:
        assert fail_at >= count
    assert not (root / tx.JOURNAL).exists()


def test_preparation_failure_changes_no_files(root, tmp_path, monkeypatch):
    before = files(root)
    script = tmp_path / "fail"
    script.write_text('#!/bin/sh\nexit 1\n')
    script.chmod(0o755)
    with pytest.raises(RuntimeError, match="Preparation failed"):
        apply(root, script, monkeypatch)
    assert files(root) == before
    assert not (root / tx.JOURNAL).exists()


def test_interrupted_commit_can_be_recovered(root, patcher, monkeypatch):
    before = files(root)
    journal = root / tx.JOURNAL
    journal.mkdir()
    tx.write_json(journal / "journal.json", tx.snapshot(root, journal))
    (root / tx.LIVE[0]).write_bytes(b"partly committed")
    tx.execute(patcher, "recover", root, "keep", [])
    assert files(root) == before


def test_corrupt_recovery_copy_is_refused_before_any_restore(root, patcher):
    journal = root / tx.JOURNAL
    journal.mkdir()
    tx.write_json(journal / "journal.json", tx.snapshot(root, journal))
    (journal / "before-1").write_bytes(b"corrupt")
    before = files(root)
    with pytest.raises(RuntimeError, match="Corrupt recovery"):
        tx.execute(patcher, "recover", root, "keep", [])
    assert files(root) == before
    assert journal.exists()


def test_completed_transaction_is_not_rolled_back(root, patcher):
    journal = root / tx.JOURNAL
    journal.mkdir()
    tx.write_json(journal / "complete.json", {"complete": True})
    before = files(root)
    tx.execute(patcher, "recover", root, "keep", [])
    assert files(root) == before


def test_cleanup_failure_cannot_turn_completed_commit_into_pending_recovery(
        root, patcher, monkeypatch):
    remove = tx.shutil.rmtree

    def fail_cleanup(path, *args, **kwargs):
        if Path(path).name == tx.COMPLETED:
            raise OSError("simulated interruption during cleanup")
        return remove(path, *args, **kwargs)

    monkeypatch.setattr(tx.shutil, "rmtree", fail_cleanup)
    apply(root, patcher, monkeypatch)
    assert not (root / tx.JOURNAL).exists()
    assert (root / tx.COMPLETED).exists()
    before = files(root)
    monkeypatch.setattr(tx.shutil, "rmtree", remove)
    tx.execute(patcher, "recover", root, "keep", [])
    assert files(root) == before
    assert not (root / tx.COMPLETED).exists()


def test_symlink_targets_are_refused(root, patcher, monkeypatch, tmp_path):
    victim = tmp_path / "untouched"
    victim.write_bytes(b"safe")
    (root / tx.LIVE[0]).unlink()
    (root / tx.LIVE[0]).symlink_to(victim)
    with pytest.raises(RuntimeError, match="symbolic link"):
        apply(root, patcher, monkeypatch)
    assert victim.read_bytes() == b"safe"


def test_revert_requires_all_backups_verified(root, patcher, monkeypatch):
    apply(root, patcher, monkeypatch)
    (root / tx.BACKUPS[2]).write_bytes(b"corrupt library backup")
    before = files(root)
    with pytest.raises(RuntimeError, match="missing or corrupt"):
        tx.execute(patcher, "revert", root, "keep", [])
    assert files(root) == before


def test_no_backups_mode_installs_but_cannot_reapply(root, patcher, monkeypatch):
    monkeypatch.setattr(tx, "patched", lambda _path: False)
    tx.execute(patcher, "apply", root, "remove", [])
    assert not any((root / p).exists() for p in tx.BACKUPS)
    monkeypatch.setattr(tx, "patched", lambda _path: True)
    with pytest.raises(RuntimeError, match="complete verified original"):
        tx.execute(patcher, "apply", root, "keep", [])


def test_directory_lock_blocks_second_operation(root, patcher):
    import fcntl
    import os
    import sys

    descriptor = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        result = subprocess.run([sys.executable, "-m", "aacpatch.transaction", "recover",
                                 str(root), "--script", str(patcher)],
                                capture_output=True, text=True, timeout=5)
        assert result.returncode == 1
        assert "Another install" in result.stderr
        assert not (root / tx.JOURNAL).exists()
    finally:
        os.close(descriptor)


def test_health_never_accepts_garbage_libraries(root):
    from aacpatch.health import check
    assert check(root / "libs")["state"] == "unknown"


def test_runpath_check_rejects_untrusted_search_path():
    expression = r'\((RUNPATH|RPATH)\).*\[\$ORIGIN\]'
    for kind in ("RUNPATH", "RPATH"):
        for value, expected in (("/tmp/untrusted", 1), ("$ORIGIN", 0), ("", 1)):
            result = subprocess.run(["grep", "-qE", expression],
                                    input=f"({kind}) Library runpath: [{value}]\n", text=True)
            assert result.returncode == expected
