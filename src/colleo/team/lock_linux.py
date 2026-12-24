"""The colleague's lock on Linux: bubblewrap for the files, Landlock for the rest.

The same promise as the macOS profile in `lock.py`: everything can be read but
the secrets, and written only in the colleague's own copy, its temporary
folder and the tools' own state, never what steers the user's own agents.

- Mounts (bubblewrap): the computer read-only, what may be written on top,
  what may not be seen covered. `/run` and `/tmp` are empty: the session bus,
  systemd, Docker and X11 listen there, and each of them runs commands or
  types for whoever may connect.
- Landlock (this file, run as a script inside): abstract sockets have no file
  to cover, and X11 can listen on one. For a chore it also says which programs
  may start.

Run as a script it must work alone: `python -I lock_linux.py <json> argv...`.
"""

from __future__ import annotations

import ctypes
import functools
import glob
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

# The package's own way to bubblewrap: Ubuntu 24.04 lets only programs with an
# AppArmor profile make a user namespace, and the package brings one for this.
HELPER = "/usr/lib/colleo/lock"
NEEDS_ABI = 6  # Linux 6.12: the first Landlock that can close abstract sockets
_CREATE, _ADD, _RESTRICT = 444, 445, 446  # the same numbers on every architecture
_EXECUTE, _SCOPE_ABSTRACT, _SCOPE_SIGNAL, _CONNECT_TCP = 1, 1, 2, 2

# Secrets and sockets only Linux keeps in the home folder.
SECRET = (".local/share/keyrings", ".config/colleo", ".Xauthority", ".docker/run", ".docker/desktop")
# System services that run things for whoever may talk to them.
SERVICES = ("/var/snap/lxd/common/lxd",)
MAKE = (".cache", ".npm")  # caches a build needs, made when missing
USER_PLACES = ("/home", "/root", "/media", "/mnt", "/srv")


class _Ruleset(ctypes.Structure):
    _fields_ = [("fs", ctypes.c_uint64), ("net", ctypes.c_uint64), ("scoped", ctypes.c_uint64)]


class _Port(ctypes.Structure):
    _fields_ = [("allowed", ctypes.c_uint64), ("port", ctypes.c_uint64)]


class _Beneath(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("allowed", ctypes.c_uint64), ("parent", ctypes.c_int32)]


def _syscall(number: int, *args) -> int:
    libc = ctypes.CDLL(None, use_errno=True)
    out = libc.syscall(ctypes.c_long(number), *args)
    if out < 0:
        raise OSError(ctypes.get_errno(), os.strerror(ctypes.get_errno()))
    return out


def abi() -> int:
    """This kernel's Landlock, 0 without."""
    try:
        return _syscall(_CREATE, None, ctypes.c_size_t(0), ctypes.c_uint32(1))
    except OSError:
        return 0


def restrict(programs: list[str] | None, closed: int | None = None) -> None:
    """No abstract socket and no process outside; with `programs`, start nothing else.
    `closed`: a port nobody inside may connect to. Landlock only knows what is
    allowed, so every other port is named (a few hundredths of a second)."""
    rules = _Ruleset(
        0 if programs is None else _EXECUTE, _CONNECT_TCP if closed else 0, _SCOPE_ABSTRACT | _SCOPE_SIGNAL
    )
    fd = _syscall(_CREATE, ctypes.byref(rules), ctypes.c_size_t(ctypes.sizeof(rules)), ctypes.c_uint32(0))
    for path in programs or ():
        try:
            at = os.open(path, os.O_PATH | os.O_CLOEXEC)
        except OSError:
            continue
        _syscall(_ADD, ctypes.c_int(fd), ctypes.c_int(1), ctypes.byref(_Beneath(_EXECUTE, at)), ctypes.c_uint32(0))
        os.close(at)
    if closed:
        libc, one, add = ctypes.CDLL(None, use_errno=True), _Port(_CONNECT_TCP, 0), ctypes.c_long(_ADD)
        args = (ctypes.c_int(fd), ctypes.c_int(2), ctypes.byref(one), ctypes.c_uint32(0))
        for port in range(65536):
            one.port = port
            if port != closed and libc.syscall(add, *args) < 0:
                raise OSError(ctypes.get_errno(), "Landlock takes no rule for the network")
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(38, 1, 0, 0, 0):  # PR_SET_NO_NEW_PRIVS
        raise OSError(ctypes.get_errno(), "no_new_privs")
    _syscall(_RESTRICT, ctypes.c_int(fd), ctypes.c_uint32(0))
    os.close(fd)


def helper() -> str | None:
    return HELPER if os.access(HELPER, os.X_OK) else shutil.which("bwrap")


@functools.cache
def missing() -> str:
    """Why this computer cannot lock a colleague in, or ""."""
    if abi() < NEEDS_ABI:
        return "colleagues need Linux 6.12 or newer. On Ubuntu 24.04: sudo apt install linux-generic-hwe-24.04, then restart"
    exe = helper()
    if exe is None:
        return "colleagues need bubblewrap: sudo apt install bubblewrap"
    try:
        tried = subprocess.run([exe, *_NAMESPACES, "--ro-bind", "/", "/", "true"], capture_output=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        tried = None
    if tried is None or tried.returncode:
        return "this computer does not let bubblewrap start, so there is nothing to keep colleagues in their own copy"
    return ""


_NAMESPACES = (
    "--unshare-user", "--unshare-pid", "--unshare-ipc", "--unshare-uts", "--unshare-cgroup-try",
    "--disable-userns", "--die-with-parent", "--new-session",
)  # fmt: skip


def _plain(path: Path, top: Path) -> bool:
    """No link between `top` and `path`: a link could be replaced though what it points to cannot."""
    while path != top:
        if path.is_symlink():
            return False
        path = path.parent
    return True


def _pin(home: Path, state: tuple[str, ...], files: tuple[str, ...], dirs: tuple[str, ...]) -> list[str]:
    """What steers later runs, read-only. A missing file could be made by a
    colleague, so an empty one is made here first."""
    out: list[str] = []
    parents: set[Path] = set()
    for name in (*dirs, *files):
        top = home / name.split("/")[0]
        path = home / name
        if not top.is_dir():
            continue
        if not _plain(path, top):
            from .lock import LockUnavailable

            raise LockUnavailable(
                f"~/{name} is a link. Colleagues need the real file there, so none of them can replace it"
            )
        if name in dirs:
            path.mkdir(parents=True, exist_ok=True)
        elif not path.exists():
            if not path.parent.is_dir():
                path.parent.mkdir(parents=True)
            path.write_text("{}\n" if path.suffix == ".json" else "")
        parents.update(p for p in path.parents if p.is_relative_to(top) and p != top)
        out += ["--ro-bind", str(path), str(path)]
    # A folder that is a mount of its own cannot be renamed away with the pinned file in it.
    keep = [x for p in sorted(parents) for x in ("--bind", str(p), str(p)) if str(p.relative_to(home)) not in dirs]
    return keep + out


def _cover(path: Path) -> list[str]:
    if path.is_dir():
        return ["--tmpfs", str(path)]
    return ["--ro-bind", "/dev/null", str(path)] if path.exists() else []


def _package(exe: Path) -> Path:
    """The folder a program needs beside it: for one from npm, the whole Node.js folder."""
    for p in exe.parents:
        if p.name == "node_modules":
            return p.parent.parent if p.parent.name == "lib" else p
    return exe


def programs(exe: str) -> tuple[list[str], list[Path]]:
    """What a chore may start: the agent, what runs it, and Colleo's own Python. And where they lie."""
    real = Path(os.path.realpath(exe))
    start = [str(real)]
    try:
        with open(real, "rb") as f:
            first = f.readline(200)
    except OSError:
        first = b""
    if first.startswith(b"#!"):
        words = first[2:].decode("utf-8", "replace").split()
        start.append(words[0])
        if os.path.basename(words[0]) == "env":
            start += filter(None, [shutil.which(w) or shutil.which(w, path=os.path.dirname(exe)) for w in words[1:2]])
    ours = {Path(os.path.realpath(p)) for p in (sys.prefix, sys.base_prefix)}
    run = [str(Path(sys.prefix)), *map(str, ours)]
    if any(p == Path("/usr") for p in ours):  # the system's Python: only itself, not all of /usr
        run = [os.path.realpath(sys.executable)]
    linker = glob.glob("/lib*/ld-linux*") + glob.glob("/lib*/ld-musl*")
    start = list(dict.fromkeys(map(os.path.realpath, [*start, *run, *linker])))
    places = [Path(exe), _package(real), Path(sys.prefix), *ours, Path(__file__).resolve().parents[2]]
    places += [_package(Path(p)) for p in start]
    return start, list(dict.fromkeys(p for p in places if p.exists()))


def argv(
    command: list[str],
    copy: Path,
    tmp: Path,
    socket: Path | None,
    home: Path | None,
    state: tuple[str, ...],
    steering: tuple[tuple[str, ...], tuple[str, ...]],
    secret: tuple[str, ...],
    tools: str | None = None,
    closed: int | None = None,
) -> list[str]:
    """`command` inside the lock. `tools`: a chore's program, which may start only itself and Colleo's Python."""
    from .lock import LockUnavailable

    why = missing()
    if why:
        raise LockUnavailable(why)
    home = Path(os.path.realpath(home or Path.home()))
    copy, tmp = Path(os.path.realpath(copy)), Path(os.path.realpath(tmp))
    out = [str(helper()), *_NAMESPACES, "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc"]
    empty = [Path("/run"), *(Path(p) for p in SERVICES)]
    for path in empty:
        out += _cover(path)
    if os.path.isdir("/run/systemd/resolve"):  # names of computers are looked up there
        out += ["--ro-bind", "/run/systemd/resolve", "/run/systemd/resolve"]
    out += ["--tmpfs", "/tmp", "--tmpfs", "/var/tmp"]
    start = None
    if tools is not None:
        start, places = programs(tools)
        covered = [Path(p) for p in USER_PLACES if os.path.isdir(p)]
        if not any(home.is_relative_to(p) for p in covered):
            covered.append(home)
        empty += covered
        for path in covered:
            out += _cover(path)
        for path in [*places, home / ".local/share/claude"]:
            if path.exists() and any(path.is_relative_to(p) for p in (*covered, Path("/tmp"))):
                out += ["--ro-bind", os.path.realpath(path), str(path)]
    else:
        for name in MAKE:
            (home / name).mkdir(exist_ok=True)
    for name in (*state, ".claude.json"):
        path = home / name
        if path.exists():
            real = os.path.realpath(path)
            out += ["--bind", real, real]
    out += _pin(home, state, *steering)
    if tools is None:
        for name in (*secret, *SECRET):
            path = Path(os.path.realpath(home / name))
            if path.exists():
                out += _cover(path)
                empty += [path] if path.is_dir() else []
    out += ["--bind", str(copy), str(copy), "--bind", str(tmp), str(tmp)]
    if socket is not None:
        sock = Path(os.path.realpath(socket.parent)) / socket.name
        out += ["--ro-bind", str(sock), str(sock)]
    if tools is None:
        # Colleo's own Python, when it was started from a place that is covered now.
        for path in {Path(sys.prefix), Path(os.path.realpath(sys.executable)).parent, Path(__file__).resolve()}:
            if any(path.is_relative_to(p) for p in (*empty, Path("/tmp"), Path("/var/tmp"))):
                out += ["--ro-bind", str(path), str(path)]
    for path in empty:
        if path.is_dir():
            out += ["--remount-ro", str(path)]
    # The browser holds the user's sign-ins: only through Colleo's tool.
    inside = [sys.executable, "-I", str(Path(__file__).resolve()), json.dumps([start, closed])]
    return [*out, "--", *inside, *command]


def main() -> None:
    restrict(*json.loads(sys.argv[1]))
    command = sys.argv[2:]
    os.execvp(command[0], command)


if __name__ == "__main__":
    main()
