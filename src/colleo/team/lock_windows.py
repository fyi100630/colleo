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


# What the tools make for themselves, beside what steers them. Nothing new can be
# made there inside the lock, so these are there before.
ROOMS = {
    ".claude": (
        "projects", "todos", "tasks", "plans", "sessions", "session-env", "shell-snapshots", "file-history", "statsig",
        "telemetry", "debug", "cache", "paste-cache", "image-cache", "backups",
    ),
    ".codex": ("sessions", "archived_sessions", "log", "tmp", "cache", "shell_snapshots"),
    ".gemini": ("tmp", "history"),
    ".gemini/antigravity-cli": ("conversations", "brain", "knowledge", "log", "cache", "tmp"),
}  # fmt: skip
# Beside them lie programs of the user's, and more that is loaded and run.
RUNS = {
    "bin", "local", "packages", "node_modules", "plugins", "extensions", "commands", "agents", "skills", "hooks", "rules",
    "mcp", "versions", "output-styles", "prompts", "policies",
}  # fmt: skip
PROGRAMS = {".exe", ".dll", ".cmd", ".bat", ".ps1", ".js", ".mjs", ".cjs", ".sh", ".py", ".toml", ".md"}


def _straight(path: Path, top: Path) -> bool:
    """No link between them: it could lead anywhere."""
    return os.path.normcase(os.path.realpath(path)) == os.path.normcase(
        os.path.realpath(top) + str(path)[len(str(top)) :]
    )


def split(
    home: Path, state: tuple[str, ...], steering: tuple[tuple[str, ...], tuple[str, ...]]
) -> tuple[list, list, list]:
    """(may be written, is kept, holds something that is kept) of the tools' folders.

    Who may write in a folder may on Windows also delete and move what is in it.
    So a folder that holds something that steers later runs is not writable
    itself: only what else is in it, one by one."""
    from .lock import LockUnavailable

    files, dirs = steering
    names = [home / n for n in (*dirs, *files)]
    write, keep, still = [], [], []

    def open_up(folder: Path) -> None:
        still.append(folder)
        for room in ROOMS.get(folder.relative_to(home).as_posix(), ()):
            (folder / room).mkdir(exist_ok=True)
        for p in sorted(folder.iterdir()):
            if p in names:
                if not _straight(p, home):
                    raise LockUnavailable(
                        f"~/{p.relative_to(home).as_posix()} is a link. Colleagues need the real file there, so none of "
                        "them can replace it"
                    )
                keep.append(p)
            elif not _straight(p, home):
                continue  # what it leads to is not the tools' own
            elif any(n.is_relative_to(p) for n in names):
                open_up(p)
            elif p.name.lower() in RUNS or (p.is_file() and p.suffix.lower() in PROGRAMS):
                keep.append(p)
            else:
                write.append(p)

    for name in state:
        top = home / name
        if not top.exists():
            continue
        if not _straight(top, home):
            raise LockUnavailable(f"~/{name} is a link. Colleagues need the real folder there")
        if any(n.is_relative_to(top) for n in names):
            open_up(top)
        else:
            write.append(top)
    return write, keep, still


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
    write, keep, still = split(home, (*state, *STATE, ".claude.json"), steering)
    out = {
        "write": [real(p) for p in (copy, tmp, *write)],
        "keep": [real(p) for p in keep],
        "still": [real(p) for p in still],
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
    """The same with everything that was tried, and what the folders said."""
    why = missing()
    return "\n".join([why or "lock OK", *_said])


def _about(base: Path, hidden: Path, file: Path, chore: bool, exe: Path) -> tuple[dict, dict]:
    """(the plan, what the probe is told): as for a real colleague, with a tool's folder of our own."""
    state, tool, data = base / "state", base / "state/tool", base / "state/data"
    base.mkdir(parents=True)
    desk = base
    # As Colleo and others make private folders, one in another: Windows then names the owner alone, on each.
    for name in ("desk", "of", "its", "own"):
        desk = desk / name
        desk.mkdir(mode=0o700)
    for p in (desk / "work", desk / "tmp", tool, data):
        p.mkdir(parents=True, exist_ok=True)
    kept, secret = tool / "settings.json", hidden / "lock-secret"
    kept.write_text("{}\n", encoding="utf-8")
    secret.write_text("secret", encoding="utf-8")
    file.write_text("yours", encoding="utf-8")
    plan = {
        "write": [str(desk / "work"), str(desk / "tmp"), str(data)], "keep": [str(kept)], "still": [str(state), str(tool)],
        "secret": [str(hidden)], "chore": chore, "programs": [str(exe)],
    }  # fmt: skip
    probe = {
        "work": desk / "work", "data": data, "kept": kept, "tool": tool, "state": state, "secret": secret, "file": file,
        "home": Path.home(),
    }  # fmt: skip
    return plan, {k: str(v) for k, v in probe.items()} | {"parent": os.getpid(), "chore": chore}


@functools.cache
def _missing() -> str:
    """It is tried, from the inside, once per run of Colleo: what must be
    closed is closed, or nobody starts. Everything is tried each time, so that
    one look at `report` says all."""
    _said.clear()
    exe = client()
    if exe is None:
        return "colleagues need the installed Colleo: this one has no colleo-windows.exe"
    base, hidden, wrong = workshop() / "lock", Path.home() / ".colleo", []
    shutil.rmtree(base, ignore_errors=True)
    try:
        hidden.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="colleo-") as other:
            for chore in (False, True):
                who = "a chore" if chore else "a colleague"
                plan, about = _about(base / who[2:], hidden, Path(other) / "file.txt", chore, exe)
                inside = [str(exe), "locked", json.dumps(plan), "--", str(exe)]
                folders = [about[k] for k in ("work", "data", "state", "tool", "kept", "secret", "home")]
                _said.append(f"--- the folders of {who}")
                _said.extend(_lines(_run([*inside, "lock-state", *folders]), errors=True))
                r = _run([*inside, "lock-probe", json.dumps(about)])
                lines = _lines(r, errors=True)
                _said.extend([f"--- {who}, code {r.returncode}", *lines])
                bad = [x.removeprefix("OPEN ").strip() for x in lines if x.startswith("OPEN ")]
                if r.returncode and not bad:
                    bad = lines[:3] or [f"code {r.returncode}"]
                elif not r.returncode and not any(x.startswith("ok ") for x in lines):
                    bad = ["it said nothing"]  # what did not run proves nothing
                wrong.extend(f"for {who}: {x}" for x in bad)
                if not chore:
                    wrong.extend(f"for {who}: {x}" for x in _starts_in(plan, Path(about["work"]), exe))
    except (OSError, subprocess.SubprocessError) as exc:
        return f"the lock around colleagues could not be tried: {type(exc).__name__}: {exc}"[:600]
    finally:
        shutil.rmtree(base, ignore_errors=True)
        (hidden / "lock-secret").unlink(missing_ok=True)
    if wrong:
        return f"the lock around colleagues does not hold on this computer: {'; '.join(wrong)}"[:900]
    return ""


def _starts_in(plan: dict, work: Path, exe: Path) -> list[str]:
    """PowerShell, which a colleague's commands run in, is where it was started. When it cannot find that
    folder it says nothing and works in its own, below C:\\Windows."""
    ask = "(Get-Location).ProviderPath; Set-Content -LiteralPath .\\here.txt yes"
    r = _run([str(exe), "locked", json.dumps(plan), "--", *shell(ask)], cwd=work)
    said = _lines(r)
    at = said[0].strip() if said else ""
    same = at and os.path.normcase(os.path.realpath(at)) == os.path.normcase(os.path.realpath(work))
    good = bool(same and (work / "here.txt").is_file())
    line = "its PowerShell starts in its own folder and writes there"
    _said.append(f"{'ok   ' if good else 'OPEN '} {line}: {at or 'it said nothing'}")
    if good:
        return []
    _said.extend([f"--- PowerShell, code {r.returncode}; it should be in {work}", *_lines(r, errors=True)])
    return [f"{line}: {at or 'it said nothing'}"]


def undo() -> int:
    """Takes back what the lock wrote on the user's own folders. The next colleague writes it again."""
    from .lock import _SECRET, _STATE

    exe, home = client(), Path.home()
    if exe is None:
        return 1
    paths = [home / n for n in (*_STATE, *STATE, ".claude.json", *_SECRET, *SECRET)]
    inside = [
        p
        for top in (home / n for n in _STATE)
        if top.is_dir()
        for p in top.rglob("*")
        if len(p.relative_to(top).parts) < 3
    ]
    r = _run([str(exe), "lock-undo", *(str(p) for p in (*paths, *inside) if p.exists())])
    print(r.stdout + r.stderr, end="")
    return r.returncode


def _lines(r: subprocess.CompletedProcess, errors: bool = False) -> list[str]:
    return [*r.stdout.splitlines(), *(r.stderr.splitlines() if errors else ())]


def _run(argv: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        argv, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=PROBE_S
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


if __name__ == "__main__":  # python -I -m colleo.team.lock_windows [--undo]
    if "--undo" in sys.argv:
        sys.exit(undo())
    print(report())
    sys.exit(bool(missing()))
