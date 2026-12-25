"""~/.colleo holds the brain's control socket, so it must stay private (0700)."""

import ntpath
import socket
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from colleo.cli import main
from colleo.server import _sweep, socket_path
from colleo.tasks import TaskStore


def mode(path):
    return path.stat().st_mode & 0o777


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    return tmp_path


def test_task_store_creates_a_private_data_dir(home):
    TaskStore(home / ".colleo" / "tasks.sqlite").close()
    assert mode(home / ".colleo") == 0o700


def test_cli_then_brain_works_on_a_fresh_home(home):
    # Check Windows home resolution even on POSIX runners.
    assert ntpath.expanduser("~") == str(home)
    TaskStore(home / ".colleo" / "tasks.sqlite").close()
    endpoint = "control-8765.json" if sys.platform == "win32" else "control-8765.sock"
    assert socket_path(8765) == home / ".colleo" / endpoint


def test_brain_tightens_a_dir_others_could_only_read(home):
    (home / ".colleo").mkdir(mode=0o755)
    (home / ".colleo").chmod(0o755)
    socket_path(8765)
    assert mode(home / ".colleo") == 0o700


def test_brain_tightens_a_dir_only_the_users_own_group_could_write(home, monkeypatch):
    """Ubuntu's umask makes folders 0775 for a group that has nobody else in it."""
    monkeypatch.setattr("colleo.server.own_group", lambda gid: True)
    (home / ".colleo").mkdir()
    (home / ".colleo").chmod(0o775)
    socket_path(8765)
    assert mode(home / ".colleo") == 0o700


def test_a_brain_removes_the_sockets_of_killed_ones():
    # macOS limits AF_UNIX socket names; keep them out of pytest's long tmp path.
    with TemporaryDirectory(prefix="colleo-", dir="/tmp") as tmp:
        folder = Path(tmp) / ".colleo"
        folder.mkdir()
        dead, alive = folder / "control-1.sock", folder / "control-2.sock"
        with socket.socket(socket.AF_UNIX) as gone:
            gone.bind(str(dead))
        with socket.socket(socket.AF_UNIX) as here:
            here.bind(str(alive))
            here.listen()
            _sweep(folder)
            assert not dead.exists() and alive.exists()


def test_why_the_folder_is_refused_is_said_and_not_that_the_port_is_taken(home, monkeypatch, capsys):
    monkeypatch.setattr("colleo.server.own_group", lambda gid: False)
    (home / ".colleo").mkdir()
    (home / ".colleo").chmod(0o775)
    assert main(["serve", "--port", "0", "--provider", "demo"]) == 2
    said = capsys.readouterr().err
    assert "must be private" in said and "already in use" not in said


@pytest.mark.parametrize("unsafe", [0o775, 0o777, 0o757])
def test_brain_still_refuses_a_dir_others_could_write(home, unsafe, monkeypatch):
    monkeypatch.setattr("colleo.server.own_group", lambda gid: False)
    (home / ".colleo").mkdir()
    (home / ".colleo").chmod(unsafe)
    with pytest.raises(PermissionError):
        socket_path(8765)
    assert mode(home / ".colleo") == unsafe
