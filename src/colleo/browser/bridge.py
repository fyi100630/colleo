"""One set of sign-ins for both engines.

Chromium and WebKit each keep their own files, so a sign-in made in one would
be missing in the other. When the user changes the engine, what websites keep
moves over: cookies, local storage and databases. The one used last is right,
so what was signed out there is signed out in the other too.

Everything goes from one program on this Mac to the other through a private
socket. Nothing is written to a log, shown to a model or sent anywhere.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import shutil
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

from . import CHROMIUM, WEBKIT, save_settings, settings
from .engine import Engine

MOST_ORIGINS = 150
SESSION = "session.json"  # cookies that would end with the browser
SCRIPT = Path(__file__).with_name("storage.js")


# An empty page in place of a website's. In a tab's past (move.py) it asks for
# the real page as soon as someone goes back to it.
EMPTY = base64.b64encode(
    b"<script>const again=()=>location.reload();addEventListener('pageshow',e=>{if(e.persisted||"
    b"performance.getEntriesByType('navigation')[0]?.type==='back_forward')again()})</script>"
).decode()


def origin(url: str) -> str | None:
    p = urlsplit(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        return None
    return f"{p.scheme}://{p.netloc.rsplit('@', 1)[-1].lower()}"


# ------------------------------------------------------------------ Chromium
class Protocol:
    """A short talk with Chromium itself."""

    def __init__(self, engine: Engine):
        self.engine, self.n = engine, 0
        self.children: list[str] = []  # embedded pages that run apart (see move.py)

    async def __aenter__(self):
        import websockets

        address = await asyncio.to_thread(self.engine.address)
        if address is None:
            raise ConnectionError("Colleo's browser does not answer. Try again.")
        self.ws = await websockets.connect(address, max_size=1 << 27, proxy=None)
        return self

    async def __aexit__(self, *_):
        await self.ws.close()

    async def call(self, method: str, session: str | None = None, **params) -> dict:
        from websockets.exceptions import ConnectionClosed

        try:
            return await self._call(method, session, params)
        except ConnectionClosed as exc:  # not an OSError: it would end the whole task
            raise ConnectionError("Colleo's browser closed the connection. Try again.") from exc

    async def _call(self, method: str, session: str | None, params: dict) -> dict:
        """The answer; {"error"} when it was refused. Requests of a page that
        is held (see _on_page) are answered with an empty page meanwhile."""
        self.n += 1
        mine = self.n
        await self.ws.send(
            json.dumps({"id": mine, "method": method, "params": params} | ({"sessionId": session} if session else {}))
        )
        async with asyncio.timeout(20):
            while True:
                m = json.loads(await self.ws.recv())
                if m.get("id") == mine:
                    return m.get("result", {"error": m.get("error")})
                if m.get("method") == "Target.attachedToTarget" and m["params"]["targetInfo"]["type"] == "iframe":
                    self.children.append(m["params"]["sessionId"])
                if m.get("method") == "Fetch.requestPaused":
                    self.n += 1
                    p = {"requestId": m["params"]["requestId"], "responseCode": 200, "body": EMPTY}
                    p["responseHeaders"] = [
                        {"name": "Content-Type", "value": "text/html"},
                        {"name": "Cache-Control", "value": "no-store"},
                    ]
                    await self.ws.send(
                        json.dumps(
                            {"id": self.n, "method": "Fetch.fulfillRequest", "params": p, "sessionId": m["sessionId"]}
                        )
                    )

    async def page(self) -> tuple[str, str]:
        target = (await self.call("Target.createTarget", url="about:blank"))["targetId"]
        return target, (await self.call("Target.attachToTarget", targetId=target, flatten=True))["sessionId"]

    async def on_origin(self, session: str, where: str, expression: str):
        """Runs on an empty page of that address. Nothing is asked of the website."""
        await self.call("Page.navigate", session, url=where + "/")
        r = await self.call("Runtime.evaluate", session, expression=expression, awaitPromise=True, returnByValue=True)
        return (r.get("result") or {}).get("value")


def _places(root: Path) -> list[str]:
    """The addresses that keep something in Chromium, newest first. Read from
    its own lists while it is closed."""
    folder, out = root / "ardia" / "Chromium" / "Default", []
    if (file := folder / "LocalStorage").is_file():
        with tempfile.TemporaryDirectory(prefix=".list-", dir=root) as tmp:
            for end in ("", "-wal"):  # the newest rows are in the second
                if (part := Path(f"{file}{end}")).is_file():
                    shutil.copyfile(part, Path(tmp) / f"l{end}")
            with contextlib.suppress(sqlite3.Error), closing(sqlite3.connect(Path(tmp) / "l")) as db:
                for (key,) in db.execute("select storage_key from maps order by last_accessed desc"):
                    out.append(key.decode(errors="replace") if isinstance(key, bytes) else str(key))
    # https_www.example.com_0: scheme, host, port (0 is the usual one).
    for d in sorted((folder / "IndexedDB").glob("http*_*_*")):
        scheme, _, rest = d.name.split(".indexeddb")[0].partition("_")
        host, _, number = rest.rpartition("_")
        out.append(f"{scheme}://{host}" + ("" if number == "0" else f":{number}"))
    # "^" marks what an embedded page kept: it belongs to the page around it.
    return list(dict.fromkeys(o for u in out if "^" not in u and (o := origin(u))))[:MOST_ORIGINS]


def _neutral(c: dict) -> dict:
    out = {k: c[k] for k in ("name", "value", "path")} | {
        "secure": bool(c.get("secure")),
        "httpOnly": bool(c.get("httpOnly")),
    }
    if c["domain"].startswith("."):
        out["domain"] = c["domain"]
    else:
        out["url"] = f"{'https' if c.get('secure') else 'http'}://{c['domain']}{c['path']}"
    if not c.get("session") and c.get("expires", -1) > 0:
        out["expires"] = c["expires"]
    if c.get("sameSite"):
        out["sameSite"] = c["sameSite"]
    return out


def _who(c: dict) -> tuple:
    return c["name"], c.get("domain") or urlsplit(c["url"]).hostname, c["path"]


async def _chromium_cookies(p: Protocol) -> list[dict]:
    r = await p.call("Storage.getCookies")
    if "cookies" not in r:
        raise ConnectionError("The sign-ins could not be read.")
    return [_neutral(c) for c in r["cookies"] if not c.get("partitionKey")]


async def _chromium_put(p: Protocol, cookies: list[dict]) -> int:
    if "error" not in await p.call("Storage.setCookies", cookies=cookies):
        return len(cookies)
    done = 0  # one that is refused does not stop the others
    for c in cookies:
        done += "error" not in await p.call("Storage.setCookies", cookies=[c])
    return done


async def _from_chromium(engine: Engine, places: list[str]) -> dict:
    async with Protocol(engine) as p:
        cookies = await _chromium_cookies(p)
        target, s = await p.page()
        await p.call("Fetch.enable", s)
        storage = {}
        for o in places:
            with contextlib.suppress(TimeoutError):
                got = await p.on_origin(s, o, f"{SCRIPT.read_text(encoding='utf-8').strip()}.dump()")
                if isinstance(got, dict):
                    storage[o] = got
        await p.call("Target.closeTarget", targetId=target)
    return {"cookies": cookies, "storage": storage}


async def _to_chromium(engine: Engine, data: dict) -> None:
    async with Protocol(engine) as p:
        old = await _chromium_cookies(p)
        target, s = await p.page()
        keep = {_who(c) for c in data["cookies"]}
        for c in old:
            if _who(c) not in keep:
                name, host, path = _who(c)
                await p.call("Network.deleteCookies", s, name=name, domain=host, path=path)
        await _chromium_put(p, data["cookies"])
        await p.call("Fetch.enable", s)
        for o, kept in data["storage"].items():
            with contextlib.suppress(TimeoutError):
                await p.on_origin(s, o, f"{SCRIPT.read_text(encoding='utf-8').strip()}.load({json.dumps(kept)})")
        await p.call("Target.closeTarget", targetId=target)


async def _read(engine: Engine, places: list[str]) -> dict:
    """Every cookie, and the storage of these addresses, while it goes on working."""
    await engine.ensure()
    if engine.core == CHROMIUM:
        return await _from_chromium(engine, places)
    return (await engine.ask(limit=60, dump=SCRIPT.read_text(encoding="utf-8"), only=places))["data"]


async def _add(engine: Engine, data: dict) -> None:
    """These cookies and this storage more, and `drop` less."""
    if engine.core != CHROMIUM:
        await engine.ask(limit=60, load=data, script=SCRIPT.read_text(encoding="utf-8"))
        return
    async with Protocol(engine) as p:
        target, s = await p.page()
        for name, host, path in data["drop"]:
            await p.call("Network.deleteCookies", s, name=name, domain=host, path=path)
        await _chromium_put(p, data["cookies"])
        await p.call("Fetch.enable", s)
        for o, kept in data["storage"].items():
            with contextlib.suppress(TimeoutError):
                await p.on_origin(s, o, f"{SCRIPT.read_text(encoding='utf-8').strip()}.load({json.dumps(kept)})")
        await p.call("Target.closeTarget", targetId=target)


class Both:
    """Keeps the sign-ins of the two engines the same while both run. Each
    side is compared with what it had last time, so a sign-out counts too."""

    def __init__(self, chromium: Engine, webkit: Engine):
        self.engines = {CHROMIUM: chromium, WEBKIT: webkit}
        self.had: dict[str, dict[tuple, dict]] = {}
        self.pids: dict[str, int | None] = {}
        self.lock = asyncio.Lock()

    @staticmethod
    def _by(cookies: list[dict]) -> dict[tuple, dict]:
        return {_who(c): c | ({"expires": round(c["expires"])} if "expires" in c else {}) for c in cookies}

    def _pid(self, core: str) -> int | None:
        return (self.engines[core].running() or {}).get("pid")

    async def carry(self, source: str, places: list[str]) -> None:
        """What changed in `source` goes to the other engine, with the storage
        of these addresses; what changed there comes back."""
        other = WEBKIT if source == CHROMIUM else CHROMIUM
        a, b = self.engines[source], self.engines[other]
        async with self.lock:
            here, there = await _read(a, places), await _read(b, [])
            new, old = self._by(here["cookies"]), self._by(there["cookies"])
            known = all(self.pids.get(c) == self._pid(c) for c in (source, other)) and self.had
            if known:
                was, were = self.had[source], self.had[other]
                gone = [w for w in was if w not in new]
                fresh = [w for w in new if new[w] != was.get(w)]
                back = {"cookies": [], "storage": {}, "drop": []}
                back["cookies"] = [old[w] for w in old if old[w] != were.get(w) and w not in fresh and w not in gone]
                back["drop"] = [list(w) for w in were if w not in old and w not in fresh]
                if back["cookies"] or back["drop"]:
                    await _add(a, back)
            elif source == CHROMIUM:  # a new start: WebKit gets what Ardia has, no more and no less
                gone, fresh = [w for w in old if w not in new], list(new)
            else:
                gone, fresh = [], list(new)
            data = {"cookies": [new[w] for w in fresh], "storage": here["storage"], "drop": [list(w) for w in gone]}
            await _add(b, data)
            self.had = {c: self._by((await _read(self.engines[c], []))["cookies"]) for c in (source, other)}
            self.pids = {c: self._pid(c) for c in (source, other)}


# -------------------------------------------------------------------- either
async def put(engine: Engine, cookies: list[dict]) -> int:
    """More sign-ins into the engine in use."""
    await engine.ensure()
    if engine.core == WEBKIT:
        return int((await engine.ask(cookies=cookies))["data"]["count"])
    async with Protocol(engine) as p:
        return await _chromium_put(p, cookies)


async def _dump(engine: Engine) -> dict:
    if engine.core == CHROMIUM:
        await engine.stop()  # only then are its own lists complete
        places = await asyncio.to_thread(_places, engine.root)
        await engine.ensure()
        return await _from_chromium(engine, places)
    await engine.ensure()
    return (await engine.ask(limit=120, dump=SCRIPT.read_text(encoding="utf-8")))["data"]


async def _load(engine: Engine, data: dict) -> None:
    await engine.ensure()
    if engine.core == CHROMIUM:
        await _to_chromium(engine, data)
    else:
        await engine.ask(limit=120, load=data, script=SCRIPT.read_text(encoding="utf-8"))


async def change(core: str, root: Path | None = None) -> None:
    """Use the other engine, with the sign-ins of the one used until now. When
    they cannot be read, nothing in the other is touched and nothing changes."""
    engine = Engine(root)
    if engine.core == core:
        return
    data = await _dump(engine) if engine.used() else None
    before = settings(engine.root).get("core")
    await engine.stop()
    save_settings(engine.root, core=core)
    try:
        if data is not None:
            await _load(Engine(engine.root), data)
    except BaseException:
        await Engine(engine.root).stop()
        save_settings(engine.root, core=before)
        raise
