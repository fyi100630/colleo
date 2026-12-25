"""The colleague's lock on Windows. The client keeps it (clients/windows/src/
win/lock.rs says how); here is what it is about on this computer, and the
proof that it holds before anybody works in it.
"""

from __future__ import annotations

import functools
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

# What only Windows keeps, below the home folder.
STATE = ("AppData/Local/npm-cache",)
SECRET = (
    "_netrc", "AppData/Roaming/gnupg", "AppData/Roaming/GitHub CLI", "AppData/Roaming/Colleo", "AppData/Local/Colleo",
)  # fmt: skip
MAKE = (".cache", "AppData/Local/npm-cache")  # caches a build needs, made when missing
PROBE_S = 60


def client() -> Path | None:
    """The program that comes with Colleo, beside the brain's own Python."""
    said = os.environ.get("COLLEO_APPRUN", "")
    for p in (Path(said) if said else None, Path(sys.prefix).parents[1] / "bin" / "colleo-windows.exe"):
        if p is not None and p.is_absolute() and p.suffix.lower() == ".exe" and p.is_file():
            return p
    return None


def _inside(path: Path, top: Path) -> bool:
    return path == top or path.is_relative_to(top)


def _pins(home: Path, files: tuple[str, ...], dirs: tuple[str, ...]) -> list[Path]:
    """What steers later runs. What is missing could be made by a colleague,
    so an empty one is made here first."""
    from .lock import LockUnavailable

    out = []
    for name in (*dirs, *files):
        top, path = home / name.split("/")[0], home / name
        if not top.is_dir():
            continue
        if os.path.normcase(os.path.realpath(path)) != os.path.normcase(
            os.path.realpath(top) + str(path)[len(str(top)) :]
        ):
            raise LockUnavailable(
                f"~/{name} is a link. Colleagues need the real file there, so none of them can replace it"
            )
        if name in dirs:
            path.mkdir(parents=True, exist_ok=True)
        elif not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("{}\n" if path.suffix == ".json" else "", encoding="utf-8")
        out.append(path)
    return out


def plan(
    copy: Path,
    tmp: Path,
    socket: Path | None,
    home: Path,
    state: tuple[str, ...],
    steering: tuple[tuple[str, ...], tuple[str, ...]],
    secret: tuple[str, ...],
    tools: str | None = None,
) -> dict:
    """What clients/windows/src/locked.rs reads."""
    real = lambda p: str(Path(os.path.realpath(p)))  # noqa: E731
    if tools is None:
        for name in MAKE:
            (home / name).mkdir(parents=True, exist_ok=True)
    kept = _pins(home, *steering)
    write = [copy, tmp, *(p for n in (*state, *STATE, ".claude.json") if (p := home / n).exists())]
    out = {
        "write": [real(p) for p in write],
        "keep": [real(p) for p in kept],
        "secret": [real(p) for n in (*secret, *SECRET) if (p := home / n).exists()],
    }
    if tools is not None:
        exe = Path(os.path.realpath(tools))
        out["chore"] = True
        out["programs"] = [str(exe), real(sys.executable), real(getattr(sys, "_base_executable", sys.executable))]
        share = home / ".local/share/claude"
        out["read"] = [str(exe), *([real(share)] if share.is_dir() else [])]
        ours = {Path(os.path.realpath(p)) for p in (sys.prefix, sys.base_prefix, Path(__file__).parents[1])}
        out["read"] += [str(p) for p in sorted(ours) if _inside(p, home)]
    if socket is not None:
        out.setdefault("read", []).append(real(socket))
    return out


def workshop() -> Path:
    """Where the copies of colleagues lie. Not below `~/.colleo`, as elsewhere:
    that folder is marked so that nothing in the lock can look into it, and
    what lies in a marked folder is marked too."""
    return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local") / "ColleoWork"


_trying = threading.Lock()
_said: list[str] = []  # all that the last try said, for `report`


def missing() -> str:
    """Why this computer cannot lock a colleague in, or ""."""
    with _trying:
        return _missing()


def report() -> str:
    """The same with everything that helps to find out why."""
    why = missing()
    return "\n".join([why or "lock OK", *_said])


@functools.cache
def _missing() -> str:
    """It is tried, from the inside, once per run of Colleo: what must be
    closed is closed, or nobody starts."""
    _said.clear()
    exe = client()
    if exe is None:
        return "colleagues need the installed Colleo: this one has no colleo-windows.exe"
    base, hidden = workshop() / "lock", Path.home() / ".colleo"
    secret = hidden / "lock-secret"
    shutil.rmtree(base, ignore_errors=True)
    try:
        steer = base / "state" / "tool"
        for p in (base / "work", base / "tmp", steer, hidden):
            p.mkdir(parents=True, exist_ok=True)
        (steer / "settings.json").write_text("{}\n", encoding="utf-8")
        secret.write_text("secret", encoding="utf-8")
        with tempfile.TemporaryDirectory(prefix="colleo-") as other:
            users = Path(other) / "file.txt"
            users.write_text("yours", encoding="utf-8")
            for chore in (False, True):
                about = {
                    "write": [str(base / "work"), str(base / "tmp"), str(base / "state")],
                    "keep": [str(steer / "settings.json")],
                    "secret": [str(hidden)],
                    "chore": chore,
                    "programs": [str(exe)],
                }
                tries = [str(base / "work"), str(steer / "settings.json"), str(secret), str(Path.home())]
                argv = [str(exe), "locked", json.dumps(about), "--", str(exe), "lock-probe", *tries, str(os.getpid())]
                r = _run([*argv, *([str(users)] if chore else [])])
                if r.returncode:
                    why = (r.stdout.strip() or r.stderr.strip() or f"code {r.returncode}").splitlines()
                    seen = [str(base), str(base / "work"), str(steer), str(steer / "settings.json"), str(hidden)]
                    _said.extend([f"for a {'chore' if chore else 'colleague'}, code {r.returncode}:", *why])
                    _said.extend((r.stderr.strip() if r.stdout.strip() else "").splitlines())
                    _said.extend(_run([str(exe), "lock-state", *seen]).stdout.splitlines())
                    return f"the lock around colleagues does not hold on this computer: {'; '.join(why)[:600]}"
    except (OSError, subprocess.SubprocessError) as exc:
        return f"the lock around colleagues could not be tried: {type(exc).__name__}: {exc}"[:600]
    finally:
        shutil.rmtree(base, ignore_errors=True)
        secret.unlink(missing_ok=True)
    return ""


def _run(argv: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        argv, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=PROBE_S
    )  # fmt: skip


def argv(command: list[str], *about, tools: str | None = None) -> list[str]:
    from .lock import LockUnavailable

    if why := missing():
        raise LockUnavailable(why)
    return [str(client()), "locked", json.dumps(plan(*about, tools=tools)), "--", *command]


# Windows PowerShell is on every Windows. A command there says how it went in
# two ways: the code of a program, and whether the last step of its own worked.
_ENDS = "\n$ok = $?; if ($null -ne $LASTEXITCODE) { exit $LASTEXITCODE }; exit [int](-not $ok)"


def shell(command: str, own_settings: bool = False) -> list[str]:
    root = os.environ.get("SystemRoot") or r"C:\Windows"
    exe = os.path.join(root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    bare = [] if own_settings else ["-NoProfile"]
    return [exe, *bare, "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", command + _ENDS]


if __name__ == "__main__":  # python -I -m colleo.team.lock_windows
    print(report())
    sys.exit(bool(missing()))
