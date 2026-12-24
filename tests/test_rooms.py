"""Rooms with a stand-in for the engine: a real folder plays the small computer."""

import asyncio
import os
import sys
import time

import pytest

from colleo.rooms import CLOSED, LOCAL, OPEN, engine, store, tool
from colleo.rooms.engine import Machine, Printed, RoomError
from colleo.rooms.store import Rooms
from colleo.rooms.tool import RoomTool

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="rooms need macOS or Linux")

ENGINE = """#!{python}
import base64, json, os, shutil, subprocess, sys, threading
say = lambda v: (sys.stdout.write(json.dumps(v) + "\\n"), sys.stdout.flush())
room = json.loads(sys.stdin.readline())
inside = room["dir"] + "/inside"
os.makedirs(inside + "/work", exist_ok=True)
json.dump(room, open(room["dir"] + "/about.json", "w"))
if room["image"].endswith("broken"):
    say({{"state": "failed", "error": "no such image"}}); sys.exit(1)
if room["image"].endswith("hangs"):
    say({{"state": "starting"}}); sys.stdin.read(); sys.exit(0)
say({{"state": "starting"}}); say({{"state": "ready"}})
def one(r):
    n = r["id"]
    try:
        if r["do"] == "exec":
            p = subprocess.run(r["argv"], cwd=inside + r["cwd"], capture_output=True, timeout=r["limit"])
            say({{"id": n, "out": base64.b64encode(p.stdout + p.stderr).decode()}}); say({{"id": n, "exit": p.returncode}})
        elif r["do"] in ("in", "out"):
            a, b = (r["from"], inside + r["to"]) if r["do"] == "in" else (inside + r["from"], r["to"])
            shutil.copytree(a, b, symlinks=True, dirs_exist_ok=True) if os.path.isdir(a) else shutil.copyfile(a, b, follow_symlinks=False)
            say({{"id": n, "ok": True}})
    except subprocess.TimeoutExpired:
        say({{"id": n, "error": "late", "late": True}})
    except Exception as e:
        say({{"id": n, "error": str(e)}})
for line in sys.stdin:
    r = json.loads(line)
    if r["do"] == "stop": break
    if r["do"] == "exec" and "die" in r["argv"][-1]: os._exit(3)
    threading.Thread(target=one, args=(r,), daemon=True).start()
"""


@pytest.fixture
def rooms(tmp_path, monkeypatch):
    program = tmp_path / "engine"
    program.write_text(ENGINE.format(python=sys.executable))
    program.chmod(0o755)
    monkeypatch.setattr(store, "MIN_FREE_GB", 0)
    monkeypatch.setattr(store, "machine_limits", lambda: (8, 8192))
    monkeypatch.setattr(tool, "machine_limits", lambda: (8, 8192))
    files = {"program": str(program), "kernel": "k", "vminit": "v", "door": "d"}
    return Rooms(tmp_path / "rooms", lambda: files)


def agent(rooms, folder, yes=True, owner="ada", **more):
    folder.mkdir(exist_ok=True)
    asked = []

    async def ask(what):
        asked.append(what)
        return yes

    t = RoomTool(rooms, owner, folder, ask, **more)
    t.asked = asked
    return t


def go(rooms, work):
    async def all_of_it():
        try:
            return await work()
        finally:
            await rooms.close()

    return asyncio.run(all_of_it())


def test_an_agent_makes_a_room_and_works_in_it_without_a_question(rooms, tmp_path):
    a = agent(rooms, tmp_path / "copy")
    (a.folder / "in.txt").write_text("hello")

    async def work():
        assert "2 cores" in await a.run({"do": "create", "name": "build"})
        assert "in.txt is in build" in await a.run({"do": "put", "name": "build", "file": "in.txt"})
        assert (
            await a.run({"do": "run", "name": "build", "command": "cat in.txt; echo x > out.txt; exit 3"})
            == "[exit 3]\nhellox"[:-1]
        )
        await a.run({"do": "get", "name": "build", "file": "/work/out.txt", "to": "o/out.txt"})
        assert "in the archive" in await a.run({"do": "done", "name": "build"}) + await a.run({"do": "list"})
        assert not rooms.machines and not rooms.doors
        assert "exit 0" in await a.run({"do": "run", "name": "build", "command": "cat out.txt"})  # and it is back
        assert not rooms.find("build").archived

    go(rooms, work)
    assert (a.folder / "o/out.txt").read_text() == "x\n" and not a.asked


def test_more_than_it_may_now_needs_the_user(rooms, tmp_path):
    no = agent(rooms, tmp_path / "copy", yes=False)

    async def work():
        await no.run({"do": "create", "name": "r"})
        assert "said no" in await no.run({"do": "level", "name": "r", "level": "open"})
        assert "said no" in await no.run({"do": "allow", "name": "r", "address": "github.com"})
        assert rooms.find("r").level == CLOSED and "github.com" not in rooms.find("r").allowed
        n = len(no.asked)
        await no.run({"do": "level", "name": "r", "level": "local"})  # stricter: nobody is asked
        assert rooms.find("r").level == LOCAL and len(no.asked) == n
        assert "said no" in await no.run({"do": "level", "name": "r", "level": "closed"})

    go(rooms, work)


def test_a_local_room_is_closed_to_a_model_elsewhere(rooms, tmp_path):
    far = agent(rooms, tmp_path / "copy", owner="ada")
    here = agent(rooms, tmp_path / "copy", yes=False, owner="ada", here=lambda: True)
    (far.folder / "a.txt").write_text("a")

    async def work():
        await far.run({"do": "create", "name": "secret", "level": "local"})
        await far.run({"do": "create", "name": "other"})
        for step in (
            {"do": "run", "command": "ls"},
            {"do": "get", "file": "/work/a.txt"},
            {"do": "send", "file": "a", "to_room": "other"},
        ):
            assert "only a model on this computer" in await far.run(step | {"name": "secret"})
        assert not rooms.machines
        await here.run({"do": "put", "name": "secret", "file": "a.txt"})
        assert await here.run({"do": "run", "name": "secret", "command": "cat a.txt"}) == "[exit 0]\na"
        import json

        about = json.loads((rooms._dir(rooms.find("secret").id) / "about.json").read_text())
        assert "door" not in about and not rooms.doors  # no way out at all
        assert "said no" in await here.run({"do": "get", "name": "secret", "file": "/work/a.txt", "to": "b.txt"})
        assert "said no" in await here.run({"do": "send", "name": "secret", "file": "a.txt", "to_room": "other"})

    go(rooms, work)
    assert not (here.folder / "b.txt").exists()


def test_rooms_work_together(rooms, tmp_path):
    a = agent(rooms, tmp_path / "copy")

    async def work():
        for n, level in (("one", "closed"), ("two", "closed"), ("three", "open")):
            await a.run({"do": "create", "name": n, "level": level})
        await a.run(
            {"do": "run", "name": "one", "command": "mkdir -p app && echo 1 > app/x && ln -s /etc/passwd app/link"}
        )
        assert "is in two" in await a.run({"do": "send", "name": "one", "file": "app", "to_room": "two"})
        assert await a.run({"do": "run", "name": "two", "command": "ls app"}) == "[exit 0]\nx"
        assert not a.asked
        await a.run({"do": "send", "name": "one", "file": "app", "to_room": "three"})
        assert len(a.asked) == 1 and "open" in a.asked[0]

    go(rooms, work)


def test_files_stay_in_the_agents_folder(rooms, tmp_path):
    a = agent(rooms, tmp_path / "copy")
    (tmp_path / "secret").write_text("s")
    (a.folder / "link").symlink_to(tmp_path / "secret")
    (a.folder / "d").mkdir()
    (a.folder / "d/link").symlink_to(tmp_path / "secret")
    (a.folder / "d/ok").write_text("ok")

    async def work():
        await a.run({"do": "create", "name": "r"})
        for bad in ("../secret", "/etc/hosts", "link", "none"):
            assert "Not done" in await a.run({"do": "put", "name": "r", "file": bad})
        await a.run({"do": "put", "name": "r", "file": "d"})
        assert await a.run({"do": "run", "name": "r", "command": "ls d"}) == "[exit 0]\nok"
        await a.run(
            {
                "do": "run",
                "name": "r",
                "command": f"ln -s {tmp_path}/secret evil; mkdir e; ln -s {tmp_path} e/up; echo 1 > e/f",
            }
        )
        for bad in ({"file": "evil"}, {"file": "/work/../x"}, {"file": "e/f", "to": "../out"}):
            assert "Not done" in await a.run({"do": "get", "name": "r"} | bad)
        await a.run({"do": "get", "name": "r", "file": "e"})
        assert sorted(os.listdir(a.folder / "e")) == ["f"]
        # What is written never goes through a link that lies there.
        await a.run({"do": "get", "name": "r", "file": "e/f", "to": "d/link2"})
        assert (tmp_path / "secret").read_text() == "s"

    go(rooms, work)


def test_another_colleagues_room_is_not_there(rooms, tmp_path):
    a, b, you = (agent(rooms, tmp_path / n, owner=n) for n in ("ada", "ben", "you"))

    async def work():
        await a.run({"do": "create", "name": "hers"})
        await you.run({"do": "create", "name": "yours"})
        assert "no room" in await b.run({"do": "run", "name": "hers", "command": "ls"})
        assert "hers" not in await b.run({"do": "list"}) and "yours" in await b.run({"do": "list"})
        assert "is deleted" in await b.run({"do": "delete", "name": "yours"}) and b.asked  # the user's: asked first
        assert "is deleted" in await a.run({"do": "delete", "name": "hers"}) and not a.asked

    go(rooms, work)


def test_sizes_fit_this_computer(rooms, tmp_path):
    a = agent(rooms, tmp_path / "copy")

    async def work():
        for bad in ("huge", {"cpus": 99}, {"memory_gb": 9}, {"cpus": 0.2}, {"disk_gb": 9999}, {"memory_gb": "x"}):
            assert "Not done" in await a.run({"do": "create", "name": "x", "size": bad})
        assert "3 cores, 1.5 GB" in await a.run({"do": "create", "name": "own", "size": {"cpus": 3, "memory_gb": 1.5}})
        # Three rooms of 4 GB, and place for two: the one nobody uses gives way.
        for n in "abc":
            await a.run({"do": "create", "name": n, "size": {"memory_gb": 4}})
            assert "exit 0" in await a.run({"do": "run", "name": n, "command": "true"})
        assert [rooms.on(rooms.find(n)) for n in "abc"] == [False, True, True]
        # The two that work do not.
        jobs = [asyncio.create_task(rooms_busy(rooms, n)) for n in "bc"]
        await asyncio.sleep(0.2)
        assert "too little memory" in await a.run({"do": "run", "name": "a", "command": "true"})
        await asyncio.gather(*jobs)

    go(rooms, work)


async def rooms_busy(rooms, name):
    async with rooms.use(rooms.find(name)):
        await asyncio.sleep(1)


def test_nothing_waits_without_an_end(rooms, tmp_path, monkeypatch):
    monkeypatch.setattr(tool, "PATIENCE_S", 0.3)
    monkeypatch.setattr(engine, "START_S", 0.5)
    a = agent(rooms, tmp_path / "copy")

    async def work():
        await a.run({"do": "create", "name": "r"})
        assert "job 1" in await a.run({"do": "run", "name": "r", "command": "sleep 1; echo late"})
        for _ in range(60):  # a busy computer takes longer
            if "late" in (said := await a.run({"do": "wait", "job": 1})):
                break
        assert "late" in said
        monkeypatch.setattr(tool, "PATIENCE_S", 10)
        assert "stopped after 1 seconds" in await a.run({"do": "run", "name": "r", "command": "sleep 30", "limit": 1})
        assert "went off" in await a.run({"do": "run", "name": "r", "command": "die"})
        assert "exit 0" in await a.run({"do": "run", "name": "r", "command": "true"})  # it starts again
        await a.run({"do": "create", "name": "h", "image": "example.com/hangs"})
        began = time.monotonic()
        assert "did not start in time" in await a.run({"do": "run", "name": "h", "command": "true"})
        await a.run({"do": "create", "name": "b", "image": "example.com/broken"})
        assert "no such image" in await a.run({"do": "run", "name": "b", "command": "true"})
        assert time.monotonic() - began < 8 and set(rooms.machines) == {rooms.find("r").id}

    go(rooms, work)


def test_rest_archive_and_deletion(rooms, tmp_path):
    a = agent(rooms, tmp_path / "copy", project="p")

    async def work():
        await a.run({"do": "create", "name": "r"})
        await a.run({"do": "run", "name": "r", "command": "true"})
        await rooms.sweep()
        assert rooms.on(rooms.find("r"))
        old = rooms.find("r")
        old.used -= 3600
        rooms.save(old)
        await rooms.sweep()
        assert not rooms.on(rooms.find("r"))
        await rooms.project_done("p")
        kept = rooms.find("r")
        assert kept.archived
        kept.archived -= 40 * 86400
        rooms.save(kept)
        await rooms.sweep()
        assert rooms.find("r")  # by default nothing is ever deleted
        rooms.save_settings(delete_after_days=30, nonsense=1)
        await rooms.sweep()
        with pytest.raises(RoomError):
            rooms.find("r")

    go(rooms, work)


def test_without_the_download_it_says_so(tmp_path):
    rooms = Rooms(tmp_path, lambda: None)
    a = agent(rooms, tmp_path / "copy")

    async def work():
        await a.run({"do": "create", "name": "r"})
        assert "not installed" in await a.run({"do": "run", "name": "r", "command": "true"})

    go(rooms, work)


def test_very_much_text_keeps_both_ends():
    p = Printed(10)
    for part in (b"abc", b"defgh", b"x" * 100, b"12345"):
        p.add(part)
    assert p.text().startswith("abcde") and p.text().endswith("12345") and "103 bytes" in p.text()
    q = Printed(10)
    q.add(b"abcdefgh")
    assert q.text() == "abcdefgh"


def test_the_engine_gets_no_network(rooms):
    """Every level: the room is told of a door or of nothing, never of a network."""
    assert "network" not in Machine.__doc__ and OPEN in store.LEVELS
    swift = (store.Path(__file__).parents[1] / "rooms/Sources/colleo-room/main.swift").read_text(encoding="utf-8")
    assert "networking: false" in swift and "config.interfaces = []" in swift and "Vmnet" not in swift


def test_the_users_page(rooms, monkeypatch, tmp_path):
    from colleo.rooms import panel

    async def work():
        now = await panel.do(rooms, {"do": "create", "name": "mine", "level": "local"})
        assert now["rooms"][0]["level"] == "local" and not now["rooms"][0]["on"]
        now = await panel.do(rooms, {"do": "run", "name": "mine", "command": "echo hi"})
        assert now["said"].endswith("hi") and now["rooms"][0]["on"]
        now = await panel.do(
            rooms, {"do": "resize", "name": "mine", "size": {"cpus": 4, "memory_gb": 1, "disk_gb": 10}}
        )
        assert (now["rooms"][0]["cpus"], now["rooms"][0]["memory_mb"], now["rooms"][0]["on"]) == (4, 1024, False)
        assert (await panel.do(rooms, {"do": "set", "name": "delete_after_days", "value": "30"}))["settings"][
            "delete_after_days"
        ] == 30
        for bad in (
            {"do": "x"},
            {"do": "set", "name": "level", "value": "x"},
            {"do": "set", "name": "x"},
            {"do": "create"},
        ):
            with pytest.raises(ValueError):
                await panel.do(rooms, bad)
        with pytest.raises(RoomError):
            await panel.do(rooms, {"do": "off", "name": "none"})

    go(rooms, work)


def test_the_line_of_the_main_assistant():
    from colleo.commands import parse_line

    c = parse_line('room {"do": "run", "name": "a", "command": "echo \\"x\\" # y"}')
    assert c.verb == "room" and c.args["step"]["command"] == 'echo "x" # y'
    assert getattr(parse_line("room list"), "verb", "") != "room"


def test_what_a_task_did_in_a_local_room_is_not_remembered():
    from types import SimpleNamespace

    from colleo.server.session import Session

    s = SimpleNamespace(private_tasks={1}, memory=True, _history=[], history=[], user_tasks=set(), mode="m")
    s.clock = SimpleNamespace(now=lambda: 0)
    t = SimpleNamespace(id=1, title="t")
    Session.remember(s, t, "secret")
    assert s._history == []
    t.id = 2
    Session.remember(s, t, "public")
    assert len(s._history) == 1


def test_the_users_documents_need_a_yes_and_keys_never_leave(rooms, tmp_path):
    a = agent(rooms, tmp_path / "home", owner="you", asks_files=True)
    (a.folder / ".ssh").mkdir()
    (a.folder / ".ssh/id").write_text("key")
    (a.folder / "a.txt").write_text("a")

    async def work():
        await a.run({"do": "create", "name": "r"})
        for bad in (".ssh/id", "Library", "."):
            (a.folder / "Library").mkdir(exist_ok=True)
            assert "documents" in await a.run({"do": "put", "name": "r", "file": bad})
        assert not a.asked
        assert "is in r" in await a.run({"do": "put", "name": "r", "file": "a.txt"}) and len(a.asked) == 1
        assert "documents" in await a.run({"do": "get", "name": "r", "file": "a.txt", "to": ".zshrc"})

    go(rooms, work)


def test_a_task_from_a_local_room_never_goes_to_a_model_elsewhere_nor_to_the_phone():
    from types import SimpleNamespace

    from colleo.config import Config
    from colleo.server.session import Session

    heard, sent = [], []

    async def send(x):
        sent.append(x)

    async def work():
        s = Session(Config(provider="fake", decider="fake", stt="fake"), ws=SimpleNamespace(send=send))
        s.team_hub = SimpleNamespace(
            session=s, memory_on=False, phone=SimpleNamespace(told_app=lambda k, d: heard.append(k))
        )
        s.private_task = True
        with pytest.raises(ValueError, match="only a model here"):
            s.brain("openai:gpt-6", planning=True)
        for kind in ("say", "confirm.request", "computer.label.updated"):
            await s.emit(kind, text="secret", label="Working")
        s.private_task = False
        await s.emit("say", text="hello")

    asyncio.run(work())
    assert heard == ["computer.label.updated", "say"]
    assert sum("secret" in x for x in sent) == 3  # the app on this Mac hears all of it


def test_a_merge_puts_the_sandboxes_of_the_project_away(monkeypatch):
    from types import SimpleNamespace

    from colleo.server import team

    done = []

    async def project_done(p):
        done.append(p)

    monkeypatch.setattr(team.rooms, "shared", lambda: SimpleNamespace(project_done=project_done))
    hub = SimpleNamespace(room_tools={("p", "mia"): 1, ("q", "theo"): 2})
    asyncio.run(team.TeamHub._archive_rooms(hub, "p"))
    assert done == ["p"] and list(hub.room_tools) == [("q", "theo")]
