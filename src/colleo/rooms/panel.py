"""What the user sees and does about rooms: the settings page and the
terminal. While Colleo runs, its program holds the rooms and does it; without
it nothing is on, and it is done right here."""

from __future__ import annotations

import asyncio
import json
import os
import sys

from .. import channel
from . import LEVELS, install
from .store import SETTINGS, SIZES, Rooms, machine_limits, size
from .tool import RoomTool

STEPS = ("create", "level", "allow", "done", "delete", "run", "wait")


def state(rooms: Rooms) -> dict:
    cores, memory = machine_limits()
    return {
        "why_not": install.why_not(),
        "ready": install.files() is not None,
        "vms": sys.platform == "darwin",
        "size_mb": round(install.to_download() / 1e6),
        "settings": rooms.settings(),
        "cores": cores,
        "memory_mb": memory,
        "sizes": {k: list(v) for k, v in SIZES.items()},
        "rooms": [
            {
                "id": r.id, "name": r.name, "owner": r.owner, "level": r.level, "kind": r.kind, "image": r.image, "cpus": r.cpus,
                "memory_mb": r.memory_mb, "disk_gb": r.disk_gb, "archived": r.archived, "used": r.used,
                "disk_used": rooms.disk_used(r), "allowed": r.allowed, "on": rooms.on(r),
            }
            for r in rooms.all()
        ],
    }  # fmt: skip


def first_size() -> None:
    """After the installation: a size that suits this computer, unless the user chose one."""
    rooms = Rooms()
    if not (rooms.root / "settings.json").exists():
        rooms.save_settings(size="medium" if machine_limits()[1] >= 2 * SIZES["medium"][1] else "small")


def setting(name: str, text: str):
    allowed = {"level": LEVELS, "size": tuple(SIZES), "off": ("true", "false")}.get(name)
    if name not in SETTINGS:
        raise ValueError(f"there is no setting {name[:40]}")
    if allowed is None:
        return max(0, min(int(text), 3650))
    if text not in allowed:
        raise ValueError(f"{name} is one of {', '.join(allowed)}")
    return text == "true" if name == "off" else text


async def do(rooms: Rooms, step: dict) -> dict:
    """One wish of the user, who needs no question about it. Then the new state."""
    what, said = str(step.get("do") or "status"), ""
    if what == "set":
        name = str(step.get("name"))
        rooms.save_settings(**{name: setting(name, str(step.get("value")))})
        if rooms.settings()["off"]:
            await rooms.close()
    elif what == "off":
        await rooms.off(rooms.find(str(step.get("name"))))
    elif what == "resize":
        room = rooms.find(str(step.get("name")))
        cpus, memory, disk = size(step.get("size"))
        rooms._fits(cpus, memory)
        if disk != room.disk_gb and rooms.disk(room).exists():
            raise ValueError("the disk of a room that was used keeps its size")
        await rooms.off(room)
        room.cpus, room.memory_mb, room.disk_gb = cpus, memory, disk
        rooms.save(room)
    elif what in STEPS:

        async def yes(_):
            return True

        # What a room prints goes to the user's own screen, not to a model.
        said = await RoomTool(rooms, "you", None, yes, here=lambda: True).run(step)
        if said.startswith("Not done: "):
            raise ValueError(said.removeprefix("Not done: "))
    elif what != "status":
        raise ValueError(f"there is no {what[:40]}")
    return state(rooms) | {"said": said}


async def ask(step: dict) -> dict:
    """From another program: through the running Colleo, or here."""
    from ..server import socket_path

    path, more = socket_path(int(os.getenv("COLLEO_PORT", "8765"))), {}
    try:
        if sys.platform == "win32":
            port, more["token"] = channel.read(path)
            reader, writer = await asyncio.open_connection("127.0.0.1", port, limit=16 << 20)
        else:
            reader, writer = await asyncio.open_unix_connection(path, limit=16 << 20)
    except (FileNotFoundError, ConnectionRefusedError):
        rooms = Rooms(program=install.files)
        try:
            return await do(rooms, step)
        finally:
            await rooms.close()
    try:
        writer.write(json.dumps({"op": "rooms", "step": step} | more).encode() + b"\n")
        await writer.drain()
        value = json.loads(await reader.readline())
    finally:
        writer.close()
    if "value" not in value:
        raise ValueError(value.get("error") or "Colleo is not ready")
    return value["value"]
