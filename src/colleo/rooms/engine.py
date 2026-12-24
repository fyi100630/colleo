"""One running room: the program that holds it, and what is asked of it.

Nothing here waits without an end. When Colleo ends, the program sees its
input close and switches the room off (rooms/Sources/colleo-room/main.swift).
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import itertools
import json
from collections.abc import Callable
from pathlib import Path

START_S = 90  # to start, once the image is there
FETCH_S = 900  # to fetch and unpack an image
FILES_S = 300
STOP_S = 20
KEEP = 400_000  # characters of what a program prints: the start and the end


class RoomError(RuntimeError):
    """What went wrong, in words an agent can act on."""


class Printed:
    """What a program printed. Of very much, the beginning and the end."""

    def __init__(self, keep: int = KEEP):
        self.half, self.head, self.tail, self.left = keep // 2, bytearray(), bytearray(), 0

    def add(self, data: bytes) -> None:
        room = self.half - len(self.head)
        self.head += data[:room] if room > 0 else b""
        self.tail += data[max(0, room) :]
        if (over := len(self.tail) - self.half) > 0:
            del self.tail[:over]
            self.left += over

    def text(self) -> str:
        cut = f"\n[... {self.left:,} bytes left out ...]\n".encode() if self.left else b""
        return (bytes(self.head) + cut + bytes(self.tail)).decode("utf-8", "replace")


class Machine:
    """The program of one room. `about`: the first line it gets (struct Room)."""

    def __init__(self, program: Path, about: dict, says: Callable[[str], None] = lambda _: None, args=()):
        self.program, self.about, self.says, self.args = program, about, says, args
        self.proc: asyncio.subprocess.Process | None = None
        self.waiting: dict[int, asyncio.Future] = {}
        self.printed: dict[int, Printed] = {}
        self.numbers = itertools.count(1)
        self.reader: asyncio.Task | None = None
        self.state = asyncio.Event()
        self.now, self.problem = "", ""

    @property
    def on(self) -> bool:
        return self.proc is not None and self.proc.returncode is None and self.now == "ready"

    async def start(self) -> None:
        log = Path(self.about["dir"]) / "engine.log"
        log.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with log.open("wb") as err:
            self.proc = await asyncio.create_subprocess_exec(
                str(self.program), *self.args, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=err,
                limit=8 << 20, start_new_session=True,
            )  # fmt: skip
        self.reader = asyncio.create_task(self._read())
        try:
            await self._send(self.about)
            async with asyncio.timeout(FETCH_S) as limit:
                while self.now != "ready":
                    await self.state.wait()
                    self.state.clear()
                    if self.now in ("failed", "off"):
                        raise RoomError(self.problem or "the room did not start")
                    if self.now == "starting":
                        limit.reschedule(asyncio.get_running_loop().time() + START_S)
        except TimeoutError:
            await self.kill()
            raise RoomError(f"the room did not start in time ({self.now or 'nothing came back'})") from None
        except BaseException:
            await self.kill()
            raise

    async def _send(self, value: dict) -> None:
        if self.proc is None or self.proc.returncode is not None:
            raise RoomError("the room is off")
        try:
            self.proc.stdin.write(json.dumps(value).encode() + b"\n")
            await self.proc.stdin.drain()
        except (ConnectionError, OSError) as exc:
            raise RoomError("the room went off") from exc

    async def _read(self) -> None:
        with contextlib.suppress(ValueError, OSError):
            while line := await self.proc.stdout.readline():
                try:
                    value = json.loads(line)
                except ValueError:
                    continue
                n = value.get("id")
                if n is None:
                    if "state" in value:
                        self.now, self.problem = value["state"], str(value.get("error") or "")[:600]
                        self.says(self.now)
                        self.state.set()
                elif "out" in value:
                    if n in self.printed:
                        self.printed[n].add(base64.b64decode(value["out"]))
                elif (f := self.waiting.get(n)) is not None and not f.done():
                    f.set_result(value)
        if self.now != "failed":
            self.now = "off"
        self.state.set()
        for f in self.waiting.values():
            if not f.done():
                f.set_exception(RoomError("the room went off while this ran"))

    async def _ask(self, limit: float, **request) -> tuple[dict, int]:
        n = next(self.numbers)
        f = self.waiting[n] = asyncio.get_running_loop().create_future()
        try:
            await self._send({"id": n, **request})
            async with asyncio.timeout(limit):
                return await f, n
        except TimeoutError:
            raise RoomError(f"no answer within {limit:.0f} seconds") from None
        finally:
            self.waiting.pop(n, None)
            f.cancel()

    async def run(self, argv: list[str], limit: int, cwd: str = "/work", env: dict | None = None) -> tuple[int, str]:
        """The exit status and what it printed. -1: stopped after `limit` seconds."""
        n = next(self.numbers)
        f = self.waiting[n] = asyncio.get_running_loop().create_future()
        printed = self.printed[n] = Printed()
        try:
            await self._send({"id": n, "do": "exec", "argv": argv, "cwd": cwd, "env": env or {}, "limit": limit})
            async with asyncio.timeout(limit + 30):  # the room counts itself; this is for one that hangs
                value = await f
        except TimeoutError:
            raise RoomError("the room does not answer any more") from None
        except asyncio.CancelledError:
            with contextlib.suppress(RoomError):
                await self._send({"id": next(self.numbers), "do": "kill", "from": str(n)})
            raise
        finally:
            self.waiting.pop(n, None)
            self.printed.pop(n, None)
        if value.get("late"):
            return -1, printed.text()
        if "error" in value:
            raise RoomError(str(value["error"])[:600])
        return int(value.get("exit", 0)), printed.text()

    async def put(self, src: Path, dst: str) -> None:
        await self._files("in", str(src), dst)

    async def get(self, src: str, dst: Path) -> None:
        await self._files("out", src, str(dst))

    async def _files(self, do: str, src: str, dst: str) -> None:
        value, _ = await self._ask(FILES_S, **{"do": do, "from": src, "to": dst})
        if "error" in value:
            raise RoomError(str(value["error"])[:600])

    async def stop(self) -> None:
        if self.proc is None or self.proc.returncode is not None:
            return
        with contextlib.suppress(RoomError, TimeoutError):
            await self._send({"id": 0, "do": "stop"})
            async with asyncio.timeout(STOP_S):
                await self.proc.wait()
        await self.kill()

    async def kill(self) -> None:
        if self.proc is not None and self.proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                self.proc.kill()
            await self.proc.wait()
        if self.reader is not None:
            await asyncio.gather(self.reader, return_exceptions=True)
