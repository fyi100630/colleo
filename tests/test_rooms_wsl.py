"""Rooms on Windows. What Windows itself does is told by a stand-in for wsl.exe
(fake_wsl.py). The whole way, with Ubuntu's base, Podman and a real room, runs
as root on Linux where FAKE_WSL names a folder that holds the installed system:
see `test_a_room_from_windows_and_back`."""

import asyncio
import io
import os
import sys
import tarfile
from pathlib import Path

import pytest

from colleo.rooms import install, wsl
from colleo.rooms.store import Rooms
from colleo.rooms.tool import RoomTool

FAKE = Path(__file__).with_name("fake_wsl.py")


@pytest.fixture
def there(tmp_path, monkeypatch):
    monkeypatch.setattr(wsl, "_there", False)
    monkeypatch.setenv("COLLEO_WSL", str(FAKE))
    monkeypatch.setenv("FAKE_WSL", str(tmp_path / "wsl"))
    (tmp_path / "wsl").mkdir()


def test_without_wsl_the_user_learns_how_to_get_it(tmp_path, monkeypatch):
    monkeypatch.setattr(wsl, "_there", False)
    monkeypatch.setenv("COLLEO_WSL", str(tmp_path / "wsl.exe"))
    assert "wsl --install --no-distribution" in wsl.why_not() and wsl.files(tmp_path) is None
    (tmp_path / "wsl.exe").write_text("#!/bin/sh\nexit 1\n")
    (tmp_path / "wsl.exe").chmod(0o755)
    assert wsl.why_not()  # the program is on every Windows, WSL itself is not


@pytest.mark.skipif(sys.platform == "win32", reason="the stand-in needs a shell")
def test_only_colleos_own_linux_is_asked_about(there, tmp_path):
    assert wsl.why_not() == "" and not wsl._imported()
    (tmp_path / "wsl" / "Ubuntu").mkdir()
    assert not wsl._imported()
    (tmp_path / "wsl" / wsl.NAME).mkdir()
    assert wsl._imported()
    wsl.remove(tmp_path)  # no room is left: the system goes, the user's own stays
    assert [p.name for p in (tmp_path / "wsl").iterdir()] == ["Ubuntu"]


def test_what_runs_in_there_is_ours_and_whole():
    with tarfile.open(fileobj=io.BytesIO(wsl._files())) as t:
        assert set(t.getnames()) == {
            "colleo/__init__.py", "colleo/rooms/__init__.py", "colleo/rooms/podman.py", "wsl_inside.py",
        }  # fmt: skip
    p = install.pins()["wsl"]
    assert all(x["url"].startswith("https://cdimage.ubuntu.com/") and len(x["sha256"]) == 64 for x in p.values())
    assert "enabled = false" in wsl.CONF.split("[interop]")[1] and "enabled = false" in wsl.CONF.split("[interop]")[0]


def test_links_stay_behind_and_nothing_leads_out(tmp_path):
    f = io.BytesIO()
    with tarfile.open(fileobj=f, mode="w") as t:
        for name, kind in (("x", tarfile.DIRTYPE), ("x/a", tarfile.REGTYPE), ("x/l", tarfile.SYMTYPE)):
            m = tarfile.TarInfo(name)
            m.type, m.linkname, m.mode = kind, "/etc/passwd" if kind == tarfile.SYMTYPE else "", 0o755
            t.addfile(m)
    wsl._unpack(f, tmp_path / "to")
    assert [p.name for p in (tmp_path / "to").iterdir()] == ["a"]
    f = io.BytesIO()
    with tarfile.open(fileobj=f, mode="w") as t:
        t.addfile(tarfile.TarInfo("../out"))
    with pytest.raises(tarfile.TarError):
        wsl._unpack(f, tmp_path / "other")
    with pytest.raises(ValueError):
        wsl._unpack(None, tmp_path / "other")
    (tmp_path / "to" / "link").symlink_to("/etc/passwd")
    f = io.BytesIO()
    wsl._pack(tmp_path / "to", f)
    f.seek(0)
    assert tarfile.open(fileobj=f).getnames() == ["x", "x/a"]


@pytest.mark.skipif("FAKE_WSL" not in os.environ, reason="needs root and FAKE_WSL=/folder with the installed system")
def test_a_room_from_windows_and_back(tmp_path, monkeypatch):
    monkeypatch.setenv("COLLEO_WSL", str(FAKE))
    monkeypatch.setenv("COLLEO_CHANNEL", "port")
    monkeypatch.setenv("COLLEO_ROOMS_HOME", str(tmp_path / "rooms"))
    (tmp_path / "rooms" / "wsl").mkdir(parents=True)
    wsl._put_files(tmp_path / "rooms")
    mine = tmp_path / "mine"
    (mine / "d").mkdir(parents=True)
    (mine / "d" / "x.sh").write_text("echo from windows\n")

    async def go():
        async def yes(_):
            return True

        rooms = Rooms(program=lambda: wsl.files(tmp_path / "rooms"))
        tool = RoomTool(rooms, "anna", mine, yes)
        do = lambda **step: tool.run({"name": "test", **step})  # noqa: E731
        try:
            await do(do="create", level="open")
            out = await do(do="run", command="id -u; ls /sys/class/net; ls /mnt; exit 3")
            assert out == "[exit 3]\n0\nlo"
            await do(do="put", file="d", to="/work/d")
            assert "from windows" in await do(do="run", command="sh d/x.sh; ln -s /etc/passwd d/l; echo new > d/y")
            await do(do="get", file="/work/d", to="back")
            assert sorted(p.name for p in (mine / "back").iterdir()) == ["x.sh", "y"]
            assert "Not done" in await do(do="get", file="/work/none", to="n")
            ask = (
                "perl -MIO::Socket -e '$s=IO::Socket::INET->new(q(127.0.0.1:3128)); "
                "print $s qq(GET http://192.168.0.1/ HTTP/1.1\\r\\nHost: x\\r\\n\\r\\n); print join(q(), <$s>)'"
            )
            assert "is on this computer or its own network" in await do(do="run", command=ask)
            assert "stopped after 1 seconds" in await do(do="run", command="sleep 30", limit=1)
            assert "exit 137" in await do(do="run", command="perl -e '$x = chr(65) x 2400000000'")
        finally:
            await do(do="delete")
            await rooms.close()

    asyncio.run(go())
