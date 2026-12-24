"""The only way out of a room: a proxy on a unix socket, outside the room.

A room has no network card, so what this refuses cannot be reached another
way. It never leads to this computer or the network at home, at any level:
names are looked up here, and only a public address is connected to, the very
one that was checked.
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import os
import re
import socket
from collections.abc import Awaitable, Callable
from pathlib import Path
from urllib.parse import urlsplit

from .. import channel
from . import CLOSED, LOCAL

# Where the usual tools fetch programs from. Nothing can be posted there without an account.
USUAL = (
    "deb.debian.org", "security.debian.org", "archive.ubuntu.com", "ports.ubuntu.com", "security.ubuntu.com",
    "dl-cdn.alpinelinux.org", "cdn.alpinelinux.org", "pypi.org", "files.pythonhosted.org", "registry.npmjs.org",
    "index.crates.io", "static.crates.io", "proxy.golang.org", "sum.golang.org",
)  # fmt: skip
HEAD_S, CONNECT_S, IDLE_S = 15, 15, 300
MAX_HEAD, MAX_OPEN = 32 << 10, 200
_HOST = re.compile(r"(?=.{1,253}$)[a-z0-9]([a-z0-9_-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9_-]*[a-z0-9])?)*$")


class Closed(Exception):
    """This connection is not made; the words say why."""


def host_of(text: str) -> str:
    """A plain host name, however it was written. ValueError when it is none."""
    host = text.strip().lower()
    if "://" in host:
        host = urlsplit(host).hostname or ""
    host = host.rstrip(".")
    if not _HOST.match(host):
        raise ValueError(f"{text[:80]!r} is not an internet address")
    return host


def public(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    return ip.version == 4 and ip.is_global and not ip.is_multicast


def at_home(host: str) -> bool:
    """Plainly this computer or its network, told without looking the name up:
    a question to a name server would already carry something out of the room."""
    try:
        return not public(host)
    except ValueError:
        return "." not in host or host.endswith((".local", ".internal", ".lan", ".home.arpa", ".localhost"))


def listed(host: str, allowed) -> bool:
    """`example.com` on the list also means its subdomains only when written `*.example.com`."""
    return any(host == a or (a.startswith("*.") and host.endswith(a[1:])) for a in allowed)


class Door:
    """`ask(host)`: the user's yes or no for an address that is not on the list."""

    def __init__(self, path: Path, level: str, allowed=(), ask: Callable[[str], Awaitable[bool]] | None = None):
        self.path, self.level, self.allowed, self.ask = path, level, set(allowed), ask
        self.refused: list[str] = []  # for the agent: why something did not load
        self._asked: dict[str, asyncio.Future] = {}
        self._server: asyncio.Server | None = None
        self._open: set[asyncio.Task] = set()

    async def start(self) -> None:
        if self.level == LOCAL:
            raise ValueError("a local room has no door")
        self.path.unlink(missing_ok=True)
        before = os.umask(0o177)
        try:
            self._server = await channel.serve(self._one, self.path, limit=MAX_HEAD)
        finally:
            os.umask(before)

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
        for t in list(self._open):
            t.cancel()
        await asyncio.gather(*self._open, return_exceptions=True)
        self.path.unlink(missing_ok=True)

    async def _one(self, reader, writer) -> None:
        task = asyncio.current_task()
        self._open.add(task)
        out = None
        try:
            if len(self._open) > MAX_OPEN:
                raise Closed("too many connections at once")
            async with asyncio.timeout(HEAD_S):
                head = await reader.readuntil(b"\r\n\r\n")
            host, port, first = self._head(head)
            await self._may(host, port)
            back, out = await self._connect(host, port)
            if first is None:
                writer.write(b"HTTP/1.1 200 OK\r\n\r\n")
            else:
                out.write(first)
            await self._both(reader, writer, back, out)
        except Closed as exc:
            with contextlib.suppress(OSError):
                body = f"Colleo: {exc}\n".encode()
                writer.write(b"HTTP/1.1 403 Forbidden\r\nContent-Type: text/plain\r\nConnection: close\r\n")
                writer.write(b"Content-Length: %d\r\n\r\n" % len(body) + body)
                await writer.drain()
        except (OSError, TimeoutError, ValueError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            pass
        finally:
            self._open.discard(task)
            for w in (out, writer):
                if w is not None:
                    w.close()

    @staticmethod
    def _head(head: bytes) -> tuple[str, int, bytes | None]:
        """Where a request wants to go, and what to send there first."""
        line, _, rest = head.partition(b"\r\n")
        method, _, more = line.decode("latin-1").partition(" ")
        target, _, version = more.rpartition(" ")
        if not version.startswith("HTTP/1."):
            raise Closed("this is no request")
        if method == "CONNECT":
            host, _, port = target.rpartition(":")
            if not port.isdigit():
                raise Closed("this is no request")
            return Door._name(host), int(port), None
        url = urlsplit(target)
        if url.scheme != "http" or not url.hostname:
            raise Closed("this is no request")
        path = (url.path or "/") + (f"?{url.query}" if url.query else "")
        keep = [
            h for h in rest.split(b"\r\n")
            if h and not h.lower().startswith((b"proxy-", b"connection:", b"keep-alive:"))
        ]  # fmt: skip
        first = b"\r\n".join([f"{method} {path} {version}".encode("latin-1"), *keep, b"Connection: close", b"", b""])
        return Door._name(url.hostname), url.port or 80, first

    @staticmethod
    def _name(host: str) -> str:
        try:
            return host_of(host)
        except ValueError as exc:
            raise Closed(str(exc)) from None

    async def _may(self, host: str, port: int) -> None:
        if port == 25 or not 0 < port < 65536:
            raise Closed(f"port {port} is closed")
        if at_home(host):  # nobody is asked about it: it is never allowed
            raise Closed(f"{host} is on this computer or its own network")
        if self.level != CLOSED:
            return
        if port not in (80, 443):
            raise Closed(f"port {port} is closed in this room")
        if listed(host, self.allowed):
            return
        if self.ask is not None:
            # A program tries an address many times: the user hears of it once.
            if (answer := self._asked.get(host)) is None:
                answer = self._asked[host] = asyncio.ensure_future(self.ask(host))
            if await asyncio.shield(answer):
                self.allowed.add(host)
                return
        if host not in self.refused:
            self.refused = [*self.refused[-19:], host]
        raise Closed(f"{host} is not on the list of this room")

    async def _connect(self, host: str, port: int):
        loop = asyncio.get_running_loop()
        async with asyncio.timeout(CONNECT_S):
            try:
                found = await loop.getaddrinfo(host, port, family=socket.AF_INET, type=socket.SOCK_STREAM)
            except socket.gaierror:
                raise Closed(f"{host} was not found") from None
            addresses = list(dict.fromkeys(f[4][0] for f in found))
            # One private address among them is reason enough: such a name is a trick.
            if not addresses or not all(public(a) for a in addresses):
                raise Closed(f"{host} is on this computer or its own network")
            for a in addresses[:3]:
                try:
                    back, out = await asyncio.open_connection(a, port)
                except OSError:
                    continue
                if out.get_extra_info("sockname")[0] == a:
                    out.close()
                    raise Closed(f"{host} is this computer")
                return back, out
        raise Closed(f"{host} does not answer")

    @staticmethod
    async def _both(reader, writer, back, out) -> None:
        async def pipe(a, b):
            while True:
                async with asyncio.timeout(IDLE_S):
                    block = await a.read(1 << 16)
                if not block:
                    break
                b.write(block)
                await b.drain()
            if b.can_write_eof():
                b.write_eof()

        up = asyncio.create_task(pipe(reader, out))
        try:
            await pipe(back, writer)
        finally:
            up.cancel()
            await asyncio.gather(up, return_exceptions=True)
