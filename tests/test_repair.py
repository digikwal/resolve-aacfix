"""Legacy detection, source identity, consent, extraction and repair rollback."""
from io import StringIO
from pathlib import Path
import shutil
import struct
import subprocess

import pytest

from aacpatch import repair
from aacpatch import transaction as tx
from test_transaction import files, patcher as patcher, root as root


class TerminalInput(StringIO):
    def isatty(self):
        return True


@pytest.fixture
def source(tmp_path):
    tree = tmp_path / "pristine"
    for rel in tx.LIVE:
        target = tree / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"pristine " + rel.encode())
    return tree


@pytest.fixture
def fake_source_checks(monkeypatch):
    # Transaction tests use plain byte fixtures. Real ELF identity and validation
    # are tested independently below, and against the supplied 21.2.2 installer.
    monkeypatch.setattr(repair, "build_identity", lambda _path: "test-build")
    monkeypatch.setattr(repair, "validate_source", lambda _source, _identity: None)


def test_unbound_patched_binary_needs_original_source(tmp_path):
    assert "no verified install record" in repair.legacy_reason(tmp_path, True)


def test_unbound_backup_needs_repair_even_with_original_binary(source):
    (source / tx.BACKUPS[0]).touch()
    assert "Unbound backups" in repair.legacy_reason(source, False)


def test_missing_library_needs_repair(tmp_path):
    assert "missing" in repair.legacy_reason(tmp_path, False)


def test_truncated_library_needs_repair(source):
    assert "damaged" in repair.legacy_reason(source, False)


def test_mixed_libraries_need_repair_even_if_codec_is_stock(source, monkeypatch):
    monkeypatch.setattr(repair, "check_elf", lambda _path: None)
    for name in tx.LIBS:
        (source / "libs" / name).write_bytes(repair.STOCK_MARKER)
    assert repair.legacy_reason(source, False) is None
    (source / "libs" / tx.LIBS[1]).write_bytes(b"AAC enabled libavformat")
    assert "libavformat" in repair.legacy_reason(source, False)


def test_marker_across_chunk_boundary_is_detected(tmp_path):
    path = tmp_path / "library"
    path.write_bytes(b"x" * (1024 * 1024 - 4) + repair.STOCK_MARKER)
    assert repair.contains(path, repair.STOCK_MARKER)


def test_gnu_build_identity_for_normal_elf():
    path = Path(shutil.which("true") or "/bin/true")
    assert repair.build_identity(path).startswith("gnu:")


def test_readonly_fingerprint_survives_code_changes_but_rejects_other_build(tmp_path, monkeypatch):
    binary = tmp_path / "resolve"
    binary.write_bytes(b"header".ljust(128, b"\x00") + b"R" * (1024 * 1024))

    def readelf(*args):
        text = "" if args[0] == "-n" else \
            " [15] .rodata PROGBITS 000000000a000000 000080 100000 00 A 0 0 16"
        return subprocess.CompletedProcess(args, 0, text, "")

    monkeypatch.setattr(repair, "readelf", readelf)
    identity = repair.build_identity(binary)
    assert identity.startswith("rodata-sha256:")
    with binary.open("r+b") as stream:
        stream.write(b"patched instructions")
    assert repair.build_identity(binary) == identity
    with binary.open("r+b") as stream:
        stream.seek(129)
        stream.write(b"S")
    assert repair.build_identity(binary) != identity
    binary.write_bytes(b"truncated")
    with pytest.raises(RuntimeError, match="truncated"):
        repair.build_identity(binary)


def test_wrong_build_rejected_before_patch_or_commit(source, monkeypatch):
    monkeypatch.setattr(repair, "build_identity", lambda _path: "different-build")
    with pytest.raises(RuntimeError, match="does not match"):
        repair.validate_source(source, "installed-build")


def test_source_validation_refuses_patched_binary(tmp_path):
    path = tmp_path / "resolve"
    path.write_bytes(b"not an ELF")
    with pytest.raises(RuntimeError, match="Invalid ELF"):
        repair.check_elf(path, executable=True)


def test_malformed_or_truncated_installer_is_not_accepted(tmp_path):
    path = tmp_path / "installer.run"
    header = bytearray(96)
    header[:4] = b"hsqs"
    struct.pack_into("<I", header, 12, 131072)
    struct.pack_into("<HH", header, 28, 4, 0)
    struct.pack_into("<Q", header, 40, 100000)
    path.write_bytes(header)
    with pytest.raises(RuntimeError, match="complete"):
        repair.squashfs_offset(path)


@pytest.mark.skipif(not shutil.which("mksquashfs") or not shutil.which("unsquashfs"),
                    reason="squashfs-tools not installed")
def test_installer_is_only_read_never_executed(source, tmp_path):
    image = tmp_path / "source.squashfs"
    subprocess.run(["mksquashfs", str(source), str(image), "-noappend", "-processors", "1",
                    "-quiet", "-no-progress"], check=True, capture_output=True)
    marker = tmp_path / "must-not-be-created"
    installer = tmp_path / "installer with spaces.run"
    installer.write_bytes(f"#!/bin/sh\ntouch '{marker}'\nexit 99\n".encode() + image.read_bytes())
    installer.chmod(0o755)
    output = tmp_path / "output"
    output.mkdir()
    repair.extract_source(installer, output)
    assert not marker.exists()
    assert all((output / rel).read_bytes() == (source / rel).read_bytes() for rel in tx.LIVE)


def test_path_prompt_accepts_quoted_spaces_and_can_cancel(monkeypatch, tmp_path):
    path = tmp_path / "folder with spaces"
    monkeypatch.setattr(repair.sys, "stdin", TerminalInput(f'"{path}"\n'))
    assert repair.ask_path() == path
    monkeypatch.setattr(repair.sys, "stdin", TerminalInput("q\n"))
    with pytest.raises(RuntimeError, match="cancelled"):
        repair.ask_path()


def test_noninteractive_missing_source_and_confirmation_stop(monkeypatch, root, source):
    monkeypatch.setattr(repair.sys, "stdin", StringIO(""))
    with pytest.raises(RuntimeError, match="Original installer required"):
        repair.ask_path()
    with pytest.raises(RuntimeError, match="awaits confirmation"):
        repair.confirm(root, source, "identity", False)


def test_confirmation_requires_exact_word_and_respects_cancellation(monkeypatch, root, source):
    monkeypatch.setattr(repair.sys, "stdin", TerminalInput("\nyes\nq\n"))
    with pytest.raises(RuntimeError, match="cancelled"):
        repair.confirm(root, source, "identity", False)
    monkeypatch.setattr(repair.sys, "stdin", TerminalInput("\nREPAIR\n"))
    repair.confirm(root, source, "identity", False)


def test_rejected_source_can_be_reselected_interactively(
        root, source, tmp_path, monkeypatch, fake_source_checks):
    monkeypatch.setattr(repair.sys, "stdin", TerminalInput(f"{source}\nREPAIR\n"))
    with repair.prepared_source(root, tmp_path / "missing", False) as prepared:
        assert all((prepared / rel).exists() for rel in tx.LIVE)
    assert not prepared.exists()


def test_error_after_source_yield_is_not_retried(root, source, fake_source_checks):
    with pytest.raises(RuntimeError, match="transaction failed"):
        with repair.prepared_source(root, source, True) as prepared:
            raise RuntimeError("transaction failed")
    assert not prepared.exists()


def test_repair_replaces_unbound_backups_with_pristine_set(
        root, source, patcher, monkeypatch, fake_source_checks):
    for rel in tx.BACKUPS:
        path = root / rel
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"corrupt or wrong-version legacy backup")
    monkeypatch.setattr(tx, "patched", lambda _path: True)
    tx.execute(patcher, "repair", root, "keep", [], source, True)
    for live, backup in zip(tx.LIVE, tx.BACKUPS, strict=True):
        assert (root / backup).read_bytes() == (source / live).read_bytes()
    assert tx.read_state(root)["repair_build_identity"] == "test-build"
    tx.execute(patcher, "revert", root, "keep", [])
    assert all((root / rel).read_bytes() == (source / rel).read_bytes() for rel in tx.LIVE)


def test_repair_handles_missing_library(root, source, patcher, monkeypatch, fake_source_checks):
    (root / tx.LIVE[2]).unlink()
    monkeypatch.setattr(tx, "patched", lambda _path: False)
    tx.execute(patcher, "repair", root, "keep", [], source, True)
    assert all((root / rel).exists() for rel in tx.LIVE)


def test_failed_repair_restores_damaged_original_state_and_old_backups(
        root, source, patcher, monkeypatch, fake_source_checks):
    (root / tx.LIVE[2]).unlink()
    (root / tx.BACKUPS[0]).write_bytes(b"legacy backup")
    before = files(root)
    replace = tx.os.replace
    failed = False

    def fail_commit_once(old, new):
        nonlocal failed
        if not failed and Path(old).is_relative_to(root / tx.JOURNAL / "stage"):
            if str(old).endswith(tx.LIVE[1]):
                failed = True
                raise OSError("disk full")
        return replace(old, new)

    monkeypatch.setattr(tx.os, "replace", fail_commit_once)
    monkeypatch.setattr(tx, "patched", lambda _path: True)
    with pytest.raises(OSError, match="disk full"):
        tx.execute(patcher, "repair", root, "keep", [], source, True)
    assert files(root) == before
    assert not (root / tx.JOURNAL).exists()


def test_legacy_install_automatically_enters_repair(
        root, source, patcher, monkeypatch, fake_source_checks):
    monkeypatch.setattr(repair, "legacy_reason", lambda _root, _patched: "legacy/mixed files")
    monkeypatch.setattr(repair, "ask_path", lambda: source)
    monkeypatch.setattr(tx, "patched", lambda _path: True)
    tx.execute(patcher, "apply", root, "keep", [], assume_yes=True)
    assert tx.read_state(root)["repair_build_identity"] == "test-build"


def test_repair_cannot_drop_pristine_backups(root, source, patcher, monkeypatch):
    monkeypatch.setattr(tx, "patched", lambda _path: False)
    with pytest.raises(RuntimeError, match="requires --originals keep"):
        tx.execute(patcher, "repair", root, "remove", [], source, True)


def test_corrupt_install_record_enters_repair(
        root, source, patcher, monkeypatch, fake_source_checks):
    (root / tx.STATE).write_bytes(b"interrupted or legacy invalid JSON")
    monkeypatch.setattr(repair, "ask_path", lambda: source)
    monkeypatch.setattr(tx, "patched", lambda _path: False)
    tx.execute(patcher, "apply", root, "keep", [], assume_yes=True)
    assert tx.read_state(root)["repair_build_identity"] == "test-build"


def test_wrong_source_and_cancelled_confirmation_leave_installed_files_unchanged(
        root, source, patcher, monkeypatch, fake_source_checks):
    before = files(root)
    monkeypatch.setattr(tx, "patched", lambda _path: False)
    monkeypatch.setattr(repair.sys, "stdin", StringIO(""))
    with pytest.raises(RuntimeError, match="awaits confirmation"):
        tx.execute(patcher, "repair", root, "keep", [], source, False)
    assert files(root) == before
    assert not (root / tx.JOURNAL).exists()

    def wrong_build(_source, _identity):
        raise RuntimeError("wrong installer build")

    monkeypatch.setattr(repair, "validate_source", wrong_build)
    with pytest.raises(RuntimeError, match="wrong installer build"):
        tx.execute(patcher, "repair", root, "keep", [], source, True)
    assert files(root) == before
    assert not (root / tx.JOURNAL).exists()
