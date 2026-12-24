"""Ending a program with all it started."""

from __future__ import annotations

import os
import signal
import subprocess
from contextlib import suppress

HARD = getattr(signal, "SIGKILL", signal.SIGTERM)


def end(p, sig: int = HARD) -> None:
    """`p` was started with start_new_session=True. ProcessLookupError when it
    is gone. Windows knows no such group. There a locked program ends with the
    job it is in (clients/windows/src/win/lock.rs); for any other, Windows' own
    program goes through what it started."""
    if hasattr(os, "killpg"):
        os.killpg(p.pid, sig)
    elif p.returncode is None:
        tool = os.path.join(os.environ.get("SystemRoot") or r"C:\Windows", "System32", "taskkill.exe")
        with suppress(OSError, subprocess.SubprocessError):
            subprocess.run(
                [tool, "/F", "/T", "/PID", str(p.pid)], stdin=subprocess.DEVNULL, capture_output=True, timeout=5
            )
        with suppress(OSError):  # ended just now
            p.kill()
