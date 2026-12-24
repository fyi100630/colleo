"""Files colleagues and the user put on a project's board.

A colleague names a file in their own copy. It is copied into Colleo's data
folder, so the board outlives the copy, and it is opened once and checked on
the open file: a link that leads out of the copy never reaches the board.
"""

from __future__ import annotations

import os
import re
import shutil
import sys
import uuid
from pathlib import Path

from .store import TeamError

KINDS = {
    **dict.fromkeys(("png", "jpg", "jpeg", "gif", "webp", "heic"), "image"),
    **dict.fromkeys(("mp4", "mov", "m4v"), "video"),
    "pdf": "pdf",
}
LIMIT = {"image": 30 << 20, "pdf": 60 << 20, "video": 500 << 20}
MAX_SLIDES = 30


def kind_of(name: str) -> str:
    kind = KINDS.get(Path(name).suffix.lower().lstrip("."))
    if kind is None:
        raise TeamError("the board shows pictures (png, jpg, gif, webp, heic), videos (mp4, mov) and PDF files")
    return kind


def _real(fd: int, path: Path) -> Path:
    if sys.platform == "darwin":
        import fcntl

        return Path(os.fsdecode(fcntl.fcntl(fd, fcntl.F_GETPATH, bytes(1024)).split(b"\0", 1)[0]))
    return Path(os.path.realpath(path))


def keep(path: str | Path, to: Path, inside: tuple[Path, ...] | None = None) -> tuple[str, str]:
    """Copy a file onto the board: its kind and new place. `inside`: the only
    folders it may really lie in."""
    path = Path(path)
    if inside and not path.is_absolute():
        path = inside[0] / path
    kind = kind_of(path.name)
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
    except OSError:
        raise TeamError(f"there is no file {path.name}") from None
    with os.fdopen(fd, "rb") as src:
        info = os.fstat(fd)
        real = _real(fd, path)
        if inside and not any(real.is_relative_to(os.path.realpath(d)) for d in inside):
            raise TeamError("only files in your own copy can go on the board")
        if not os.path.isfile(real) or info.st_nlink > 1 and inside:
            raise TeamError(f"{path.name} is not a plain file")
        if info.st_size > LIMIT[kind]:
            raise TeamError(f"{path.name} is too large for the board ({LIMIT[kind] >> 20} MB at most)")
        to.mkdir(mode=0o700, parents=True, exist_ok=True)
        dest = to / (uuid.uuid4().hex + path.suffix.lower())
        with dest.open("wb") as out:
            shutil.copyfileobj(src, out, 1 << 20)
    return kind, str(dest)


def link(value) -> str:
    """A web address, or nothing."""
    value = str(value or "").strip()
    if not value:
        return ""
    if len(value) > 1000 or not value.isprintable() or not re.fullmatch(r"https?://[^\s/]\S*", value, re.I):
        raise TeamError("a link starts with http:// or https://")
    return value


def slides(value, picture) -> list[dict]:
    """The slides of a presentation; picture(file) keeps an image."""
    out = []
    for s in value if isinstance(value, list) else []:
        if not isinstance(s, dict):
            continue
        text = lambda k, n: str(s.get(k) or "").strip()[:n]  # noqa: B023, E731
        points = (
            [str(p).strip()[:220] for p in s.get("points") or [] if str(p).strip()][:7]
            if isinstance(s.get("points"), list)
            else []
        )
        one = {
            "title": text("title", 120),
            "points": points,
            "text": text("text", 700),
            "say": text("say", 900),
            "image": picture(s["image"]) if s.get("image") else "",
        }
        if one["title"] or points or one["text"] or one["image"]:
            out.append(one)
    if not out:
        raise TeamError("a presentation needs at least one slide with a title, points, text or an image")
    return out[:MAX_SLIDES]
