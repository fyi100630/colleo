"""Rooms on Windows: a small Linux of Colleo's own in WSL 2 holds them.

That Linux is Ubuntu's official base with Podman, imported under a name of its
own: other distributions of the user are not touched. It sees no drive of
Windows and can start none of its programs. In it the rooms are what they are
on Linux (podman.py); `python -m colleo.rooms.wsl` is the program of one room
here, and wsl_inside.py its other half. All they say to each other goes over
one pipe: the requests, the files, and the one way out of a room, which ends
at Colleo's door on this side.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import io
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
from collections.abc import Callable
from pathlib import Path

NAME = "colleo-rooms"
PACKAGES = ("podman", "crun", "uidmap", "util-linux", "catatonit", "python3", "ca-certificates")
APT_SIZE = 110_000_000  # bytes, about, that Ubuntu's own servers send
BLOCK = 48 << 10
OURS = "/opt/colleo"
PATHS = "/usr/lib/python3/dist-packages/colleo.pth"  # so that `python -I -m colleo...` finds it
CONF = """[automount]
enabled = false
mountFsTab = false
[interop]
enabled = false
appendWindowsPath = false
[user]
default = colleo
"""
GET_WSL = (
    "Sandboxes need WSL 2, a part of Windows. Open PowerShell as administrator, run "
    "wsl --install --no-distribution, and restart the computer."
)


_there = False


def program() -> str:
    return os.environ.get("COLLEO_WSL") or os.path.join(
        os.environ.get("SystemRoot") or r"C:\Windows", "System32", "wsl.exe"
    )


def _wsl(*args: str, limit: float = 60, given: bytes | None = None) -> subprocess.CompletedProcess:
    """OSError with Windows' own words when it did not work."""
    try:
        r = subprocess.run(
            [program(), *args], input=given, stdin=subprocess.DEVNULL if given is None else None, capture_output=True,
            timeout=limit, env=os.environ | {"WSL_UTF8": "1"}, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )  # fmt: skip
    except subprocess.TimeoutExpired:
        raise OSError(f"WSL did not answer within {limit:.0f} seconds") from None
    if r.returncode:
        lines = (r.stderr or r.stdout).decode("utf-8", "replace").replace("\0", "").strip().splitlines()
        raise OSError((lines[-1] if lines else "WSL gave no reason")[:400])
    return r


def inside(*command: str, limit: float = 60, given: bytes | None = None) -> bytes:
    """As root of that Linux."""
    return _wsl("-d", NAME, "-u", "root", "--exec", *command, limit=limit, given=given).stdout


def why_not() -> str:
    """Why this computer cannot run rooms, or ""."""
    global _there
    if not _there and os.path.isfile(program()):
        with contextlib.suppress(OSError):
            _wsl("--status")
            _there = True  # it stays; when it is missing, it is asked again the next time
    return "" if _there else GET_WSL


# ---------------------------------------------------------------- installing it


def _files() -> bytes:
    """What of Colleo runs in there, as a tar."""
    here, out = Path(__file__).resolve().parent, io.BytesIO()
    with tarfile.open(fileobj=out, mode="w") as t:
        for name, text in {
            "colleo/__init__.py": b'__version__ = "0"\n',
            "colleo/rooms/__init__.py": (here / "__init__.py").read_bytes(),
            "colleo/rooms/podman.py": (here / "podman.py").read_bytes(),
            "wsl_inside.py": (here / "wsl_inside.py").read_bytes(),
        }.items():
            m = tarfile.TarInfo(name)
            m.size, m.mode = len(text), 0o644
            t.addfile(m, io.BytesIO(text))
    return out.getvalue()


def _mark(root: Path) -> Path:
    return root / "wsl" / "ready"


def _put_files(root: Path) -> None:
    """Also after an update of Colleo."""
    files = _files()
    now = hashlib.sha256(files).hexdigest()
    with contextlib.suppress(OSError):
        if _mark(root).read_text(encoding="utf-8").strip() == now:
            return
    inside(
        "/bin/sh",
        "-c",
        f"rm -rf {OURS} && mkdir -p {OURS} && tar -xf - -C {OURS} --no-same-owner && echo {OURS} > {PATHS}",
        given=files,
    )
    _mark(root).write_text(now + "\n", encoding="utf-8")


def files(root: Path) -> dict | None:
    if not _mark(root).is_file() or why_not():
        return None
    args = ["-I", "-m", "colleo.rooms.wsl"]
    return {"program": sys.executable, "args": args, "door": "", "kernel": "", "vminit": "", "vms": False}


def pin(pins: dict) -> dict:
    return pins["wsl"]["arm64" if platform.machine().lower() in ("arm64", "aarch64") else "amd64"]


SETUP = f"""set -e
export DEBIAN_FRONTEND=noninteractive
cat > /etc/wsl.conf
printf '#!/bin/sh\\nexit 101\\n' > /usr/sbin/policy-rc.d
chmod 755 /usr/sbin/policy-rc.d
apt-get -q update
apt-get -q install -y --no-install-recommends {" ".join(PACKAGES)}
apt-get clean
id colleo >/dev/null 2>&1 || useradd --create-home --shell /usr/sbin/nologin colleo
grep -q '^colleo:' /etc/subuid || usermod --add-subuids 100000-165535 --add-subgids 100000-165535 colleo
"""


def install(root: Path, image: str, pins: dict, fetch, progress: Callable[[float], None]) -> None:
    """`fetch(url, sha256, to, step)`: a checked download."""
    if why := why_not():
        raise OSError(why)
    p, place = pin(pins), root / "wsl"
    _mark(root).unlink(missing_ok=True)
    place.mkdir(mode=0o700, parents=True, exist_ok=True)
    got = 0

    def step(n: int) -> None:
        nonlocal got
        got += n
        progress(min(0.2, 0.2 * got / p["size"]))

    if not _imported():
        with tempfile.TemporaryDirectory(prefix=".part-", dir=root) as tmp:
            file = Path(tmp) / "linux.tar.gz"
            fetch(p["url"], p["sha256"], file, step)
            _wsl("--import", NAME, str(place / "disk"), str(file), "--version", "2", limit=300)
    try:
        progress(0.25)
        inside("/bin/sh", "-c", SETUP, limit=1200, given=CONF.encode())
        progress(0.75)
        _wsl("--terminate", NAME)  # it starts again without Windows' drives and programs
        seen = inside(
            "/bin/sh", "-c", "ls /mnt/c 2>/dev/null; test -e /proc/sys/fs/binfmt_misc/WSLInterop && echo open || true"
        )
        if seen.strip():
            raise OSError("this Linux still sees Windows, so nothing was installed")
        _put_files(root)
        inside("/usr/bin/python3", "-I", f"{OURS}/wsl_inside.py", "install", image, limit=1200)
    except OSError:
        _mark(root).unlink(missing_ok=True)
        raise
    progress(1.0)


def _imported() -> bool:
    try:
        names = _wsl("--list", "--quiet").stdout.decode("utf-8", "replace").replace("\0", "").split()
    except OSError:  # none at all is an error to Windows
        return False
    return NAME in names


def remove(root: Path) -> None:
    """Images no room uses. The rooms stay until the user deletes them; with
    the last one that Linux goes too."""
    _mark(root).unlink(missing_ok=True)
    if not _imported():
        return
    if any((root / "all").glob("*/room.json")):
        inside("/usr/bin/python3", "-I", f"{OURS}/wsl_inside.py", "remove", limit=120)
    else:
        _wsl("--unregister", NAME, limit=120)


def forget(root: Path, id: str) -> None:
    """The disk of a room that is deleted."""
    if _imported():
        inside("/usr/bin/python3", "-I", f"{OURS}/wsl_inside.py", "forget", id)


# ---------------------------------------------------------------- the program of one room


def say(value: dict) -> None:
    sys.stdout.write(json.dumps(value) + "\n")
    sys.stdout.flush()


def _only_files(m: tarfile.TarInfo, to: str) -> tarfile.TarInfo | None:
    """Links, devices and the like stay behind; a path that leads out ends it."""
    return tarfile.data_filter(m, to) if m.isreg() or m.isdir() else None


class Here:
    """This side of the pipe."""

    def __init__(self, about: dict):
        self.about, self.door = about, about.get("door")
        self.proc: asyncio.subprocess.Process | None = None
        self.sending = asyncio.Lock()
        self.ways: dict[int, asyncio.StreamWriter | None] = {}
        self.wanted: dict[int, str] = {}  # a file on its way out -> where it goes
        self.coming: dict[int, io.BufferedRandom] = {}
        self.tasks: set[asyncio.Task] = set()

    async def tell(self, value: dict) -> None:
        async with self.sending:
            self.proc.stdin.write(json.dumps(value).encode() + b"\n")
            await self.proc.stdin.drain()

    def do(self, work) -> None:
        t = asyncio.create_task(work)
        self.tasks.add(t)
        t.add_done_callback(self.tasks.discard)

    async def run(self, lines: asyncio.StreamReader) -> int:
        self.proc = await asyncio.create_subprocess_exec(
            program(), "-d", NAME, "-u", "root", "--exec", "/usr/bin/python3", "-I", f"{OURS}/wsl_inside.py", "room",
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, limit=8 << 20, env=os.environ | {"WSL_UTF8": "1"},
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )  # fmt: skip
        gives = ("id", "image", "cpus", "memoryMB", "diskGB")
        await self.tell({k: self.about[k] for k in gives} | {"door": bool(self.door)})
        asks = asyncio.create_task(self._asks(lines))
        try:
            while line := await self.proc.stdout.readline():
                with contextlib.suppress(ValueError):
                    if isinstance(value := json.loads(line), dict):
                        await self._heard(value)
        finally:
            asks.cancel()
            for t in list(self.tasks):
                t.cancel()
            self.proc.stdin.close()
        return await self.proc.wait()

    async def _asks(self, lines: asyncio.StreamReader) -> None:
        """What Colleo wants of the room; its end is the room's end."""
        with contextlib.suppress(ConnectionError, OSError):
            while line := await lines.readline():
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if r.get("do") == "in":
                    self.do(self._in(r))
                    continue
                if r.get("do") == "out":
                    self.wanted[r["id"]] = r["to"]
                    r = r | {"to": ""}
                await self.tell(r)
        self.proc.stdin.close()

    async def _in(self, r: dict) -> None:
        n, src = r["id"], Path(r["from"])
        with tempfile.TemporaryFile() as f:
            try:
                await asyncio.to_thread(_pack, src, f)
            except OSError as exc:
                return say({"id": n, "error": str(exc.strerror or exc)})
            f.seek(0)
            while block := f.read(BLOCK):
                await self.tell({"file": n, "data": base64.b64encode(block).decode()})
        await self.tell({"id": n, "do": "in", "to": r["to"], "folder": src.is_dir()})

    async def _heard(self, value: dict) -> None:
        if "way" in value:
            return await self._way(value)
        n = value.get("file")
        if n is not None:
            if n in self.wanted:
                self.coming.setdefault(n, tempfile.TemporaryFile()).write(base64.b64decode(value["data"]))
            return
        if "size" in value:
            with contextlib.suppress(OSError, ValueError):
                (Path(self.about["dir"]) / "size").write_text(f"{int(value['size'])}\n", encoding="utf-8")
            return
        if (to := self.wanted.pop(value.get("id"), None)) is not None and "ok" in value:
            f = self.coming.pop(value["id"], None)
            try:
                await asyncio.to_thread(_unpack, f, Path(to))
            except (OSError, tarfile.TarError, ValueError) as exc:
                value = {"id": value["id"], "error": f"that could not be saved on Windows: {exc}"[:300]}
            finally:
                if f is not None:
                    f.close()
        say(value)

    # ---- the way out: each connection in the room is one to Colleo's door

    async def _way(self, v: dict) -> None:
        n = v["way"]
        if v.get("open"):
            self.ways[n] = None
            from .. import channel

            try:
                reader, writer = await channel.connect(self.door)
            except OSError:
                self.ways.pop(n, None)
                return await self.tell({"way": n, "gone": True})
            self.ways[n] = writer
            self.do(self._back(n, reader))
        elif (writer := self.ways.get(n)) is None:
            return
        elif "data" in v:
            with contextlib.suppress(ConnectionError, OSError):
                writer.write(base64.b64decode(v["data"]))
                await writer.drain()
        elif v.get("end"):
            with contextlib.suppress(OSError):
                writer.write_eof()
        elif v.get("gone"):
            self.ways.pop(n).close()

    async def _back(self, n: int, reader: asyncio.StreamReader) -> None:
        with contextlib.suppress(ConnectionError, OSError):
            while block := await reader.read(BLOCK):
                await self.tell({"way": n, "data": base64.b64encode(block).decode()})
        with contextlib.suppress(ConnectionError, OSError):
            await self.tell({"way": n, "gone": True})
        if (writer := self.ways.pop(n, None)) is not None:
            writer.close()


def _pack(src: Path, f) -> None:
    def clean(m: tarfile.TarInfo) -> tarfile.TarInfo | None:
        m.uid = m.gid = 0
        m.uname = m.gname = ""
        if sys.platform == "win32":  # there no file says whether it can be run
            m.mode = 0o755
        return m if m.isreg() or m.isdir() else None

    with tarfile.open(fileobj=f, mode="w|") as t:
        t.add(src, "x", filter=clean)


def _unpack(f, to: Path) -> None:
    """One thing named x, which gets the name of `to`."""
    if f is None:
        raise ValueError("nothing came")
    f.seek(0)
    with tempfile.TemporaryDirectory(prefix=".part-", dir=to.parent) as tmp:
        with tarfile.open(fileobj=f, mode="r|") as t:
            t.extractall(tmp, filter=_only_files)
        if not (Path(tmp) / "x").exists():
            raise ValueError("it is no file and no folder")
        shutil.move(Path(tmp) / "x", to)


async def _serve(about: dict) -> int:
    """Windows cannot wait for this program's own input in asyncio: a thread reads it."""
    import threading

    loop, lines = asyncio.get_running_loop(), asyncio.StreamReader(limit=8 << 20)

    def read():
        with contextlib.suppress(RuntimeError):  # the loop is over
            while line := sys.stdin.buffer.readline():
                loop.call_soon_threadsafe(lines.feed_data, line)
            loop.call_soon_threadsafe(lines.feed_eof)

    threading.Thread(target=read, daemon=True).start()
    return await Here(about).run(lines)


def main() -> int:
    from . import home

    about = json.loads(sys.stdin.buffer.readline() or b"{}")
    if "id" not in about:
        return 2
    try:
        _put_files(home())
        code = asyncio.run(_serve(about))
    except OSError as exc:
        say({"state": "failed", "error": str(exc)})
        code = 1
    sys.stdout.flush()
    os._exit(code)  # the thread that reads would hold it open


if __name__ == "__main__":
    main()
