"""Installed version detection must not confuse supported/latest with installed."""
from pathlib import Path
import subprocess

import pytest

from aacpatch import installation as info

ELF = b"\x7fELF\x02\x01" + b"\x00" * 58


def metadata(version="21.2.2", build="0009", edition="studio"):
    return (f"\x00release/{version}\x00{version}.{build}\x00padding\x00"
            f"{version}.{build}_{edition}\x00").encode()


@pytest.mark.parametrize("version,build,edition,label", [
    ("21.2.2", "0009", "studio", "DaVinci Resolve Studio 21.2.2 (build 9)"),
    ("21.0.4", "0006", "studio", "DaVinci Resolve Studio 21.0.4 (build 6)"),
    ("21.1.0", "0012", "free", "DaVinci Resolve Free 21.1.0 (build 12)"),
])
def test_detects_version_build_and_edition(tmp_path, version, build, edition, label):
    binary = tmp_path / "resolve"
    binary.write_bytes(ELF + metadata(version, build, edition))
    assert info.detect(binary).label == label


def test_edition_tokens_work_without_release_branch_when_corroborated(tmp_path):
    binary = tmp_path / "resolve"
    binary.write_bytes(ELF + b"\x0021.0.4.0006\x00padding\x0021.0.4.0006_studio\x00")
    assert info.detect(binary).edition == "Studio"


def test_release_metadata_does_not_invent_an_edition(tmp_path):
    binary = tmp_path / "resolve"
    binary.write_bytes(ELF + b"\x00release/21.1.0\x0021.1.0.0012\x00")
    found = info.detect(binary)
    assert found.version == "21.1.0"
    assert found.build == 12
    assert found.edition is None
    assert "edition unknown" in found.label


@pytest.mark.parametrize("data", [
    b"",
    metadata(),  # not an ELF
    ELF + b"dependency 21.2.2.0009_studio",  # unterminated/unrelated token
    ELF + b"\x0021.2.2.0009_studio\x00",  # no corroborating plain version
    ELF + b"\x00release/21.2.2\x0021.0.4.0006\x00",  # conflicting branch/build
    ELF + metadata() + metadata("21.0.4", "0006"),  # ambiguous Resolve metadata
])
def test_unknown_or_ambiguous_metadata_never_falls_back_to_latest(tmp_path, data):
    binary = tmp_path / "DaVinci_Resolve_Studio_21.2.2_Linux"
    binary.write_bytes(data)
    assert info.detect(binary) is None


def test_missing_binary_is_unknown(tmp_path):
    assert info.detect(tmp_path / "missing") is None


@pytest.mark.parametrize("split", range(1, 16))
def test_metadata_spanning_read_boundaries(tmp_path, monkeypatch, split):
    monkeypatch.setattr(info, "CHUNK_SIZE", 128)
    binary = tmp_path / "resolve"
    binary.write_bytes(ELF + b"x" * (128 - len(ELF) - split) + metadata())
    assert info.detect(binary).label == "DaVinci Resolve Studio 21.2.2 (build 9)"


def test_status_labels_distinguish_legacy_partial_and_verified(tmp_path, monkeypatch):
    monkeypatch.setattr(info, "patched", lambda _path: True)
    monkeypatch.setattr(info, "read_state", lambda _root: None)
    assert "legacy/unverified" in info.patch_label(tmp_path)
    monkeypatch.setattr(info, "read_state", lambda _root: {"installed": {}})
    monkeypatch.setattr(info, "matches", lambda *_args: True)
    assert "install record matches" in info.patch_label(tmp_path)
    monkeypatch.setattr(info, "patched", lambda _path: False)
    monkeypatch.setattr(info, "legacy_reason", lambda *_args, **_kw: "mixed libraries")
    assert "partial/unverified" in info.patch_label(tmp_path)
    monkeypatch.setattr(info, "legacy_reason", lambda *_args, **_kw: None)
    assert info.patch_label(tmp_path) == "not installed"


def test_recovery_state_and_failed_inspection_are_explicit(tmp_path, monkeypatch):
    def unavailable(_root):
        raise subprocess.CalledProcessError(1, "readelf")

    monkeypatch.setattr(info, "read_state", unavailable)
    assert "unknown/unverified" in info.patch_label(tmp_path)
    (tmp_path / info.JOURNAL).mkdir()
    assert "recovery required" in info.patch_label(tmp_path)


@pytest.mark.parametrize("command", [["aac-fix", "recover"], ["aac-patch-tree", "recover"]])
def test_startup_version_is_shown_once_before_recovery(tmp_path, command):
    root = tmp_path / "resolve"
    (root / "bin").mkdir(parents=True)
    (root / "libs").mkdir()
    (root / "bin/resolve").write_bytes(ELF + metadata())
    repo = Path(__file__).resolve().parents[1]
    result = subprocess.run([str(repo / command[0]), command[1], str(root)],
                            capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    output = result.stdout + result.stderr
    label = "DaVinci Resolve Studio 21.2.2 (build 9)"
    assert output.count(label) == 1
    assert output.index(label) < output.index("No interrupted operation")
    assert "\x1b" not in output
