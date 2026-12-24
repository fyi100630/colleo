"""The door of a room: what may not be reached stays out of reach."""

import asyncio
import contextlib
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

from colleo.rooms import CLOSED, LOCAL, OPEN, door, wider
from colleo.rooms.door import Door, host_of, listed, public

mac = pytest.mark.skipif(sys.platform == "win32", reason="rooms need macOS or Linux")


def through(level, request, allowed=(), ask=None, names=None, monkeypatch=None):
    """What a program in the room gets back for one request."""

    async def go():
        # A unix socket's path must be short.
        folder = Path(tempfile.mkdtemp(dir="/tmp"))
        d = Door(folder / "d", level, allowed, ask)

        async def server(r, w):
            got = await r.readuntil(b"\r\n\r\n")
            w.write(b"HTTP/1.1 200 OK\r\n\r\nreached " + got)
            await w.drain()
            w.close()

        s = await asyncio.start_server(server, "127.0.0.1", 0)
        real = s.sockets[0].getsockname()[1]
        loop = asyncio.get_running_loop()

        async def look(host, port, **_):
            return [(2, 1, 6, "", (a, port)) for a in (names or {}).get(host, ["93.184.216.34"])]

        async def connect(address, port):
            assert public(address)
            return await REAL("127.0.0.1", real)

        monkeypatch.setattr(loop, "getaddrinfo", look)
        monkeypatch.setattr(door.asyncio, "open_connection", connect)
        monkeypatch.setattr(door, "HEAD_S", 2)
        await d.start()
        try:
            out = []
            for one in [request] if isinstance(request, bytes) else request:
                r, w = await asyncio.open_unix_connection(str(d.path))
                w.write(one)
                got = b""
                with contextlib.suppress(TimeoutError):
                    async with asyncio.timeout(3):
                        if one.startswith(b"CONNECT"):
                            got = await r.readuntil(b"\r\n\r\n")
                            if b"200" in got:
                                w.write(b"hello\r\n\r\n")
                        got += await r.read()
                w.close()
                out.append(got)
            return out if not isinstance(request, bytes) else out[0], d
        finally:
            await d.stop()
            s.close()
            shutil.rmtree(folder)

    return asyncio.run(go())


REAL = asyncio.open_connection


def connect(host, port=443):
    return f"CONNECT {host}:{port} HTTP/1.1\r\nHost: {host}\r\n\r\n".encode()


@mac
def test_open_reaches_the_internet(monkeypatch):
    got, _ = through(OPEN, connect("example.com"), monkeypatch=monkeypatch)
    assert b"reached hello" in got
    got, _ = through(
        OPEN, b"GET http://example.com/a?b=1 HTTP/1.1\r\nHost: example.com\r\nProxy-Authorization: x\r\n\r\n",
        monkeypatch=monkeypatch,
    )  # fmt: skip
    assert b"reached GET /a?b=1 HTTP/1.1" in got and b"Proxy-" not in got and b"Connection: close" in got


@mac
@pytest.mark.parametrize(
    "address", ["127.0.0.1", "192.168.1.1", "10.0.0.5", "169.254.169.254", "100.64.0.1", "0.0.0.0", "224.0.0.1"]
)
def test_no_level_reaches_this_computer_or_the_home_network(monkeypatch, address):
    for names, host in (({"trick.example.com": [address]}, "trick.example.com"),
                        ({"half.example.com": ["93.184.216.34", address]}, "half.example.com"),
                        ({address: [address]}, address)):  # fmt: skip
        got, _ = through(OPEN, connect(host), names=names, monkeypatch=monkeypatch)
        assert b"403" in got and b"own network" in got


@mac
def test_closed_reaches_only_its_list(monkeypatch):
    got, _ = through(CLOSED, connect("pypi.org"), ["pypi.org"], monkeypatch=monkeypatch)
    assert b"reached" in got
    for bad in (
        connect("evil.example"),
        connect("pypi.org.evil.example"),
        connect("a.pypi.org"),
        connect("pypi.org", 22),
    ):
        got, d = through(CLOSED, bad, ["pypi.org"], monkeypatch=monkeypatch)
        assert b"403" in got and b"reached" not in got


@mac
def test_a_new_address_is_asked_for_once(monkeypatch):
    asked = []

    async def ask(host):
        asked.append(host)
        return host == "good.example"

    got, _ = through(
        CLOSED, [connect("good.example")] * 3 + [connect("bad.example")] * 3, ask=ask, monkeypatch=monkeypatch
    )
    assert asked == ["good.example", "bad.example"]
    assert [b"reached" in g for g in got] == [True] * 3 + [False] * 3


@mac
def test_nonsense_reaches_nothing(monkeypatch):
    for bad in (b"hello\r\n\r\n", b"CONNECT x HTTP/1.1\r\n\r\n", b"GET ftp://a.example/ HTTP/1.1\r\n\r\n",
                b"CONNECT [::1]:443 HTTP/1.1\r\n\r\n", b"CONNECT mail.example:25 HTTP/1.1\r\n\r\n",
                b"GET / HTTP/1.1\r\nHost: a.example\r\n\r\n", b"x" * 40_000):  # fmt: skip
        got, _ = through(OPEN, bad, monkeypatch=monkeypatch)
        assert b"reached" not in got


def test_a_local_room_has_no_door():
    with pytest.raises(ValueError):
        asyncio.run(Door(Path("/nonexistent/x"), LOCAL).start())


def test_names_and_levels():
    assert host_of("https://Example.com./a") == "example.com"
    for bad in ("", "a b", "::1", "a/b", "-a.com", "a..b"):
        with pytest.raises(ValueError):
            host_of(bad)
    assert listed("a.b.com", ["*.b.com"]) and not listed("b.com", ["*.b.com"]) and not listed("ab.com", ["*.b.com"])
    assert not public("::ffff:8.8.8.8") and not public("2001:4860:4860::8888") and public("8.8.8.8")
    assert wider(LOCAL, CLOSED) and wider(CLOSED, OPEN) and not wider(OPEN, OPEN) and not wider(OPEN, LOCAL)


def test_nobody_is_asked_about_the_home_network():
    from colleo.rooms import CLOSED
    from colleo.rooms.door import Closed, Door, at_home

    asked = []

    async def ask(host):
        asked.append(host)
        return True

    async def work():
        d = Door(None, CLOSED, (), ask)
        for host in ("192.168.1.1", "169.254.169.254", "10.0.0.5", "nas.local", "router", "localhost"):
            with pytest.raises(Closed):
                await d._may(host, 80)
        await d._may("example.com", 443)

    asyncio.run(work())
    assert asked == ["example.com"] and not at_home("1.1.1.1") and not at_home("a.example")
