"""Download, check and remove what sandboxes need: Colleo's engine program and
a Linux kernel. Linux itself comes with the first room, from the makers of
the image."""

from __future__ import annotations

import json
import os
import platform
import shutil
import sys
import tarfile
import tempfile
from collections.abc import Callable
from pathlib import Path

from . import home, podman, wsl

FREE_GB = 6
ENGINE, KERNEL = "engine", "kernel"
FIRST_IMAGE = 30_000_000  # bytes, about: on Linux nothing else is fetched


class InstallError(RuntimeError):
    pass


def pins() -> dict:
    return json.loads(Path(__file__).with_name("pins.json").read_text(encoding="utf-8"))


def why_not() -> str:
    """Why this computer cannot run rooms, or ""."""
    if sys.platform == "linux":
        return podman.why_not()
    if sys.platform == "win32":
        return wsl.why_not()
    if sys.platform != "darwin" or platform.machine() != "arm64":
        return "Sandboxes need a Mac with Apple silicon."
    if int(platform.mac_ver()[0].partition(".")[0] or 0) < 26:
        return "Sandboxes need macOS 26 or later."
    if not pins()[ENGINE].get("url"):
        return "Sandboxes are not ready to install yet."
    return ""


def folder(part: str, root: Path | None = None) -> Path:
    return (root or home()) / f"{part}-{pins()[part]['version']}"


def files(root: Path | None = None) -> dict | None:
    """Where the parts are, or None when one is missing."""
    if sys.platform == "linux":
        return podman.files(root or home())
    if sys.platform == "win32":
        return wsl.files(root or home())
    p = pins()
    engine = Path(os.environ["COLLEO_ROOM_ENGINE"]) if "COLLEO_ROOM_ENGINE" in os.environ else folder(ENGINE, root)
    kernel = Path(os.environ["COLLEO_ROOM_KERNEL"]) if "COLLEO_ROOM_KERNEL" in os.environ else folder(KERNEL, root)
    found = {"program": engine / "colleo-room", "door": engine / "colleo-door", "kernel": kernel / "vmlinux"}
    if sys.platform != "darwin" or not all(f.is_file() for f in found.values()):
        return None
    return {k: str(v) for k, v in found.items()} | {"vminit": p["vminit"]}


def to_download(root: Path | None = None) -> int:
    if sys.platform == "linux":
        return 0 if podman.files(root or home()) else FIRST_IMAGE
    if sys.platform == "win32":
        return 0 if wsl.files(root or home()) else wsl.pin(pins())["size"] + wsl.APT_SIZE + FIRST_IMAGE
    return sum(pins()[p]["size"] for p in (ENGINE, KERNEL) if not folder(p, root).is_dir())


def install(progress: Callable[[float], None] = lambda _: None, root: Path | None = None) -> None:
    from ..browser.install import InstallError as Stopped
    from ..browser.install import _fetch

    if why := why_not():
        raise InstallError(why)
    root = root or home()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    root.chmod(0o700)
    if shutil.disk_usage(root).free < FREE_GB << 30:
        raise InstallError(f"Sandboxes need {FREE_GB} GB of free disk space.")
    if sys.platform in ("linux", "win32"):
        from .store import IMAGE

        try:
            if sys.platform == "win32":
                return wsl.install(root, IMAGE, pins(), _fetch, progress)
            return podman.install(root, IMAGE, progress)
        except Stopped as exc:
            raise InstallError(str(exc)) from exc
        except OSError as exc:
            raise InstallError(str(exc)) from exc
    todo = [p for p in (ENGINE, KERNEL) if not folder(p, root).is_dir()]
    total, got = sum(pins()[p]["size"] for p in todo) or 1, 0

    def step(n: int) -> None:
        nonlocal got
        got += n
        progress(min(0.97, got / total * 0.97))

    for part in todo:
        p = pins()[part]
        with tempfile.TemporaryDirectory(prefix=".part-", dir=root) as tmp:
            file, out = Path(tmp) / "download", Path(tmp) / "out"
            out.mkdir()
            try:
                _fetch(p["url"], p["sha256"], file, step)
            except Stopped as exc:
                raise InstallError(str(exc)) from exc
            _take(file, p["files"], out)
            for old in root.glob(f"{part}-*"):
                shutil.rmtree(old, ignore_errors=True)
            os.replace(out, folder(part, root))
    progress(1.0)


def _take(file: Path, wanted: dict[str, str], out: Path) -> None:
    """Only the named files leave the archive, under names of ours."""
    left = dict(wanted)
    with tarfile.open(file, "r|*") as t:  # read once from front to back: the kernel's is large
        for m in t:
            name = left.pop(m.name.removeprefix("./"), None)
            if name is None or not m.isfile():
                continue
            with (out / name).open("wb") as f:
                shutil.copyfileobj(t.extractfile(m), f)
            (out / name).chmod(0o755)
            if not left:
                return
    raise InstallError("The download does not hold what it should. Nothing was installed.")


def remove(root: Path | None = None) -> None:
    """The programs and the images. The rooms themselves stay until the user deletes them."""
    root = root or home()
    if sys.platform == "linux":
        return podman.remove(root)
    if sys.platform == "win32":
        return wsl.remove(root)
    for part in (ENGINE, KERNEL):
        for old in root.glob(f"{part}-*"):
            shutil.rmtree(old, ignore_errors=True)
    shutil.rmtree(root / "images", ignore_errors=True)
