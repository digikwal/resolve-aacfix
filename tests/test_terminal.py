"""Required user actions wait for input and are rechecked before continuing."""
import os
from pathlib import Path
import pty
import select
import subprocess
import time

TERMINAL = Path(__file__).resolve().parents[1] / "scripts/terminal.sh"


def test_noninteractive_action_stops_without_hanging():
    result = subprocess.run(["bash", "-c", 'source "$1"; wait_for_user "Close Resolve"',
                             "test", str(TERMINAL)], input="", text=True, capture_output=True)
    assert result.returncode == 1
    assert "interactive terminal" in result.stderr
    assert "\x1b" not in result.stderr


def test_running_resolve_waits_and_rechecks_after_user_input(tmp_path):
    marker = tmp_path / "running"
    marker.touch()
    master, slave = pty.openpty()
    command = '''source "$1"
running_file="$2"
pgrep() { if [ -e "$running_file" ]; then echo 123; return 0; fi; return 1; }
wait_until_closed
echo CONTINUED
'''
    process = subprocess.Popen(["bash", "-c", command, "test", str(TERMINAL), str(marker)],
                               stdin=slave, stdout=slave, stderr=slave)
    os.close(slave)
    output = b""
    try:
        deadline = time.monotonic() + 5
        while b"Press Enter" not in output and time.monotonic() < deadline:
            if select.select([master], [], [], 0.1)[0]:
                output += os.read(master, 4096)
        assert b"Press Enter" in output
        assert process.poll() is None
        assert b"CONTINUED" not in output
        marker.unlink()
        os.write(master, b"\n")
        assert process.wait(timeout=5) == 0
        while select.select([master], [], [], 0.1)[0]:
            try:
                output += os.read(master, 4096)
            except OSError:
                break
        assert b"CONTINUED" in output
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        os.close(master)


def test_progress_hides_success_noise_and_keeps_failure_diagnostics(tmp_path):
    import sys

    env = {**os.environ, "TMPDIR": str(tmp_path)}
    runner = [sys.executable, "-m", "aacpatch.progress", "Preparing package"]
    good = subprocess.run([*runner, sys.executable, "-c", 'print("internal build output")'],
                          env=env, capture_output=True, text=True)
    assert good.returncode == 0
    assert "completed" in good.stderr
    assert "internal build output" not in good.stderr + good.stdout
    assert not list(tmp_path.iterdir())
    bad = subprocess.run([*runner, sys.executable, "-c",
                          'import sys; print("disk full"); sys.exit(1)'],
                         env=env, capture_output=True, text=True)
    assert bad.returncode == 1
    assert "disk full" in bad.stderr and "Full log:" in bad.stderr
    assert len(list(tmp_path.glob("*.log"))) == 1


def test_repair_path_prompt_waits_for_terminal_input(tmp_path):
    import sys

    master, slave = pty.openpty()
    command = "from aacpatch.repair import ask_path; print('SELECTED', ask_path(), flush=True)"
    process = subprocess.Popen([sys.executable, "-c", command],
                               stdin=slave, stdout=slave, stderr=slave)
    os.close(slave)
    output = b""
    try:
        deadline = time.monotonic() + 5
        while b"Installer path" not in output and time.monotonic() < deadline:
            if select.select([master], [], [], 0.1)[0]:
                output += os.read(master, 4096)
        assert b"Installer path" in output
        assert process.poll() is None
        assert b"SELECTED" not in output
        path = tmp_path / "Studio installer.run"
        os.write(master, (str(path) + "\n").encode())
        assert process.wait(timeout=5) == 0
        while select.select([master], [], [], 0.1)[0]:
            try:
                output += os.read(master, 4096)
            except OSError:
                break
        assert ("SELECTED " + str(path)).encode() in output
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        os.close(master)
