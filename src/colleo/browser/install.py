"""Download, check and remove the two parts of the browser plugin."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path

from . import CHROMIUM, OWN, WEBKIT, home, save_settings, settings, windows

KIT, ENGINE = "kit", "engine"
TRIES, PAUSE_S = 6, 1.0  # of a download that brings nothing more
FREE_MB = 1100  # both parts unpacked, and the downloads while they unpack


class InstallError(RuntimeError):
    pass


def machine() -> str:
    system = {"darwin": "mac", "linux": "linux"}.get(sys.platform, sys.platform)
    return f"{system}-{'arm64' if platform.machine().lower() in ('arm64', 'aarch64') else 'x64'}"


def pins() -> dict:
    return json.loads(Path(__file__).with_name("pins.json").read_text(encoding="utf-8"))


def pin(part: str) -> dict | None:
    return pins()[part]["files"].get(machine())


def packaged_kit() -> Path | None:
    """On Linux the control program comes with Colleo's package, not as a download."""
    if sys.platform != "linux":
        return None
    p = Path(os.environ.get("COLLEO_BROWSE_PROGRAM") or "/usr/lib/colleo/browse/bin/colleo-browse")
    return p if p.is_file() and os.access(p, os.X_OK) else None


def supported() -> bool:
    if windows.ONE:
        return webkit_program() is not None
    return (pin(KIT) is not None or packaged_kit() is not None) and pin(ENGINE) is not None


def folder(part: str, root: Path | None = None) -> Path:
    """The version is in the name: an update is a new folder, never a mix."""
    return (root or home()) / f"{part}-{pins()[part]['version']}"


def program(part: str, root: Path | None = None) -> Path | None:
    if part == KIT and (here := packaged_kit()) is not None:
        return here
    p = pin(part)
    return folder(part, root) / p["program"] if p else None


def webkit_program() -> Path | None:
    """Colleo's WebKit browser. It comes with the app, which says where."""
    p = Path(os.environ.get("COLLEO_WEBKIT") or "/nonexistent")
    return p if p.is_file() and os.access(p, os.X_OK) else None


def ready(kit_only: bool = False, root: Path | None = None) -> bool:
    parts = (KIT,) if kit_only else (KIT, ENGINE)
    return all((p := program(x, root)) is not None and p.is_file() for x in parts)


def outdated(root: Path | None = None) -> bool:
    """An older version is there, the one this Colleo wants is not."""
    root = root or home()
    return not ready(root=root) and any(root.glob(f"{ENGINE}-*"))


def _fetch(url: str, sha256: str, to: Path, step: Callable[[int], None]) -> None:
    """A connection that breaks is made again, and the download goes on where it
    was. It ends for good when TRIES in a row get no further."""
    import httpx

    digest, got, best, idle = hashlib.sha256(), 0, 0, 0
    with to.open("wb") as f:
        while True:
            headers = {"Accept-Encoding": "identity"} | ({"Range": f"bytes={got}-"} if got else {})
            try:
                with httpx.stream(
                    "GET", url, headers=headers, follow_redirects=True, timeout=httpx.Timeout(30, connect=15)
                ) as r:
                    r.raise_for_status()
                    if got and not r.headers.get("Content-Range", "").startswith(f"bytes {got}-"):
                        step(-got)  # this server only sends the whole file
                        digest, got = hashlib.sha256(), 0
                        f.seek(0)
                        f.truncate()
                    for block in r.iter_raw(1 << 16):
                        f.write(block)
                        digest.update(block)
                        got += len(block)
                        step(len(block))
                break
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code < 500:
                    raise InstallError(f"The download stopped ({type(exc).__name__}). Try again.") from exc
                error = exc
            except httpx.HTTPError as exc:
                error = exc
            idle, best = (0, got) if got > best else (idle + 1, best)
            if idle >= TRIES:
                raise InstallError(f"The download stopped ({type(error).__name__}). Try again.") from error
            time.sleep(min(PAUSE_S * 2**idle, 15))
    if digest.hexdigest() != sha256:
        raise InstallError("The download is damaged or was changed. Nothing was installed.")


def _unpack(file: Path, to: Path) -> None:
    to.mkdir()
    if file.suffix == ".zip":
        # The app holds links, which Python's zipfile writes out as files.
        tool = ["/usr/bin/ditto", "-x", "-k", str(file), str(to)]
        if sys.platform != "darwin":
            tool = ["unzip", "-q", str(file), "-d", str(to)]
        if subprocess.run(tool, stdin=subprocess.DEVNULL, capture_output=True).returncode != 0:
            raise InstallError("The browser could not be unpacked. Is the disk full?")
    else:
        with tarfile.open(file) as t:
            t.extractall(to, filter="data")


def _have() -> Path | None:
    """The Ardia the user has, when it is the very version Colleo wants: a copy
    of it needs no download and, on the same disk, no space."""
    app = Path(os.environ.get("COLLEO_ARDIA_APP") or "/Applications/Ardia.app")
    if sys.platform != "darwin" or not app.is_dir():
        return None
    try:
        import plistlib

        with (app / "Contents" / "Info.plist").open("rb") as f:
            if plistlib.load(f).get("CFBundleShortVersionString") != pins()[ENGINE]["version"]:
                return None
    except (OSError, ValueError):
        return None
    return app


def _genuine(app: Path) -> bool:
    """Signed by the makers of Ardia, and nothing in it changed since."""
    want = f'=anchor apple generic and certificate leaf[subject.OU] = "{pins()[ENGINE]["team"]}"'
    argv = ["/usr/bin/codesign", "--verify", "--deep", "--strict", "-R", want, str(app)]
    return subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True).returncode == 0


def _copy_have(root: Path) -> bool:
    app = _have()
    if app is None:
        return False
    with tempfile.TemporaryDirectory(prefix=".part-", dir=root) as tmp:
        out = Path(tmp) / "out"
        out.mkdir()
        argv = ["/bin/cp", "-Rc", str(app), str(out / "Ardia.app")]
        if subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True).returncode or not _genuine(
            out / "Ardia.app"
        ):
            return False
        shutil.rmtree(folder(ENGINE, root), ignore_errors=True)
        os.replace(out, folder(ENGINE, root))
    return True


def _cookies_of_before(root: Path) -> None:
    """The plain Chromium that was Colleo's browser gives its cookies away
    before it is removed. Without them the user only has to sign in again."""
    import asyncio

    from . import bridge
    from .engine import Engine

    old = next(iter(root.glob("engine-*/chrome-*/*.app/Contents/MacOS/*")), None)
    if old is None or not (root / "profile").is_dir() or (root / "ardia").exists():
        return
    Engine(root, CHROMIUM).stop_now()
    number = _free_port()
    argv = [str(old), f"--user-data-dir={root / 'profile'}", "--headless=new", "--use-mock-keychain", "--no-first-run"]
    proc = subprocess.Popen(
        [*argv, f"--remote-debugging-port={number}", "about:blank"],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )  # fmt: skip

    class Before:
        def address(self):
            for _ in range(100):
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{number}/json/version", timeout=1) as r:
                        return json.loads(r.read())["webSocketDebuggerUrl"]
                except (OSError, ValueError, KeyError):
                    time.sleep(0.1)

    async def read():
        async with bridge.Protocol(Before()) as p:
            return await bridge._chromium_cookies(p)

    file = root / bridge.SESSION
    with suppress(OSError, ValueError, KeyError, TimeoutError):
        cookies = asyncio.run(read())
        with suppress(OSError, ValueError):  # those that ended with the browser
            cookies = json.loads(file.read_text(encoding="utf-8")) + cookies
        file.touch(mode=0o600)
        file.write_text(json.dumps(cookies), encoding="utf-8")
    proc.terminate()
    with suppress(subprocess.TimeoutExpired):
        proc.wait(5)
        return
    proc.kill()


def to_download() -> int:
    """Bytes a first install would fetch."""
    if windows.ONE:
        return 0
    parts = [p for p in ((KIT,) if _have() else (KIT, ENGINE)) if p != KIT or packaged_kit() is None]
    return sum((pin(p) or {}).get("size", 0) for p in parts)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def install(progress: Callable[[float], None] = lambda _: None, kit_only: bool = False, root: Path | None = None):
    """Both parts, or only the framework for a user who picks their own Ardia."""
    root = root or home()
    if windows.ONE:  # it came with Colleo: only a folder of its own is made
        if webkit_program() is None or kit_only:
            raise InstallError("The browser is not available for this computer yet.")
        save_settings(root, installed=True, use=OWN)
        progress(1.0)
        return
    fresh = not kit_only and not (root / "data").exists()
    if program(KIT, root) is None or (pin(ENGINE) is None and not kit_only):
        raise InstallError("The browser is not available for this computer yet.")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    root.chmod(0o700)
    todo = [p for p in ((KIT,) if kit_only else (KIT, ENGINE)) if not program(p, root).is_file()]
    if ENGINE in todo and _copy_have(root):
        todo.remove(ENGINE)
    if todo and shutil.disk_usage(root).free < FREE_MB << 20:
        raise InstallError(f"The browser needs {FREE_MB} MB of free disk space.")
    total, got = sum(pin(p)["size"] for p in todo) or 1, 0

    def step(n: int) -> None:
        nonlocal got
        got += n
        progress(min(0.97, got / total * 0.97))

    for part in todo:
        p = pin(part)
        with tempfile.TemporaryDirectory(prefix=".part-", dir=root) as tmp:
            file = Path(tmp) / ("x.zip" if p["url"].endswith(".zip") else "x.tar.gz")
            local = os.environ.get(f"COLLEO_BROWSER_{part.upper()}")  # a file built here; the checksum still counts
            if local:
                shutil.copyfile(local, file)
                if hashlib.sha256(file.read_bytes()).hexdigest() != p["sha256"]:
                    raise InstallError(f"{local} is not the {part} this Colleo expects.")
                step(p["size"])
            else:
                _fetch(p["url"], p["sha256"], file, step)
            _unpack(file, Path(tmp) / "out")
            if not (Path(tmp) / "out" / p["program"]).is_file():
                raise InstallError("The download does not hold the browser.")
            if part == ENGINE and sys.platform == "darwin" and not _genuine(Path(tmp) / "out" / "Ardia.app"):
                raise InstallError("The download is damaged or was changed. Nothing was installed.")
            shutil.rmtree(folder(part, root), ignore_errors=True)
            os.replace(Path(tmp) / "out", folder(part, root))
    if not kit_only:
        _cookies_of_before(root)
    for part in (KIT, ENGINE):  # the versions before this one
        for old in root.glob(f"{part}-*"):
            if old != folder(part, root):
                shutil.rmtree(old, ignore_errors=True)
    if not settings(root).get("port"):
        save_settings(root, port=_free_port())
    if "use" not in settings(root) and not kit_only:
        save_settings(root, use=OWN)
    if fresh:
        _first_start(root)
    progress(1.0)


def _first_start(root: Path) -> None:
    """A new Ardia sets itself up at its first start and its first page, which
    takes several seconds. That belongs to the installation, not to the first
    website somebody asks for."""
    from .tool import Browser

    async def go() -> None:
        b = Browser(root, CHROMIUM)
        try:
            await b.command("first", "open", "about:blank")
        finally:
            await b.engine.stop()

    with suppress(Exception):  # it is only sooner: the first website does it as well
        asyncio.run(go())


def remove(root: Path | None = None) -> None:
    """Everything, the sign-ins included."""
    from .engine import Engine

    root = root or home()
    for core in (CHROMIUM, WEBKIT):
        Engine(root, core).stop_now()
    Engine(root, WEBKIT).forget_webkit()
    shutil.rmtree(root, ignore_errors=True)
    if root.exists():
        raise InstallError("Some files of the browser could not be removed.")
