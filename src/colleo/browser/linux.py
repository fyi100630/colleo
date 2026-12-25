"""What Colleo's browser needs on Linux: a screen nobody sees, and a few
questions macOS answers with programs of its own."""

from __future__ import annotations

import os
import re
import secrets
import shutil
import signal
import socket
import struct
import subprocess
import time
from contextlib import suppress
from pathlib import Path

# How a window reaches the user's own desktop.
SESSION = (
    "DISPLAY", "XAUTHORITY", "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR", "XDG_SESSION_TYPE", "XDG_CURRENT_DESKTOP",
    "DBUS_SESSION_BUS_ADDRESS",
)  # fmt: skip


# The package's leave for the browser's own sandbox (clients/linux/packaging/deb).
PROFILE = Path("/etc/apparmor.d/colleo-browser")


def launch(exe: Path, hidden: bool) -> list[str]:
    """How the browser is started. Its own script looks in /etc/apparmor.d for
    a profile with its name and its exact path, does not know Colleo's, and
    then starts nothing. With Colleo's there, the browser itself is started, as
    the script would. Its sandbox stays on: without leave from the kernel it
    ends by itself."""
    itself = exe.parent.parent / "lib/ardia/ardia"
    if not (PROFILE.is_file() and itself.is_file()):
        return [str(exe)]
    if hidden or not os.environ.get("WAYLAND_DISPLAY") or os.environ.get("XDG_SESSION_TYPE") == "x11":
        return [str(itself), "--ozone-platform=x11"]
    return [str(itself), "--ardia-shared-wayland-display", "--ozone-platform=wayland"]


def session() -> dict[str, str]:
    return {k: os.environ[k] for k in SESSION if k in os.environ}


class Screen:
    """An X server without a monitor, for the browser alone. Ardia has no
    windowless way on Linux, and GNOME would show its window. It ends by
    itself when the browser does (`-terminate`)."""

    def __init__(self, root: Path):
        exe = shutil.which("Xvfb")
        if exe is None:
            from .engine import EngineBusy

            raise EngineBusy("Colleo's browser needs the package xvfb.")
        auth = root / "screen.auth"
        auth.unlink(missing_ok=True)
        cookie = secrets.token_bytes(16)
        read, write = os.pipe()
        auth.touch(mode=0o600)
        auth.write_bytes(_entry(0, cookie))
        self.proc = subprocess.Popen(
            [exe, "-displayfd", str(write), "-auth", str(auth), "-nolisten", "tcp", "-screen", "0", "1440x960x24",
             "-terminate", "10"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            pass_fds=(write,), start_new_session=True,
        )  # fmt: skip
        os.close(write)
        with os.fdopen(read) as f:
            number = f.readline().strip()  # empty when the server ended
        if not number.isdigit():
            from .engine import EngineBusy

            raise EngineBusy("Colleo's browser found no screen to run on.")
        # The server knows the key; the browser finds it under the number it got.
        auth.write_bytes(_entry(int(number), cookie))
        self.env = {"DISPLAY": f":{number}", "XAUTHORITY": str(auth), "XDG_SESSION_TYPE": "x11"}

    def end(self) -> None:
        self.proc.terminate()
        with suppress(subprocess.TimeoutExpired):
            self.proc.wait(3)


def end_screen(pid: int, root: Path) -> None:
    """The screen of a browser that is closed, also one an earlier Colleo started."""
    with suppress(OSError):
        if os.fsencode(root / "screen.auth") in Path(f"/proc/{int(pid)}/cmdline").read_bytes().split(b"\0"):
            os.kill(int(pid), signal.SIGTERM)
    with suppress(ChildProcessError):
        for _ in range(20):
            if os.waitpid(int(pid), os.WNOHANG)[0]:
                break
            time.sleep(0.05)


def _entry(display: int, cookie: bytes) -> bytes:
    """One line of an Xauthority file, for this computer's own sockets."""
    parts = (socket.gethostname().encode(), str(display).encode(), b"MIT-MAGIC-COOKIE-1", cookie)
    return struct.pack(">H", 256) + b"".join(struct.pack(">H", len(p)) + p for p in parts)


def listens(pid: int, port: int | None) -> bool:
    """Whether this very process holds the port on this computer."""
    if port is None:
        return False
    found = set()
    for name in ("tcp", "tcp6"):
        with suppress(OSError):
            for line in Path(f"/proc/net/{name}").read_text().splitlines()[1:]:
                f = line.split()
                if f[3] == "0A" and int(f[1].rsplit(":", 1)[1], 16) == port:
                    found.add(f[9])
    held = set()
    with suppress(OSError):
        for fd in os.scandir(f"/proc/{pid}/fd"):
            with suppress(OSError):
                if m := re.fullmatch(r"socket:\[(\d+)\]", os.readlink(fd.path)):
                    held.add(m[1])
    return bool(found) and found <= held


def ardia() -> str | None:
    """The Ardia the user installed: the package, Arch's, or one they put on their path."""
    return next(
        (p for p in ("/usr/bin/ardia", "/usr/lib/ardia/bin/ardia") if os.access(p, os.X_OK)), None
    ) or shutil.which("ardia")


def start(exe: str) -> None:
    subprocess.Popen(
        [exe], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True
    )


def memory() -> tuple[int, str]:
    """Bytes of memory, and how short of it the computer is: "", "warning" or "critical"."""
    try:
        m = dict(re.findall(r"^(\w+):\s+(\d+)", Path("/proc/meminfo").read_text(), re.M))
        size = int(m["MemTotal"]) * 1024
        free = int(m["MemAvailable"]) / int(m["MemTotal"])
    except (OSError, ValueError, KeyError):
        return 8 << 30, ""
    return size, "critical" if free < 0.05 else "warning" if free < 0.12 else ""


def power(base: Path = Path("/sys/class/power_supply"), profile: Path = Path("/sys/firmware/acpi/platform_profile")):
    """(on battery, percent, saving): what the kernel says, without a question to a service."""
    on, percent = False, 100
    with suppress(OSError):
        for d in sorted(base.iterdir()):
            with suppress(OSError, ValueError):
                if (d / "type").read_text().strip() != "Battery":
                    continue
                if (d / "scope").is_file() and (d / "scope").read_text().strip() == "Device":
                    continue  # the battery of a mouse
                percent = int((d / "capacity").read_text())
                on = (d / "status").read_text().strip() == "Discharging"
                break
    low = False
    with suppress(OSError):
        low = profile.read_text().strip() in ("low-power", "quiet")
    return on, percent, low
