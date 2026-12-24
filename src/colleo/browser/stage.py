"""The page of a helper, live on the stage, where the user can lend a hand.

The page never leaves the browser it runs in, so nothing of it is lost. The
browser sends a picture only when something on the page changed, and only while
someone looks. While the user works on the page, the helper waits; what the
user types goes to the page and nowhere else.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import sys
import time
from collections.abc import Awaitable, Callable

PICTURES_A_S = 12
IDLE_S = 3  # so long after the user's last touch the helper goes on
WIDTH, HEIGHT = 1440, 900
MODS = {"alt": 1, "control": 2, "command": 4, "shift": 8}
KEYS = {
    "Enter": (13, "\r"), "Tab": (9, ""), "Backspace": (8, ""), "Delete": (46, ""), "Escape": (27, ""),
    "ArrowLeft": (37, ""), "ArrowUp": (38, ""), "ArrowRight": (39, ""), "ArrowDown": (40, ""),
    "Home": (36, ""), "End": (35, ""), "PageUp": (33, ""), "PageDown": (34, ""),
}  # fmt: skip
EDITS = {"a": "selectAll", "z": "undo", "c": "copy", "x": "cut"}


class Stage:
    def __init__(self, address: Callable[[], str | None], target: Callable[[], Awaitable[str | None]]):
        self.address, self.target = address, target
        self.send: Callable[[dict], Awaitable[None]] | None = None
        self.about: dict = {}  # the address and title of the page
        self.asks = ""  # what the user should do; the helper waits for it
        self.done = asyncio.Event()
        self.touched = 0.0
        self.hold = contextlib.nullcontext
        self.task: asyncio.Task | None = None
        self.ws = None
        self.n, self.size, self.at, self.last = 0, (WIDTH, HEIGHT), None, None

    @property
    def open(self) -> bool:
        return self.task is not None and not self.task.done()

    async def show(self) -> None:
        """Someone looks: pictures come until nobody does."""
        if self.open:
            if self.last and self.send:
                await self.send(self.last)
            if await self.target() == self.at:
                return
            await self.hide()
        self.task = asyncio.create_task(self._held())

    async def hide(self) -> None:
        task, self.task = self.task, None
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task

    async def _held(self) -> None:
        async with self.hold():  # its pages do not go to rest meanwhile
            await self._run()

    async def _run(self) -> None:
        import websockets

        address, self.at = await asyncio.to_thread(self.address), await self.target()
        if address is None or self.at is None:
            return
        with contextlib.suppress(OSError, websockets.ConnectionClosed, KeyError):
            async with websockets.connect(address, max_size=1 << 26, proxy=None) as self.ws:
                mine = await self._ask("Target.attachToTarget", None, targetId=self.at, flatten=True)
                s = None
                async for raw in self.ws:
                    m = json.loads(raw)
                    if m.get("id") == mine:
                        s = self.s = m["result"]["sessionId"]
                        await self._ask(
                            "Page.startScreencast", s, format="jpeg", quality=65, maxWidth=WIDTH, maxHeight=HEIGHT
                        )
                        if sys.platform == "linux":  # else a still page is not painted, and nothing comes
                            await self._ask("Page.bringToFront", s)
                    elif m.get("method") == "Page.screencastFrame":
                        p, began = m["params"], time.monotonic()
                        self.size = p["metadata"]["deviceWidth"], p["metadata"]["deviceHeight"]
                        self.last = self.view() | {"jpeg": p["data"]}
                        if self.send:
                            await self.send(self.last)
                        # The next picture comes only after this answer.
                        await asyncio.sleep(max(0, 1 / PICTURES_A_S - (time.monotonic() - began)))
                        await self._ask("Page.screencastFrameAck", s, sessionId=p["sessionId"])
        self.ws = None

    def view(self) -> dict:
        more = {"asks": self.asks} if self.asks else {}
        return {"url": "", "title": ""} | self.about | {"live": True} | more

    async def _ask(self, method: str, session: str | None, **params) -> int:
        self.n += 1
        more = {"sessionId": session} if session else {}
        await self.ws.send(json.dumps({"id": self.n, "method": method, "params": params} | more))
        return self.n

    # ------------------------------------------------------------ the user's hand
    async def hand(self, d: dict) -> None:
        kind = d.get("kind")
        if kind == "show":
            return await self.show()
        if kind == "hide":
            return await self.hide()
        if kind == "done":
            self.touched = 0.0
            self.done.set()
            return
        if self.ws is None or not getattr(self, "s", None):
            return
        self.touched = time.monotonic()
        mods = sum(MODS.get(m, 0) for m in d.get("mods") or [])
        x, y = (min(1.0, max(0.0, float(d.get(k) or 0))) * n for k, n in zip("xy", self.size, strict=True))
        if kind in ("down", "up", "move", "drag"):
            what = {"down": "mousePressed", "up": "mouseReleased"}.get(kind, "mouseMoved")
            button = {"button": "right" if d.get("right") else "left"} if kind != "move" else {}
            held = {"buttons": 1} if kind == "drag" else {}
            clicks = {"clickCount": min(3, max(1, int(d.get("clicks") or 1)))} if kind in ("down", "up") else {}
            await self._ask(
                "Input.dispatchMouseEvent", self.s, type=what, x=x, y=y, modifiers=mods, **button, **held, **clicks
            )
        elif kind == "scroll":
            await self._ask(
                "Input.dispatchMouseEvent", self.s, type="mouseWheel", x=x, y=y,
                deltaX=float(d.get("dx") or 0), deltaY=float(d.get("dy") or 0),
            )  # fmt: skip
        elif kind == "text":
            await self._ask("Input.insertText", self.s, text=str(d.get("text") or "")[:20_000])
        elif kind == "key":
            await self._key(str(d.get("text") or ""), mods)

    async def _key(self, key: str, mods: int) -> None:
        more: dict = {"key": key, "code": key, "modifiers": mods}
        if key in KEYS:
            code, text = KEYS[key]
            more["windowsVirtualKeyCode"] = code
        elif len(key) == 1 and mods & (MODS["command"] | MODS["control"]):
            text, more["windowsVirtualKeyCode"] = "", ord(key.upper())
            more["code"] = f"Key{key.upper()}"
            if edit := EDITS.get(key.lower()):
                more["commands"] = [edit]
        else:
            return
        down = {"type": "keyDown", "text": text} if text else {"type": "rawKeyDown"}
        await self._ask("Input.dispatchKeyEvent", self.s, **more, **down)
        more.pop("commands", None)
        await self._ask("Input.dispatchKeyEvent", self.s, type="keyUp", **more)

    def busy(self) -> bool:
        """The user's hand is on the page."""
        return time.monotonic() - self.touched < IDLE_S


class OwnStage(Stage):
    """The same with Colleo's own browser on Windows, over the channel its
    steps take: that browser has no port another program could steer it by."""

    def __init__(self, engine, session: str, target: Callable[[], Awaitable[str | None]]):
        super().__init__(lambda: None, target)
        self.engine, self.session = engine, session

    async def _run(self) -> None:
        self.at = await self.target()
        if self.at is None:
            return
        writer = None
        with contextlib.suppress(OSError, ValueError, KeyError):
            reader, writer = await self.engine.channel()
            try:
                writer.write(json.dumps({"live": self.session}).encode() + b"\n")
                self.ws, self.s = writer, "live"
                while line := await reader.readline():
                    p = json.loads(line)
                    self.size = p["width"], p["height"]
                    self.last = self.view() | {"jpeg": p["jpeg"]}
                    if self.send:
                        await self.send(self.last)
                    writer.write(b'{"next": true}\n')  # the next picture comes only after this
                    await writer.drain()
            finally:
                self.ws = None
                writer.close()

    async def _ask(self, method: str, session: str | None, **params) -> int:
        self.ws.write(json.dumps({"method": method, "params": params}).encode() + b"\n")
        await self.ws.drain()
        return 0
