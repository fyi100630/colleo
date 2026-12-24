"""Rooms on Linux, with a stand-in for Podman: a folder plays the container.
What holds a real room was tried with real Podman (see clients/README.md)."""

import asyncio
import functools
import json
import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from colleo.rooms import install, podman, tool
from colleo.rooms.store import Rooms

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Podman holds the rooms on Linux only")

PODMAN = """#!{python}
import json, os, pathlib, shutil, signal, subprocess, sys
a = sys.argv[1:]
while a[0].startswith("--"):
    if a[0] == "--root": root = pathlib.Path(a[1])
    a = a[2:]
root.mkdir(parents=True, exist_ok=True)
with open(root / "calls", "a") as f: f.write(json.dumps(a) + "\\n")
what, name = a[0], a[-1]
def no(why): print("Error: " + why, file=sys.stderr); sys.exit(125)
if a[:2] == ["image", "exists"]: sys.exit(0)
if a[:2] == ["container", "exists"]: sys.exit(0 if (root / name).is_dir() else 1)
if a[:2] == ["container", "inspect"]: print(12345); sys.exit(0)
if what in ("pull", "run") and "broken" in " ".join(a): no("manifest unknown")
if what == "create": (root / a[a.index("--name") + 1] / "work").mkdir(parents=True)
if what == "start":
    (root / name / "on").write_text(str(os.getpid())); sys.stdin.read(); (root / name / "on").unlink(missing_ok=True)
if what == "rm": shutil.rmtree(root / name, ignore_errors=True)
if what == "exec":
    cwd, env, a = "/", dict(os.environ), a[1:]
    while a[0].startswith("-"):
        if a[0] == "-w": cwd = a[1]
        if a[0] == "-e": env[a[1].partition("=")[0]] = a[1].partition("=")[2]
        a = a[2:]
    if not (root / a[0] / "on").exists(): no("container state improper")
    if a[1:] == ["/bin/sh", "-c", "test -d /work"]: sys.exit(0)
    sys.exit(subprocess.run(a[1:], cwd=str(root / a[0]) + cwd, env=env).returncode)
"""


def wait(test):
    @functools.wraps(test)
    def run(*args, **more):
        asyncio.run(test(*args, **more))

    return run


@pytest.fixture
def rooms(tmp_path, monkeypatch):
    programs = tmp_path / "bin"
    programs.mkdir()
    for name in podman.NEEDS:
        (programs / name).write_text(PODMAN.format(python=sys.executable) if name == "podman" else "#!/bin/sh\n")
        (programs / name).chmod(0o755)
    monkeypatch.setenv("PATH", f"{programs}:/usr/bin:/bin")
    monkeypatch.setattr(podman, "_has_ids", lambda file: True)
    return Rooms(tmp_path / "rooms", lambda: install.files(tmp_path / "rooms"))


def calls(rooms):
    return [json.loads(x) for x in (rooms.root / "podman/store/calls").read_text().splitlines()]


def worker(rooms, folder):
    async def yes(_):
        return True

    folder.mkdir(exist_ok=True)
    return tool.RoomTool(rooms, "you", folder, yes, here=lambda: True)


def test_nothing_is_there_before_the_user_installs_it(rooms):
    assert install.files(rooms.root) is None and install.why_not() == ""
    assert install.to_download(rooms.root) > 0
    seen = []
    install.install(seen.append, rooms.root)
    assert seen[-1] == 1.0 and install.to_download(rooms.root) == 0
    assert install.files(rooms.root)["vms"] is False
    install.remove(rooms.root)
    assert install.files(rooms.root) is None


def test_what_is_missing_is_said_with_the_command_for_it(rooms, tmp_path, monkeypatch):
    monkeypatch.setattr(podman, "_has_ids", lambda file: False)
    assert "sudo usermod --add-subuids" in install.why_not()
    monkeypatch.setenv("PATH", str(tmp_path / "nothing"))
    assert install.why_not().endswith("sudo apt install crun podman uidmap util-linux")
    table = json.loads(
        (Path(__file__).parents[1] / "clients/linux/app/ui/lang/zh-Hant.json").read_text(encoding="utf-8")
    )
    for words in (r"Install them with: ", r"Add them with: "):
        assert any(re.search(words + r"\{0\}$", k) for k in table)


def test_numbers_for_a_sandbox_are_the_users_own(tmp_path):
    file, me = tmp_path / "subuid", os.getuid()
    file.write_text("somebody:100000:65536\n")
    assert not podman._has_ids(file) and not podman._has_ids(tmp_path / "none")
    file.write_text(f"somebody:100000:65536\n{me}:165536:65536\n")
    assert podman._has_ids(file)
    file.write_text(f"{me}:165536:1000\n")
    assert not podman._has_ids(file)


def test_a_failed_installation_says_why_and_leaves_nothing_on(rooms, monkeypatch):
    monkeypatch.setattr("colleo.rooms.store.IMAGE", "example.org/broken")
    with pytest.raises(install.InstallError, match="manifest unknown"):
        install.install(lambda p: None, rooms.root)
    assert install.files(rooms.root) is None


@wait
async def test_a_room_lives_from_its_first_command_until_it_is_deleted(rooms, tmp_path):
    install.install(lambda p: None, rooms.root)
    t = worker(rooms, tmp_path / "mine")
    try:
        assert "is made" in await t.run({"do": "create", "name": "a", "level": "local"})
        assert await t.run({"do": "run", "name": "a", "command": "pwd; exit 3"}) == (
            f"[exit 3]\n{rooms.root}/podman/store/colleo-{rooms.find('a').id}/work"
        )
        made = next(c for c in calls(rooms) if c[0] == "create")
        assert made[made.index("--network") + 1] == "none", "a room has no network card"
        assert "0:1:65535" in made and "no-new-privileges" in made and "-v" not in made
        room = rooms.find("a")
        assert rooms.on(room)
        await rooms.off(room)
        store = rooms.root / "podman/store" / f"colleo-{room.id}"
        assert store.is_dir() and not (store / "on").exists()
        assert rooms.disk_used(room) == 12345
        await t.run({"do": "delete", "name": "a"})
        assert not store.exists()
    finally:
        await t.close()
        await rooms.close()


@wait
async def test_a_command_past_its_time_ends_with_all_it_started(rooms, tmp_path):
    install.install(lambda p: None, rooms.root)
    t = worker(rooms, tmp_path / "mine")
    try:
        await t.run({"do": "create", "name": "a", "level": "local"})
        started = time.monotonic()
        said = await t.run({"do": "run", "name": "a", "limit": 1, "command": "sleep 61.25 & sleep 62.25"})
        assert said.startswith("[stopped after 1 seconds") and time.monotonic() - started < 20
        assert subprocess.run(["pgrep", "-f", r"^sleep 6[12]\.25$"], capture_output=True).stdout == b""
    finally:
        await t.close()
        await rooms.close()


@wait
async def test_there_are_no_virtual_machines(rooms, tmp_path):
    install.install(lambda p: None, rooms.root)
    said = await worker(rooms, tmp_path / "mine").run({"do": "create", "name": "v", "kind": "vm"})
    assert said == "Not done: virtual machines need a Mac; use a sandbox."
    assert "virtual machine" not in tool.HELP and "this Mac" not in tool.HELP


@wait
async def test_the_way_out_leads_to_the_door_and_closes_with_its_input(tmp_path, monkeypatch):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    monkeypatch.setattr(podman, "PORT", port)
    end = asyncio.StreamReader()

    async def lines():
        return end

    async def answer(reader, writer):
        writer.write(b"door: " + await reader.readline())
        writer.close()

    monkeypatch.setattr(podman, "_lines", lines)
    path = str(tmp_path / "door.sock")
    server = await asyncio.start_unix_server(answer, path)
    way = asyncio.create_task(podman.door(path))
    await asyncio.sleep(0.2)

    async def ask():
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(b"hello\n")
        try:
            return await asyncio.wait_for(reader.read(), 5)
        finally:
            writer.close()

    assert await ask() == b"door: hello\n"
    server.close()
    os.unlink(path)
    assert (await ask()).startswith(b"HTTP/1.1 502")
    end.feed_eof()
    await asyncio.wait_for(way, 5)
    with pytest.raises(OSError):
        await ask()
