"""The other half of wsl.py, in Colleo's own Linux in WSL. It starts as root,
gives a room its limits, and goes on as a user without any rights, who runs
podman.py as on every Linux. Alone in there: only the standard library.

    wsl_inside.py room | install IMAGE | remove | forget ID
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import os
import pwd
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

USER = "colleo"
CGROUPS = Path("/sys/fs/cgroup")
DOORS = Path("/run/colleo-doors")
OLD = Path("/run/colleo-cgroups")
BLOCK = 48 << 10


def home() -> Path:
    return Path(pwd.getpwnam(USER).pw_dir)


def python(*args: str) -> list[str]:
    """A program of ours as that user, with nothing of root's around it."""
    env = {
        "HOME": str(home()), "USER": USER, "LOGNAME": USER, "LANG": "C.UTF-8", "PATH": "/usr/sbin:/usr/bin:/sbin:/bin",
        "PYTHONDONTWRITEBYTECODE": "1", "TMPDIR": "/tmp",
    }  # fmt: skip
    start = ["setpriv", "--reuid", USER, "--regid", USER, "--init-groups", "env", "-i"]
    return [*start, *(f"{k}={v}" for k, v in env.items()), *args]


PODMAN = """import sys
from pathlib import Path
from colleo.rooms import podman
what, root, *more = sys.argv[1:]
root = Path(root)
if why := podman.why_not():
    sys.exit(why)
try:
    if what == "install":
        podman.install(root, more[0], lambda _: None)
    elif what == "remove":
        podman.remove(root)
    else:
        podman.forget(root, more[0])
except OSError as exc:
    sys.exit(str(exc))
"""


def ready() -> None:
    """What a system with systemd has made before: here nobody else does it."""
    DOORS.mkdir(mode=0o755, exist_ok=True)
    me = pwd.getpwnam(USER)
    own = Path(f"/run/user/{me.pw_uid}")  # Podman keeps one place for good, so it is there from the start
    own.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chown(own, me.pw_uid, me.pw_gid)
    subprocess.run(["mount", "--make-rshared", "/"], capture_output=True)
    if not (CGROUPS / "cgroup.controllers").exists():
        subprocess.run(["mount", "-t", "cgroup2", "none", str(CGROUPS)], capture_output=True)


def limits(about: dict) -> None:
    """This process, and all it starts, within the memory and cores of the
    room. WSL's kernel counts them the new way or, in older ones, the old way."""
    name, memory = f"colleo-{about['id']}", about["memoryMB"] << 20
    wants = {
        "memory": {"memory.max": memory, "memory.swap.max": 0},
        "pids": {"pids.max": 8192},
        "cpu": {"cpu.max": f"{about['cpus'] * 100_000} 100000"},
    }
    old = {
        "memory": {"memory.limit_in_bytes": memory, "memory.memsw.limit_in_bytes": memory},
        "pids": {"pids.max": 8192},
        "cpu": {"cpu.cfs_period_us": 100_000, "cpu.cfs_quota_us": about["cpus"] * 100_000},
    }
    me = pwd.getpwnam(USER)
    for kind in wants:
        with contextlib.suppress(OSError):
            (CGROUPS / "cgroup.subtree_control").write_text(f"+{kind}")
    group = CGROUPS / name
    with contextlib.suppress(OSError):
        group.mkdir(exist_ok=True)
    for kind, values in wants.items():
        try:
            if not (group / next(iter(values))).exists():
                values = old[kind]
                top = OLD / kind
                if not top.is_dir():
                    top.mkdir(parents=True)
                    subprocess.run(["mount", "-t", "cgroup", "-o", kind, "none", str(top)], capture_output=True)
                place = top / name
                place.mkdir(exist_ok=True)
                if not (place / next(iter(values))).exists():
                    raise OSError("this Linux does not count it")
                _write(place, values)
                (place / "cgroup.procs").write_text(str(os.getpid()))
            else:
                _write(group, values)
        except OSError as exc:
            print(f"this room has no limit for its {kind}: {exc}", file=sys.stderr)
    with contextlib.suppress(OSError):
        for p in (group, *(group / f"cgroup.{x}" for x in ("procs", "subtree_control", "threads"))):
            os.chown(p, me.pw_uid, me.pw_gid)  # its containers get groups below this one; the limits stay root's
        (group / "cgroup.procs").write_text(str(os.getpid()))


def _write(place: Path, values: dict) -> None:
    for name, value in values.items():
        if (place / name).exists():  # not every kernel counts the swap
            (place / name).write_text(str(value))


class There:
    def __init__(self, about: dict):
        self.about, self.id = about, str(about["id"])
        self.work = home() / "files" / self.id
        self.proc: asyncio.subprocess.Process | None = None
        self.ways: dict[int, tuple[asyncio.StreamWriter, asyncio.Event]] = {}
        self.count = 0
        self.files: dict[int, object] = {}
        self.outs: set[int] = set()

    def say(self, value: dict) -> None:
        sys.stdout.write(json.dumps(value) + "\n")
        sys.stdout.flush()

    async def run(self, lines: asyncio.StreamReader) -> int:
        me, root = pwd.getpwnam(USER), home() / "rooms"
        shutil.rmtree(self.work, ignore_errors=True)
        for p in (root, home() / "files", self.work):
            p.mkdir(mode=0o700, exist_ok=True)
            os.chown(p, me.pw_uid, me.pw_gid)
        about = {k: self.about[k] for k in ("id", "image", "cpus", "memoryMB", "diskGB")}
        about |= {"dir": str(root / "all" / self.id), "store": str(root / "images")}
        server = None
        if self.about.get("door"):
            path = DOORS / self.id
            path.unlink(missing_ok=True)
            server = await asyncio.start_unix_server(self._way, str(path))
            os.chown(path, me.pw_uid, me.pw_gid)
            os.chmod(path, 0o600)
            about["door"] = str(path)
        self.proc = await asyncio.create_subprocess_exec(
            *python(f"COLLEO_ROOM_ABOUT={json.dumps(about)}", "/usr/bin/python3", "-m", "colleo.rooms.podman"),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, limit=8 << 20, cwd="/",
        )  # fmt: skip
        asks = asyncio.create_task(self._asks(lines))
        try:
            while line := await self.proc.stdout.readline():
                value = json.loads(line)
                if value.get("id") in self.outs:
                    self.outs.discard(value["id"])
                    value = await asyncio.to_thread(self._out, value)
                self.say(value)
        finally:
            asks.cancel()
            if server is not None:
                server.close()
            shutil.rmtree(self.work, ignore_errors=True)
        return await self.proc.wait()

    async def _asks(self, lines: asyncio.StreamReader) -> None:
        while line := await lines.readline():
            r = json.loads(line)
            if "way" in r:
                await self._heard(r)
            elif "file" in r:
                n = int(r["file"])
                if n not in self.files:
                    self.files[n] = open(self.work / f"in-{n}.tar", "wb")
                self.files[n].write(base64.b64decode(r["data"]))
            else:
                n = r.get("id")
                if r.get("do") == "in":
                    r["from"] = await asyncio.to_thread(self._in, int(n))
                elif r.get("do") == "out":
                    folder = self.work / f"out-{int(n)}"
                    folder.mkdir()
                    os.chown(folder, pwd.getpwnam(USER).pw_uid, pwd.getpwnam(USER).pw_gid)
                    self.outs.add(n)
                    r["to"] = str(folder / "x")
                self.proc.stdin.write(json.dumps(r).encode() + b"\n")
                await self.proc.stdin.drain()
        self.proc.stdin.close()  # the end of Colleo is the end of the room

    def _in(self, n: int) -> str:
        f, folder = self.files.pop(n), self.work / f"in-{n}"
        f.close()
        folder.mkdir()
        with tarfile.open(f.name) as t:
            t.extractall(folder, filter="data")
        os.unlink(f.name)
        subprocess.run(["chown", "-R", f"{USER}:{USER}", str(folder)], check=True)
        return str(folder / "x")

    def _out(self, value: dict) -> dict:
        n = value["id"]
        folder = self.work / f"out-{n}"
        if "error" not in value:
            # As that user, who owns it: a link in there leads to nothing root can read.
            tar = subprocess.Popen(python("tar", "-C", str(folder), "-cf", "-", "x"), stdout=subprocess.PIPE, cwd="/")
            while block := tar.stdout.read(BLOCK):
                self.say({"file": n, "data": base64.b64encode(block).decode()})
            if tar.wait():
                value = {"id": n, "error": "that could not be read"}
        shutil.rmtree(folder, ignore_errors=True)
        return value

    # ---- the way out of the room

    async def _way(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.count += 1
        n, gone = self.count, asyncio.Event()
        self.ways[n] = writer, gone
        self.say({"way": n, "open": True})

        async def up():
            with contextlib.suppress(OSError):
                while block := await reader.read(BLOCK):
                    self.say({"way": n, "data": base64.b64encode(block).decode()})
            self.say({"way": n, "end": True})

        going = asyncio.create_task(up())
        await gone.wait()  # the other side ends it, also while this one still talks
        going.cancel()
        self.ways.pop(n, None)
        with contextlib.suppress(OSError):
            await writer.drain()
        writer.close()
        self.say({"way": n, "gone": True})

    async def _heard(self, r: dict) -> None:
        writer, gone = self.ways.get(r["way"], (None, None))
        if writer is None:
            return
        if "data" in r:
            with contextlib.suppress(OSError):
                writer.write(base64.b64decode(r["data"]))
                await writer.drain()
        else:
            gone.set()


async def room() -> int:
    lines = asyncio.StreamReader(limit=8 << 20)
    await asyncio.get_running_loop().connect_read_pipe(lambda: asyncio.StreamReaderProtocol(lines), sys.stdin)
    about = json.loads(await lines.readline() or b"{}")
    if "id" not in about or not str(about["id"]).isalnum():
        return 2
    limits(about)
    return await There(about).run(lines)


def main() -> int:
    ready()
    if sys.argv[1:] == ["room"]:
        return asyncio.run(room())
    if sys.argv[1:2] and sys.argv[1] in ("install", "remove", "forget"):
        root = home() / "rooms"
        root.mkdir(mode=0o700, exist_ok=True)
        os.chown(root, pwd.getpwnam(USER).pw_uid, pwd.getpwnam(USER).pw_gid)
        return subprocess.run(
            python("/usr/bin/python3", "-c", PODMAN, sys.argv[1], str(root), *sys.argv[2:]), cwd="/"
        ).returncode
    return 2


if __name__ == "__main__":
    sys.exit(main())
