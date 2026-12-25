"""Colleo's own browser: started without a window, shown when the user wants.

The app's setup command and the brain are two processes, so what runs is kept
in a small file, and starting and stopping happen under one lock.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import signal
import subprocess
import sys
import time
import urllib.request
import uuid
from contextlib import contextmanager, suppress
from pathlib import Path

from .. import channel
from . import WEBKIT, core, home, linux, port, save_settings, settings, windows
from .install import ENGINE, KIT, program, webkit_program

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None

HIDDEN, SHOWN, SIGN_IN, IMPORT = "hidden", "shown", "sign-in", "import"
PRIVATE = (SIGN_IN, IMPORT)  # the user alone: no helper can see or steer it
QUIET = {"DO_NOT_TRACK": "1", "ARDIA_TELEMETRY": "0"}
START_S = 30  # the first start of Ardia sets up its folder
BUSY_S = 15


class EngineBusy(RuntimeError):
    pass


class Engine:
    def __init__(self, root: Path | None = None, only: str | None = None):
        self.root = root or home()
        self.only = only  # this engine, whatever the settings say

    @property
    def core(self) -> str:
        return self.only or core(self.root)

    @property
    def data(self) -> Path:
        """Everything the Ardia of Colleo keeps."""
        return self.root / "ardia"

    @property
    def _file(self) -> Path:
        return self.root / ("running-webkit.json" if self.core == WEBKIT else "running.json")

    def used(self) -> bool:
        """Whether this engine can hold sign-ins at all."""
        if self.core == WEBKIT:
            return bool(settings(self.root).get("store"))
        return self.data.is_dir()

    # ------------------------------------------------------------ what runs
    def _state(self) -> dict:
        try:
            value = json.loads(self._file.read_text(encoding="utf-8"))
            return value if isinstance(value, dict) else {}
        except (OSError, ValueError):
            return {}

    def running(self) -> dict | None:
        """{"pid", "how"} of the browser when it is alive and really ours."""
        s = self._state()
        pid = s.get("pid")
        if not isinstance(pid, int):
            return None
        if sys.platform == "win32":  # a number is used again: the same program, started at the same moment
            return s if s.get("born") and s["born"] == windows.born(pid, webkit_program()) else None
        out = subprocess.run(
            ["/bin/ps", "-ww", "-o", "command=", "-p", str(pid)], capture_output=True, text=True
        ).stdout
        # "profile" was the folder of the plain Chromium before Ardia.
        ours = [f"{self.root} "] if s.get("core") == WEBKIT else [str(self.data), str(self.root / "profile")]
        return s if any(x in out for x in ours) else None

    @contextmanager
    def _lock(self):
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        with (self.root / "engine.lock").open("w") as f:
            if fcntl is None:
                with windows.locked(f):
                    yield
                return
            fcntl.flock(f, fcntl.LOCK_EX)
            yield

    def address(self) -> str | None:
        """The browser's own socket when it answers, else None."""
        if self.core == WEBKIT:
            path = self.root / "webkit.sock"
            return str(path) if channel.answers(path) else None
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port(self.root)}/json/version", timeout=1) as r:
                return json.loads(r.read())["webSocketDebuggerUrl"]
        except (OSError, ValueError, KeyError):
            return None

    def _answers(self) -> bool:
        """A browser that has much to do can take seconds to answer. It is not
        gone: to start it again would lose every page that is open in it."""
        end = time.monotonic() + BUSY_S
        while self.running() is not None:
            if self.address():
                return True
            if time.monotonic() > end:
                return False
            time.sleep(0.2)
        return False

    def _holds_port(self, pid: int) -> bool:
        """Another program could sit on that port and play the browser."""
        if sys.platform == "linux":
            return linux.listens(pid, port(self.root))
        p = f"-iTCP:{port(self.root)}"
        out = subprocess.run(
            ["/usr/sbin/lsof", "-nP", "-a", "-p", str(pid), p, "-sTCP:LISTEN", "-t"], capture_output=True
        )
        return out.stdout.strip() == str(pid).encode()

    # --------------------------------------------------------- start and stop
    def _start(self, how: str, urls: list[str]) -> None:
        if self.core == WEBKIT:
            return self._run(how, self._webkit(how, urls), {}, lambda _: self.address() is not None)
        exe, p = program(ENGINE, self.root), port(self.root)
        if exe is None or not exe.is_file() or p is None:
            raise EngineBusy("Colleo's browser is not installed.")
        self._prepare()
        # A folder of its own also gives it its own key store: nothing is
        # shared with an Ardia the user has. The control socket stays closed;
        # Colleo's framework uses the port, which only this Mac can reach.
        first = linux.launch(exe, how == HIDDEN) if sys.platform == "linux" else [str(exe)]
        argv = [*first, "--data-dir", str(self.data), "--no-ipc"]
        if how != IMPORT:  # Ardia's first steps offer the import
            argv.append("--no-onboarding")
        if how not in PRIVATE:  # nobody can steer it while the user types a password
            # On Linux Chromium itself reads this, and only in one word.
            argv += [f"--remote-debugging-port={p}"] if sys.platform == "linux" else ["--remote-debugging-port", str(p)]
        if sys.platform == "linux":  # the same key with and without a window, and no question from the keyring
            argv.append("--password-store=basic")
        for u in urls:
            argv += ["--open-url", u]
        ready = lambda pid: self.address() and self._holds_port(pid)  # noqa: E731
        # Without a window: below the desktop, not in the Dock, never in front.
        self._run(how, argv, QUIET | ({"ARDIA_BACKGROUND": "1"} if how == HIDDEN else {}), ready)
        if how not in PRIVATE:
            self._session(put=True)

    def _prepare(self) -> None:
        """Ardia's folder, with what websites kept in the plain Chromium that
        was Colleo's browser before. Its cookies come as in _session: Ardia
        could not open that file (see install._cookies_of_before)."""
        if self.data.is_dir():
            return
        part, old = self.root / "ardia.part", self.root / "profile" / "Default"
        shutil.rmtree(part, ignore_errors=True)
        (part / "config").mkdir(mode=0o700, parents=True)
        part.chmod(0o700)
        for name in ("Local Storage", "LocalStorage", "LocalStorage-wal", "IndexedDB"):
            if (old / name).exists():
                (part / "Chromium" / "Default").mkdir(mode=0o700, parents=True, exist_ok=True)
                copy = shutil.copytree if (old / name).is_dir() else shutil.copyfile
                copy(old / name, part / "Chromium" / "Default" / name)
        # Tabs of an import wait until someone looks at them.
        (part / "config" / "config.json").write_text(
            json.dumps({"settings": {"restoreTabsUnloaded": True}}), encoding="utf-8"
        )
        os.replace(part, self.data)
        shutil.rmtree(self.root / "profile", ignore_errors=True)

    def _webkit(self, how: str, urls: list[str]) -> list[str]:
        exe = webkit_program()
        if exe is None:
            raise EngineBusy("Colleo's WebKit browser is not part of this Colleo.")
        store = settings(self.root).get("store")
        if not store:
            store = str(uuid.uuid4()).upper()
            save_settings(self.root, store=store)
        (self.root / "webkit.sock").unlink(missing_ok=True)
        own = ["--light-browser"] if windows.ONE else []  # there it is Colleo itself, started another way
        return [str(exe), *own, "--folder", str(self.root), "--store", store, "--how", how, *urls]

    def forget_webkit(self) -> None:
        """WebKit keeps its files in the user's Library, under a number."""
        store, exe = settings(self.root).get("store"), webkit_program()
        if sys.platform == "linux" or windows.ONE:  # there they are beside the rest
            shutil.rmtree(self.root / "webkit", ignore_errors=True)
        elif store and exe:
            subprocess.run(
                [str(exe), "--forget", "--store", store], stdin=subprocess.DEVNULL, capture_output=True, timeout=30
            )
        for name in ("webkit-session.json", "origins.json"):
            (self.root / name).unlink(missing_ok=True)
        if store:
            save_settings(self.root, store=None)

    def _session(self, put: bool) -> None:
        """Chromium drops sign-ins "until the browser closes" when it closes.
        It closes often here, to save memory, so they are put back."""
        from . import bridge

        file = self.root / bridge.SESSION

        async def go():
            async with bridge.Protocol(self) as p:
                if put:
                    await bridge._chromium_put(p, json.loads(file.read_text(encoding="utf-8")))
                    return
                left = [c for c in await bridge._chromium_cookies(p) if "expires" not in c]
                file.unlink(missing_ok=True)
                if left:
                    file.touch(mode=0o600)
                    file.write_text(json.dumps(left), encoding="utf-8")

        if put and not file.is_file():
            return
        with suppress(OSError, ValueError, KeyError, TimeoutError):  # never a reason not to start or stop
            asyncio.run(go())

    def _run(self, how: str, argv: list[str], more: dict, ready) -> None:
        env = {
            k: v for k, v in os.environ.items() if k in ("HOME", "USER", "LOGNAME", "TMPDIR", "LANG", "PATH", "DISPLAY")
        } | more
        if windows.ONE:
            env |= windows.environment()
        screen = None
        if sys.platform == "linux":
            env |= linux.session()
            # Chromium has a window nobody may see, so it is on a screen of its own. WebKit needs none.
            screened = self.core == WEBKIT and (env.get("DISPLAY") or env.get("WAYLAND_DISPLAY"))
            if how == HIDDEN and not screened:
                screen = linux.Screen(self.root)
                env = {k: v for k, v in env.items() if k not in linux.SESSION} | screen.env
        end = time.monotonic() + START_S
        if how != HIDDEN and self.core != WEBKIT and sys.platform == "darwin":
            pid, ended = self._open(argv, more, end), lambda: self.running() is None
        else:
            with (self.root / "engine.log").open("w") as log:
                given = {
                    "stdin": subprocess.DEVNULL,
                    "stdout": log,
                    "stderr": log,
                    "env": env,
                    "start_new_session": True,
                }
                # On Windows what starts it ends with all it started, and this goes on.
                apart = getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0)
                try:
                    proc = subprocess.Popen(argv, creationflags=apart, **given)
                except PermissionError:
                    if not apart:
                        raise
                    proc = subprocess.Popen(argv, **given)
            pid, ended = proc.pid, lambda: proc.poll() is not None
        on = {"screen": screen.proc.pid} if screen is not None else {}
        if sys.platform == "win32":
            on["born"] = windows.born(pid, webkit_program())
        self._file.write_text(json.dumps({"pid": pid, "how": how, "core": self.core} | on), encoding="utf-8")
        while how not in PRIVATE and not ready(pid):
            if ended() or time.monotonic() > end:
                self._stop()
                if screen is not None:
                    screen.end()
                raise EngineBusy("Colleo's browser did not start. Remove and install it again in Settings.")
            time.sleep(0.1)

    def _open(self, argv: list[str], env: dict, end: float) -> int:
        """A window for the user is opened as macOS opens any app. What it then
        asks for (to read Safari's data, say) is Ardia's to have, not Colleo's."""
        app = next(p for p in Path(argv[0]).parents if p.suffix == ".app")
        more = [x for k, v in env.items() for x in ("--env", f"{k}={v}")]
        subprocess.run(["/usr/bin/open", "-n", "-a", str(app), *more, "--args", *argv[1:]], check=True, timeout=20)
        mine = f"{argv[0]} --data-dir {self.data} "
        while time.monotonic() < end:
            out = subprocess.run(["/bin/ps", "-axww", "-o", "pid=,command="], capture_output=True, text=True).stdout
            for line in out.splitlines():
                pid, _, command = line.strip().partition(" ")
                if command.strip().startswith(mine):
                    return int(pid)
            time.sleep(0.2)
        raise EngineBusy("Colleo's browser did not start. Remove and install it again in Settings.")

    def _stop(self) -> None:
        if self.core != WEBKIT:
            self._let_go()  # first: it forgets its record once the browser is gone
        s = self.running()
        if s is not None:
            pid = s["pid"]
            if s.get("how") not in PRIVATE and s.get("core") != WEBKIT and self.core != WEBKIT:
                self._session(put=False)
            kill = getattr(signal, "SIGKILL", signal.SIGTERM)
            for sig, wait in ((signal.SIGTERM, 6), (kill, 2)):  # the first one saves the sign-ins
                try:
                    if sys.platform == "win32" and wait == 6:  # there no signal asks a program to end
                        asyncio.run(self.ask(limit=5, leave=True))
                    else:
                        os.kill(pid, sig)
                except ProcessLookupError:
                    break
                except (OSError, ValueError, TimeoutError, EngineBusy):
                    if sys.platform != "win32":
                        raise
                    continue  # it does not answer, so it is ended
                end = time.monotonic() + wait
                while time.monotonic() < end and self.running() is not None:
                    if sys.platform != "win32":
                        with suppress(ChildProcessError):
                            os.waitpid(pid, os.WNOHANG)
                    time.sleep(0.05)
                if self.running() is None:
                    break
        if (screen := self._state().get("screen")) and sys.platform == "linux":
            linux.end_screen(screen, self.root)  # not every Xvfb ends by itself
        self._file.unlink(missing_ok=True)

    def _let_go(self) -> None:
        """The framework keeps a process per helper that holds the connection.
        One that outlives its browser never finds the next one, and every
        step would fail. Only Colleo's own are here: a user's Ardia has its
        records in another folder."""
        mine = f"{program(KIT, self.root)} daemon"
        for f in (self.root / "data" / "Browse").glob("*.json"):
            try:
                pid = json.loads(f.read_text(encoding="utf-8")).get("pid")
            except (OSError, ValueError, AttributeError):
                continue
            if not isinstance(pid, int):
                continue
            for sig in (signal.SIGTERM, getattr(signal, "SIGKILL", signal.SIGTERM)):
                if not self._is(pid, mine):
                    break
                with suppress(ProcessLookupError):
                    os.kill(pid, sig)
                end = time.monotonic() + 1
                while time.monotonic() < end and self._is(pid, mine):
                    time.sleep(0.03)

    @staticmethod
    def _is(pid: int, command: str) -> bool:
        ps = ["/bin/ps", "-ww", "-o", "command=", "-p", str(pid)]
        return subprocess.run(ps, capture_output=True, text=True).stdout.startswith(command)

    def ensure_now(self) -> int | None:
        """The port of a browser that answers, started when needed (WebKit has none)."""
        with self._lock():
            s = self.running()
            if s and s.get("how") in PRIVATE:
                raise EngineBusy(
                    "The user is signing in to websites in this browser now. Go on without it, or try later."
                )
            if not s or s.get("core", self.core) != self.core or not self._answers():
                self._stop()
                self._start(HIDDEN, [])
            return port(self.root)

    def open_now(self, how: str, urls: list[str] | None = None) -> None:
        """The browser again, in another way (a window, or a sign-in window)."""
        with self._lock():
            self._stop()
            self._start(how, urls or [])

    def stop_now(self) -> None:
        with self._lock():
            self._stop()

    def close_hidden(self) -> None:
        """Colleo ends, or starts after a crash: no browser stays behind that
        nobody sees. A window the user has open is theirs to close."""
        if (self.running() or {}).get("how") == HIDDEN:
            self.stop_now()

    async def ensure(self) -> int:
        return await asyncio.to_thread(self.ensure_now)

    async def stop(self) -> None:
        await asyncio.to_thread(self.stop_now)

    async def channel(self):
        return await channel.connect(self.root / "webkit.sock", limit=1 << 27)

    async def ask(self, limit: float = 60, **request) -> dict:
        """One request to the WebKit browser, and its answer."""
        reader, writer = await self.channel()
        try:
            writer.write(json.dumps(request).encode() + b"\n")
            async with asyncio.timeout(limit):
                await writer.drain()
                line = await reader.readline()
        finally:
            writer.close()
        reply = json.loads(line or b"{}")
        if not reply.get("success"):
            raise EngineBusy(str(reply.get("error") or "Colleo's browser gave no answer."))
        return reply
