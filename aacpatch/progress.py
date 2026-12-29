"""Run long package-building commands with a retained error log and heartbeat."""
from __future__ import annotations

from collections import deque
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time


def run(label: str, command: list[str]) -> int:
    started = time.monotonic()
    log_path = None
    process = None

    def interrupted(signum: int, _frame: object) -> None:
        raise KeyboardInterrupt(f"signal {signum}")

    signal.signal(signal.SIGTERM, interrupted)
    try:
        with tempfile.NamedTemporaryFile(prefix="aac-fix-", suffix=".log", delete=False) as log:
            log_path = Path(log.name)
            print(f"    {label}...", file=sys.stderr, flush=True)
            process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT,
                                       start_new_session=True)
            while True:
                try:
                    result = process.wait(timeout=20)
                    break
                except subprocess.TimeoutExpired:
                    elapsed = int(time.monotonic() - started)
                    print(f"    {label}: still working ({elapsed // 60}m {elapsed % 60:02}s).",
                          file=sys.stderr, flush=True)
        if result:
            print(f"[Stopped] {label} failed. Full log: {log_path}", file=sys.stderr)
            with log_path.open(errors="replace") as stream:
                print("".join(deque(stream, maxlen=15)), file=sys.stderr)
            return 1
        log_path.unlink()
        print(f"    {label}: completed.", file=sys.stderr, flush=True)
        return 0
    except (OSError, KeyboardInterrupt) as exc:
        print(f"[Stopped] {label}: {exc}. Log: {log_path}", file=sys.stderr)
        return 1
    finally:
        if process is not None and process.poll() is None:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit("usage: python -m aacpatch.progress LABEL COMMAND [ARG...]")
    sys.exit(run(sys.argv[1], sys.argv[2:]))
