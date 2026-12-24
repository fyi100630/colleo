"""All rooms: what they are, which are on, and what becomes of them.

A room that nobody uses is switched off and comes back when it is needed; its
disk stays. A finished room is put into the archive. Archived rooms are only
deleted by themselves when the user chose a number of days for that.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import secrets
import shutil
import sys
import tempfile
import time
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import CLOSED, LEVELS, LOCAL, disks, home, podman, wsl
from .door import USUAL, Door, at_home, host_of
from .engine import Machine, RoomError

# name -> cores, memory in MB, disk in GB
SIZES = {"small": (2, 2048, 10), "medium": (4, 8192, 30), "large": (8, 16384, 60)}
IMAGE = "docker.io/library/debian:stable-slim"
SHORT = {
    "debian": IMAGE,
    "ubuntu": "docker.io/library/ubuntu:latest",
    "alpine": "docker.io/library/alpine:latest",
    "python": "docker.io/library/python:3-slim",
    "node": "docker.io/library/node:lts-slim",
}
SANDBOX, VM = "sandbox", "vm"
MIN_VM = (2, 1024, 10)  # below this a whole system is no use
SETTINGS = {"delete_after_days": 0, "idle_minutes": 10, "level": CLOSED, "size": "small", "off": False}
MIN_FREE_GB = 5
_IMAGE = re.compile(r"[a-z0-9][a-z0-9._:/@-]{0,250}$")


@dataclass
class Room:
    id: str
    name: str
    owner: str  # who made it: a colleague's id, or "you"
    project: str = ""
    level: str = CLOSED
    image: str = IMAGE
    cpus: int = 2
    memory_mb: int = 2048
    disk_gb: int = 10
    allowed: list[str] = field(default_factory=lambda: list(USUAL))
    kind: str = SANDBOX
    archived: float = 0.0  # when, or 0
    made: float = 0.0
    used: float = 0.0


def machine_limits() -> tuple[int, int]:
    """The cores of this computer, and the memory in MB rooms may take together: half of it."""
    if sys.platform == "win32":
        from ..browser import windows

        memory = windows.memory()[0] >> 20  # WSL gives its Linux half of it, too
    else:
        memory = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") >> 20
    return os.cpu_count() or 2, memory // 2


def size(text) -> tuple[int, int, int]:
    """small, medium, large, or for example {"cpus": 2, "memory_gb": 4, "disk_gb": 20}."""
    if isinstance(text, str):
        if text not in SIZES:
            raise RoomError(f"size is one of {', '.join(SIZES)}, or cpus, memory_gb and disk_gb")
        return SIZES[text]
    base = SIZES["small"]
    try:
        cpus = int(text.get("cpus") or base[0])
        memory = int(float(text.get("memory_gb") or base[1] / 1024) * 1024)
        disk = int(text.get("disk_gb") or base[2])
    except (AttributeError, TypeError, ValueError, OverflowError):
        raise RoomError("size needs numbers for cpus, memory_gb and disk_gb") from None
    if cpus < 1 or memory < 256 or not 2 <= disk <= 500:
        raise RoomError("a room needs at least 1 core, 0.25 GB of memory and 2 to 500 GB of disk")
    return cpus, memory, disk


def _inside(image: str) -> bool:
    """An image address that names this computer or the home network: rooms never lead there."""
    first, slash, _ = image.partition("/")
    names_a_server = "." in first or ":" in first or first == "localhost"
    return bool(slash) and names_a_server and at_home(first.partition(":")[0])


class Rooms:
    def __init__(self, root: Path | None = None, program: Callable[[], dict | None] | None = None):
        self.root = root or home()
        self._program = program
        self.machines: dict[str, Machine] = {}
        self.doors: dict[str, Door] = {}
        self.locks: dict[str, asyncio.Lock] = {}
        self.busy: dict[str, int] = {}
        self.starting: dict[str, int] = {}  # memory promised to rooms that are just starting
        self.asks: Callable[[Room, str], Awaitable[bool]] | None = None  # a new address for a closed room
        self.changed: Callable[[], None] = lambda: None

    # ------------------------------------------------------------ what is there
    def settings(self) -> dict:
        try:
            value = json.loads((self.root / "settings.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            value = {}
        return (
            SETTINGS | {k: v for k, v in value.items() if k in SETTINGS} if isinstance(value, dict) else dict(SETTINGS)
        )

    def save_settings(self, **change) -> dict:
        value = self.settings() | {k: v for k, v in change.items() if k in SETTINGS}
        self._write(self.root / "settings.json", value)
        return value

    def _write(self, path: Path, value) -> None:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        part = path.with_suffix(".part")
        part.write_text(json.dumps(value), encoding="utf-8")
        os.replace(part, path)

    def _dir(self, id: str) -> Path:
        return self.root / "all" / id

    def all(self) -> list[Room]:
        found = []
        for file in (self.root / "all").glob("*/room.json"):
            with contextlib.suppress(OSError, ValueError, TypeError):
                room = Room(**json.loads(file.read_text(encoding="utf-8")))
                if room.id == file.parent.name and room.level in LEVELS and room.kind in (SANDBOX, VM):
                    found.append(room)
        return sorted(found, key=lambda r: -r.used)

    def find(self, name: str, owner: str = "") -> Room:
        """By name or id. `owner`: only what this colleague may use."""
        rooms = [r for r in self.all() if not owner or r.owner in (owner, "you")]
        for r in rooms:
            if name in (r.id, r.name):
                return r
        names = ", ".join(r.name for r in rooms[:10]) or "none yet"
        raise RoomError(f"there is no room {name[:60]!r}. Rooms: {names}")

    def save(self, room: Room) -> None:
        self._write(self._dir(room.id) / "room.json", asdict(room))
        self.changed()

    def on(self, room: Room) -> bool:
        return (m := self.machines.get(room.id)) is not None and m.on

    def disk(self, room: Room) -> Path:
        return self._dir(room.id) / ("disk.raw" if room.kind == VM else "disk.ext4")

    def disk_used(self, room: Room) -> int:
        """Bytes really taken: the disk of a room is mostly holes."""
        if sys.platform in ("linux", "win32") and room.kind != VM:
            return podman.used(self._dir(room.id))
        try:
            return self.disk(room).stat().st_blocks * 512
        except OSError:
            return 0

    # ------------------------------------------------------------ a room's life
    def create(
        self, name: str, owner: str, project: str = "", level: str = "", image: str = "", spec="", kind=""
    ) -> Room:
        have = self.settings()
        name = re.sub(r"[^\w .-]", "", name).strip()[:40]
        if not name:
            raise RoomError("a room needs a name")
        if any(r.name == name for r in self.all()):
            raise RoomError(f"there is a room {name!r} already")
        level = level or have["level"]
        if level not in LEVELS:
            raise RoomError(f"level is one of {', '.join(LEVELS)}")
        kind = kind or SANDBOX
        if kind not in (SANDBOX, VM):
            raise RoomError(f"kind is {SANDBOX} or {VM}")
        if kind == VM and not self.vms():
            raise RoomError("virtual machines need a Mac; use a sandbox")
        cpus, memory, disk = size(spec or have["size"])
        if kind == VM:
            image = disks.address(image)
            if any(have < least for have, least in zip((cpus, memory, disk), MIN_VM, strict=True)):
                raise RoomError("a virtual machine needs at least 2 cores, 1 GB of memory and 10 GB of disk")
        else:
            image = SHORT.get(image, image) or IMAGE
            if not _IMAGE.match(image) or _inside(image):
                raise RoomError(f"image is one of {', '.join(SHORT)}, or the full address of a Linux image")
        self._fits(cpus, memory)
        now = time.time()
        room = Room(
            secrets.token_hex(6), name, owner, project, level, image, cpus, memory, disk, kind=kind, made=now, used=now
        )
        self.save(room)
        return room

    def vms(self) -> bool:
        """Whether this computer runs whole virtual machines too."""
        return ((self._program() if self._program else None) or {}).get("vms", True)

    def _fits(self, cpus: int, memory: int, taken: int = 0) -> None:
        cores, most = machine_limits()
        if cpus > cores:
            raise RoomError(f"this computer has {cores} cores")
        if memory > most:
            raise RoomError(
                f"rooms may take {most / 1024:.1f} GB of this computer's memory together; choose a smaller size"
            )
        if memory + taken > most:
            raise RoomError("the rooms that are on leave too little memory; finish one first, or choose a smaller size")

    def _taken(self, but: str) -> int:
        on = {r.id: r.memory_mb for r in self.all() if self.on(r)} | self.starting
        return sum(m for i, m in on.items() if i != but)

    @contextlib.asynccontextmanager
    async def use(self, room: Room, says: Callable[[str], None] = lambda _: None):
        """The room, switched on, for as long as this lasts."""
        self.busy[room.id] = self.busy.get(room.id, 0) + 1
        try:
            async with self.locks.setdefault(room.id, asyncio.Lock()):
                if not self.on(room):
                    await self._start(room, says)
            yield self.machines[room.id]
        finally:
            self.busy[room.id] -= 1
            with contextlib.suppress(RoomError):
                fresh = self.find(room.id)
                fresh.used, fresh.archived = time.time(), 0.0
                self.save(fresh)

    async def _start(self, room: Room, says) -> None:
        files = self._program() if self._program else None
        if files is None:
            raise RoomError("sandboxes are not installed; the user can add them in Colleo's settings")
        if shutil.disk_usage(self.root).free < MIN_FREE_GB << 30:
            raise RoomError(f"less than {MIN_FREE_GB} GB of disk space is free")
        await self._off(room)
        await self._make_place(room)
        self.starting[room.id] = room.memory_mb
        try:
            image = room.image
            if room.kind == VM and not self.disk(room).exists():
                image = str(await disks.ready(self.root / "images", room.image, says))
            about = {
                "id": room.id, "dir": str(self._dir(room.id)), "store": str(self.root / "images"),
                "kernel": files["kernel"], "vminit": files["vminit"], "image": image, "kind": room.kind,
                "cpus": room.cpus, "memoryMB": room.memory_mb, "diskGB": room.disk_gb,
            }  # fmt: skip
            if room.kind == VM:
                about["doorProgram"] = files["door"]  # it also does the work there
            if room.level != LOCAL:
                # Short, because the path of a unix socket must be.
                folder = Path(tempfile.mkdtemp(prefix="colleo-door-", dir=None if sys.platform == "win32" else "/tmp"))

                async def ask(host):
                    if self.asks is None or not await self.asks(room, host):
                        return False
                    self.allow(self.find(room.id), host)
                    return True

                door = self.doors[room.id] = Door(folder / "d", room.level, room.allowed, ask)
                await door.start()
                about |= {"door": str(door.path), "doorProgram": files["door"]}
            m = self.machines[room.id] = Machine(Path(files["program"]), about, says, files.get("args", ()))
            await m.start()
        except BaseException:
            await self._off(room)
            raise
        finally:
            self.starting.pop(room.id, None)
        self.changed()

    async def _make_place(self, room: Room) -> None:
        """Rooms nobody works in give way before a new one is refused."""
        for other in reversed(self.all()):
            if self._taken(room.id) + room.memory_mb <= machine_limits()[1]:
                break
            if other.id != room.id and self.on(other) and not self.busy.get(other.id):
                await self._off(other)
        self._fits(room.cpus, room.memory_mb, self._taken(room.id))

    async def _off(self, room: Room) -> None:
        if (m := self.machines.pop(room.id, None)) is not None:
            await m.stop()
        if (d := self.doors.pop(room.id, None)) is not None:
            await d.stop()
            with contextlib.suppress(OSError):
                d.path.parent.rmdir()

    async def off(self, room: Room) -> None:
        async with self.locks.setdefault(room.id, asyncio.Lock()):
            await self._off(room)
        self.changed()

    async def archive(self, room: Room) -> None:
        await self.off(room)
        room.archived = time.time()
        self.save(room)

    async def delete(self, room: Room) -> None:
        await self.off(room)
        if sys.platform in ("linux", "win32"):
            keeper = wsl if sys.platform == "win32" else podman
            try:
                await asyncio.to_thread(keeper.forget, self.root, room.id)
            except OSError as exc:
                raise RoomError(str(exc)) from None
        shutil.rmtree(self._dir(room.id), ignore_errors=True)
        self.changed()

    def allow(self, room: Room, host: str) -> str:
        host = ("*." + host_of(host[2:])) if host.startswith("*.") else host_of(host)
        if host not in room.allowed:
            room.allowed.append(host)
            self.save(room)
        if (d := self.doors.get(room.id)) is not None:
            d.allowed.add(host)
            d._asked.pop(host, None)
        return host

    async def set_level(self, room: Room, level: str) -> None:
        """Takes effect with the next start: what is open now is closed first."""
        await self.off(room)
        room.level = level
        self.save(room)

    async def project_done(self, project: str) -> None:
        for r in self.all():
            if project and r.project == project and not r.archived and r.owner != "you":
                await self.archive(r)

    async def sweep(self) -> None:
        """Every minute: switch off what rests, delete what the user let expire."""
        have, now = self.settings(), time.time()
        for r in self.all():
            if self.busy.get(r.id):
                continue
            if self.on(r) and now - r.used > 60 * max(1, have["idle_minutes"]):
                await self.off(r)
            elif r.archived and have["delete_after_days"] and now - r.archived > 86400 * have["delete_after_days"]:
                await self.delete(r)

    async def close(self) -> None:
        await asyncio.gather(*(self.off(r) for r in self.all() if r.id in self.machines), return_exceptions=True)
