"""The browser plugin: optional, installed by the user, driven in the background.

Two parts are downloaded to ~/.colleo/browser when the user installs it: the
official, unmodified Ardia (GPL-3.0), and Colleo's build of Ardia's agent
control framework (Apache-2.0, see browser/NOTICE in the repository). They are
separate programs that Colleo starts; no code of theirs is part of Colleo.
This Ardia runs without a window and with a folder of its own, apart from an
Ardia the user may have. Instead of it the user can pick their own Ardia.

Colleo's own browser has two engines: the Chromium of Ardia, and the WebKit
that is already in macOS, run by a small program inside Colleo.app
(app/Sources/colleo-webkit), because Ardia's control does not reach its own
WebKit tabs. A helper picks the engine for its task, unless the user fixed
one; bridge.py carries the sign-ins over.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from . import windows

OWN, ARDIA, OFF = "own", "ardia", "off"
CHROMIUM, WEBKIT = "chromium", "webkit"


def home() -> Path:
    return Path(os.environ.get("COLLEO_BROWSER_HOME") or Path.home() / ".colleo" / "browser")


def settings(root: Path | None = None) -> dict:
    try:
        value = json.loads(((root or home()) / "settings.json").read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def save_settings(root: Path | None = None, **change) -> dict:
    root = root or home()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    value = settings(root) | change
    part = root / "settings.json.part"
    part.write_text(json.dumps(value), encoding="utf-8")
    os.replace(part, root / "settings.json")
    return value


def port(root: Path | None = None) -> int | None:
    """Where Colleo's own browser listens. Fixed at install, so that the lock
    of a colleague can name it: past the gate nobody may steer the browser."""
    value = settings(root).get("port")
    return value if isinstance(value, int) and 1024 < value < 65536 else None


def core(root: Path | None = None) -> str:
    """The engine of Colleo's own browser a helper starts in."""
    if windows.ONE:
        return WEBKIT
    return WEBKIT if settings(root).get("core") == WEBKIT else CHROMIUM


def picks(root: Path | None = None) -> bool:
    """Whether helpers may change the engine themselves: both are there, and
    the user did not fix one."""
    from .install import ready, webkit_program

    if settings(root).get("fixed") or core(root) == WEBKIT:
        return False
    return webkit_program() is not None and ready(root=root)


def chosen(root: Path | None = None) -> str:
    """Which browser helpers use now: OWN, ARDIA or OFF."""
    from .install import ready, webkit_program

    which = settings(root).get("use", OWN)
    if which == OWN and core(root) == WEBKIT:
        if windows.ONE and not settings(root).get("installed"):
            return OFF  # nobody asked for it yet
        return OWN if webkit_program() else OFF
    if which == OFF or not ready(kit_only=which == ARDIA, root=root):
        return OFF
    return which if which in (OWN, ARDIA) else OFF
