"""Rooms on Linux: Podman holds them, without root.

`python -m colleo.rooms.podman` is what rooms/Sources/colleo-room/main.swift is
on the Mac: one room for as long as its input stays open, one JSON object per
line. Podman comes with the system.

A room has no network card. Its only way out is a listener in the room's own
network, put there from outside, that leads to Colleo's door. Root in a room is
nobody on this computer: not even the user who runs Colleo. Unlike on the Mac a
room shares the kernel of this computer, so whole virtual machines are not
offered here.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import os
import random
import shutil
import signal
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

NEEDS = {"podman": "podman", "crun": "crun", "newuidmap": "uidmap", "nsenter": "util-linux"}  # program -> package
PORT = 3128
SIZE_S = 60  # how often the disk of a room is measured
IDS = 65535
ROOM = (
    "--network", "none", "--uidmap", f"0:1:{IDS}", "--gidmap", f"0:1:{IDS}",
    "--security-opt", "no-new-privileges", "--http-proxy=false", "--hostname", "room", "--tmpfs", "/run",
)  # fmt: skip


def why_not() -> str:
    """Why this computer cannot run rooms, or ""."""
    missing = sorted({package for program, package in NEEDS.items() if not shutil.which(program)})
    if missing:
        return f"Sandboxes need a few programs of Ubuntu. Install them with: sudo apt install {' '.join(missing)}"
    if not all(_has_ids(Path(f)) for f in ("/etc/subuid", "/etc/subgid")):
        import pwd

        name = pwd.getpwuid(os.getuid()).pw_name
        return (
            "Your account has no numbers for sandboxes yet. Add them with: "
            f"sudo usermod --add-subuids 100000-165535 --add-subgids 100000-165535 {name}"
        )
    return ""


def _has_ids(file: Path) -> bool:
    import pwd

    who = {str(os.getuid())}
    with contextlib.suppress(KeyError):
        import pwd  # not on Windows, where this file is read too

        who.add(pwd.getpwuid(os.getuid()).pw_name)
    try:
        lines = [line.split(":") for line in file.read_text(encoding="utf-8").splitlines()]
    except OSError:
        return False
    return any(len(x) == 3 and x[0] in who and x[2].isdigit() and int(x[2]) >= IDS for x in lines)


def _mark(root: Path) -> Path:
    return root / "podman" / "ready"


def files(root: Path) -> dict | None:
    if not _mark(root).is_file() or why_not():
        return None
    args = ["-I", "-m", "colleo.rooms.podman"]
    return {"program": sys.executable, "args": args, "door": "", "kernel": "", "vminit": "", "vms": False}


def command(root: Path) -> list[str]:
    """Podman with a store of Colleo's own: the user's containers are not touched."""
    # Not from the environment: Podman refuses a store it knows with another one.
    run = f"/run/user/{os.getuid()}"
    run = run if os.path.isdir(run) else str(root / "podman" / "run")
    return [
        "podman", "--root", str(root / "podman" / "store"), "--runroot", f"{run}/colleo-rooms",
        "--runtime", "crun", "--cgroup-manager", "cgroupfs", "--events-backend", "none", "--log-level", "error",
    ]  # fmt: skip


def _said(text: str) -> str:
    lines = [line for line in text.strip().splitlines() if line.strip()]
    return (lines[-1] if lines else "Podman gave no reason").removeprefix("Error: ")[:400]


def _do(root: Path, *args: str, limit: float = 60) -> str:
    try:
        r = subprocess.run([*command(root), *args], capture_output=True, text=True, timeout=limit, cwd="/")
    except subprocess.TimeoutExpired:
        raise OSError(f"Podman did not answer within {limit:.0f} seconds") from None
    if r.returncode:
        raise OSError(_said(r.stderr))
    return r.stdout


def install(root: Path, image: str, progress: Callable[[float], None]) -> None:
    """Gets the usual image and lets a room run once: what does not work here is told now."""
    store = root / "podman"
    store.mkdir(mode=0o700, parents=True, exist_ok=True)
    progress(0.05)
    _do(root, "pull", "-q", image, limit=900)
    progress(0.9)
    _do(root, "run", "--rm", *ROOM, image, "/bin/true")
    _mark(root).write_text("1\n", encoding="utf-8")
    progress(1.0)


def remove(root: Path) -> None:
    """Images no room uses. The rooms stay until the user deletes them."""
    _mark(root).unlink(missing_ok=True)
    if (root / "podman" / "store").is_dir() and shutil.which("podman"):
        with contextlib.suppress(OSError):
            _do(root, "image", "prune", "-af")


def forget(root: Path, id: str) -> None:
    """The disk of a room that is deleted."""
    if (root / "podman" / "store").is_dir() and shutil.which("podman"):
        _do(root, "rm", "-f", "--ignore", name_of(id))


def name_of(id: str) -> str:
    return f"colleo-{id}"


def used(folder: Path) -> int:
    """Bytes a room takes, as last measured."""
    try:
        return int((folder / "size").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0


# ---------------------------------------------------------------- the program of one room


def say(value: dict) -> None:
    sys.stdout.write(json.dumps(value) + "\n")
    sys.stdout.flush()


class Problem(Exception):
    pass


# All that a command starts carries its number, so that all of it can be ended.
MARK = "COLLEO_RUN"
END = (
    'for _ in 1 2 3 4 5; do found=; for f in $(grep -ls "$0" /proc/[0-9]*/environ); do '
    'p=${f#/proc/}; kill -9 "${p%/environ}" 2>/dev/null && found=1; done; [ "$found" ] || exit 0; done'
)


class Room:
    def __init__(self, about: dict):
        self.about, self.name = about, name_of(about["id"])
        self.podman = command(Path(about["store"]).parent)
        self.main: asyncio.subprocess.Process | None = None
        self.way: asyncio.subprocess.Process | None = None
        self.env: list[str] = []
        self.running: dict[int, str] = {}  # request -> why it was ended, or ""

    async def ask(self, *args: str, limit: float = 60) -> str:
        p = await asyncio.create_subprocess_exec(
            *self.podman, *args, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE, cwd="/",
        )  # fmt: skip
        try:
            async with asyncio.timeout(limit):
                out, err = await p.communicate()
        except TimeoutError:
            p.kill()
            await p.wait()
            raise Problem(f"Podman did not answer within {limit:.0f} seconds") from None
        if p.returncode:
            raise Problem(_said(err.decode("utf-8", "replace")))
        return out.decode("utf-8", "replace")

    async def there(self, *args: str) -> bool:
        try:
            await self.ask(*args)
        except Problem:
            return False
        return True

    async def start(self) -> None:
        Path(self.about["dir"]).mkdir(mode=0o700, parents=True, exist_ok=True)
        if await self.there("container", "exists", self.name):
            await self.there("stop", "-t", "1", self.name)  # one that a crash left behind
        else:
            image = self.about["image"]
            if not await self.there("image", "exists", image):
                say({"state": "fetching"})
                await self.ask("pull", "-q", image, limit=900)
            say({"state": "unpacking"})
            # It lives as long as somebody holds its input: without this program it ends.
            stay = "mkdir -p /work; while read -r _; do :; done"
            init = ["--init"] if Path("/usr/libexec/podman/catatonit").exists() or shutil.which("catatonit") else []
            await self.ask("create", "--name", self.name, "-i", *init, *ROOM, "--entrypoint", '["/bin/sh","-c"]', "--user", "0:0",
                           "--workdir", "/", image, stay)  # fmt: skip
        say({"state": "starting"})
        self.main = await asyncio.create_subprocess_exec(
            *self.podman, "start", "-ai", self.name, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE, cwd="/",
        )  # fmt: skip
        for _ in range(300):
            if self.main.returncode is not None:
                raise Problem(_said((await self.main.stderr.read()).decode("utf-8", "replace")))
            if await self.there("exec", self.name, "/bin/sh", "-c", "test -d /work"):
                break
            await asyncio.sleep(0.1)
        else:
            raise Problem("the room did not start")
        if door := self.about.get("door"):
            await self._open(door)

    async def _open(self, door: str) -> None:
        pid = (await self.ask("inspect", "-f", "{{.State.Pid}}", self.name)).strip()
        self.way = await asyncio.create_subprocess_exec(
            *self.podman, "unshare", "nsenter", f"--net=/proc/{pid}/ns/net", "--",
            sys.executable, "-I", "-m", "colleo.rooms.podman", "door", door,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, cwd="/",
        )  # fmt: skip
        try:
            async with asyncio.timeout(20):
                line = await self.way.stdout.readline()
        except TimeoutError:
            line = b""
        if line != b"open\n":
            raise Problem("the way out of the room could not be made")
        for name in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY", "all_proxy", "ALL_PROXY"):
            self.env.append(f"{name}=http://127.0.0.1:{PORT}")
        self.env += ["no_proxy=localhost,127.0.0.1", "NO_PROXY=localhost,127.0.0.1"]

    async def off(self) -> None:
        for p in (self.way, self.main):
            if p is not None and p.stdin is not None:
                p.stdin.close()
        await self.measure()
        await self.there("stop", "-t", "3", self.name)
        for p in (self.way, self.main):
            if p is not None and p.returncode is None:
                try:
                    async with asyncio.timeout(5):
                        await p.wait()
                except TimeoutError:
                    p.kill()

    # ------------------------------------------------------------ the disk
    async def measure(self) -> int:
        try:
            size = int(await self.ask("container", "inspect", "--size", "-f", "{{.SizeRw}}", self.name))
        except (Problem, ValueError):
            return 0
        with contextlib.suppress(OSError):
            (Path(self.about["dir"]) / "size").write_text(f"{size}\n", encoding="utf-8")
        say({"size": size})  # on Windows that folder is another one
        return size

    async def watch(self) -> None:
        """No file system here counts for a room, so this does, and ends what writes too much."""
        most = self.about["diskGB"]
        while True:
            await asyncio.sleep(SIZE_S)
            if await self.measure() > most << 30:
                for n in list(self.running):
                    await self.end(n, f"the room's {most} GB of disk are full: delete something there first")

    # ------------------------------------------------------------ requests
    async def end(self, n: int, why: str) -> None:
        if n in self.running:
            self.running[n] = self.running[n] or why
            await self.there("exec", self.name, "/bin/sh", "-c", END, f"{MARK}={n};")

    async def run(self, n: int, argv: list[str], cwd: str, env: dict, limit: int) -> None:
        sets = [x for e in [*self.env, *(f"{k}={v}" for k, v in env.items()), f"{MARK}={n};"] for x in ("-e", e)]
        self.running[n] = ""
        p = await asyncio.create_subprocess_exec(
            *self.podman, "exec", "-w", cwd, *sets, self.name, *argv,
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, cwd="/",
        )  # fmt: skip
        late = False

        async def follow():
            while data := await p.stdout.read(64 << 10):
                say({"id": n, "out": base64.b64encode(data).decode()})
            await p.wait()

        try:
            try:
                async with asyncio.timeout(limit):
                    await follow()
            except TimeoutError:
                late = True
                await self.end(n, f"it was still running after {limit} seconds and was stopped")
        finally:
            why = self.running.pop(n, "")
            if p.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    p.kill()
                await p.wait()
        if why:
            say({"id": n, "error": why} | ({"late": True} if late else {}))
        else:
            say({"id": n, "exit": p.returncode})

    async def put(self, src: str, to: str) -> None:
        folder = Path(src).is_dir()
        make = to if folder else to.rpartition("/")[0] or "/"
        await self.ask("exec", self.name, "/bin/sh", "-c", 'mkdir -p -- "$0"', make)
        await self.ask("cp", f"{src}/." if folder else src, f"{self.name}:{to}", limit=300)

    async def get(self, src: str, to: str) -> None:
        await self.ask("cp", f"{self.name}:{src}", to, limit=300)

    async def answer(self, r: dict) -> None:
        n = r.get("id")
        try:
            match r.get("do"):
                case "exec":
                    if not r.get("argv"):
                        raise Problem("nothing to run")
                    await self.run(n, r["argv"], r.get("cwd") or "/work", r.get("env") or {}, r.get("limit") or 600)
                    return
                case "kill":
                    await self.end(int(r.get("from") or -1), "it was stopped")
                case "in":
                    await self.put(r["from"], r["to"])
                case "out":
                    await self.get(r["from"], r["to"])
                case what:
                    raise Problem(f"unknown request {what}")
            say({"id": n, "ok": True})
        except (Problem, OSError, KeyError, ValueError) as exc:
            say({"id": n, "error": str(exc)})


def _within(about: dict) -> None:
    """Goes on within limits for memory, cores and programs, which hold for all that is started from here."""
    cpus = sorted(os.sched_getaffinity(0))
    os.sched_setaffinity(0, random.sample(cpus, min(len(cpus), max(1, about["cpus"]))))
    limits = ("MemorySwapMax=0", f"MemoryMax={about['memoryMB']}M", "TasksMax=8192")
    scope = ["systemd-run", "--user", "--scope", "--quiet", "--collect", *(x for p in limits for x in ("-p", p))]
    if not shutil.which(scope[0]) or subprocess.run([*scope, "true"], capture_output=True, cwd="/").returncode:
        print("no systemd for this user: this room has no limit for its memory", file=sys.stderr)
        return
    env = os.environ | {"COLLEO_ROOM_ABOUT": json.dumps(about)}
    os.execvpe(scope[0], [*scope, sys.executable, "-I", "-m", "colleo.rooms.podman"], env)


def _first_line() -> bytes:
    line = b""
    while not line.endswith(b"\n") and (c := os.read(0, 1)):  # no more than that: the rest is read later
        line += c
    return line


async def _lines() -> asyncio.StreamReader:
    reader = asyncio.StreamReader(limit=8 << 20)
    await asyncio.get_running_loop().connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), sys.stdin)
    return reader


async def serve(about: dict) -> int:
    room, lines = Room(about), await _lines()
    work: set[asyncio.Task] = set()
    ends = asyncio.get_running_loop().create_task(_until_end(room, lines, work))
    asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, ends.cancel)
    try:
        await ends
    except asyncio.CancelledError:
        pass
    except (Problem, OSError) as exc:
        await room.off()
        say({"state": "failed", "error": str(exc)})
        return 1
    for t in work:
        t.cancel()
    await room.off()
    say({"state": "off"})
    return 0


async def _until_end(room: Room, lines: asyncio.StreamReader, work: set) -> None:
    await room.start()
    say({"state": "ready"})

    def do(task: asyncio.Task) -> None:
        work.add(task)
        task.add_done_callback(work.discard)

    do(asyncio.create_task(room.watch()))
    while line := await lines.readline():
        try:
            request = json.loads(line)
        except ValueError:
            say({"error": "that is no request"})
            continue
        if request.get("do") == "stop":
            return
        do(asyncio.create_task(room.answer(request)))


async def door(path: str) -> None:
    """In the room's network, outside its walls: from a port there to Colleo's door, no more."""

    async def pour(a: asyncio.StreamReader, b: asyncio.StreamWriter) -> None:
        with contextlib.suppress(OSError):
            while data := await a.read(64 << 10):
                b.write(data)
                await b.drain()
            if b.can_write_eof():
                b.write_eof()

    async def one(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        out = None
        try:
            back, out = await asyncio.open_unix_connection(path)
            await asyncio.gather(pour(reader, out), pour(back, writer))
        except OSError:
            with contextlib.suppress(OSError, TimeoutError):  # closed with something unread, the answer would be lost
                async with asyncio.timeout(5):
                    await reader.read(64 << 10)
            writer.write(b"HTTP/1.1 502 Closed\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
        finally:
            for w in (writer, out):
                if w is not None:
                    w.close()

    server = await asyncio.start_server(one, "127.0.0.1", PORT)
    print("open", flush=True)
    lines = await _lines()
    while await lines.read(4096):
        pass
    server.close()


def main() -> int:
    if sys.argv[1:2] == ["door"]:
        asyncio.run(door(sys.argv[2]))
        return 0
    signal.signal(signal.SIGPIPE, signal.SIG_IGN)
    if (ready := os.environ.pop("COLLEO_ROOM_ABOUT", None)) is None:
        about = json.loads(_first_line() or b"{}")
        if "id" not in about:
            return 2
        _within(about)
    else:
        about = json.loads(ready)
    return asyncio.run(serve(about))


if __name__ == "__main__":
    sys.exit(main())
