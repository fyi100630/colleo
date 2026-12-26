"""The colleague's lock on Windows: what is asked of the client that keeps it.
Whether it holds is tried by the client itself (lock-probe) on the computer it
runs on; `test_the_lock_holds_here` does that on Windows."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from colleo.team import checks, lock, lock_windows

STEERING = (lock._STEERING_FILES, lock._STEERING_DIRS)


@pytest.fixture
def home(tmp_path):
    h = tmp_path / "home"
    for name in (".claude", ".gemini", ".ssh", ".colleo", "AppData/Roaming/Colleo"):
        (h / name).mkdir(parents=True)
    (h / ".claude.json").write_text("{}")
    return h


def plan(home, tmp_path, **more):
    for name in ("copy", "tmp"):
        (tmp_path / name).mkdir(exist_ok=True)
    (tmp_path / "sock").touch()
    return lock_windows.plan(
        tmp_path / "copy", tmp_path / "tmp", tmp_path / "sock", home, lock._STATE, STEERING, lock._SECRET, **more
    )


def test_a_colleague_writes_in_its_copy_and_not_what_steers_later_runs(home, tmp_path):
    p = plan(home, tmp_path)
    assert {str(tmp_path / "copy"), str(tmp_path / "tmp"), str(home / ".claude.json")} <= set(p["write"])
    assert {str(home / ".claude" / n) for n in ("projects", "todos", "shell-snapshots")} <= set(p["write"])
    assert str(home) not in p["write"] and str(home / ".codex") not in p["write"]  # not there, so not made
    # A missing one cannot be made: the folder it would lie in takes nothing new. So nothing is made up here.
    assert str(home / ".claude") in p["still"] and not (home / ".claude/settings.json").exists()
    (home / ".claude/settings.json").write_text("{}")
    (home / ".claude/hooks").mkdir()
    again = plan(home, tmp_path)
    assert {str(home / ".claude/settings.json"), str(home / ".claude/hooks")} <= set(again["keep"])
    assert not any(".codex" in x for x in (*p["keep"], *p["still"]))
    assert {str(home / ".ssh"), str(home / ".colleo"), str(home / "AppData/Roaming/Colleo")} <= set(p["secret"])
    assert "chore" not in p and p["read"] == [str(tmp_path / "sock")]


def test_a_chore_starts_only_the_agent_and_colleos_python(home, tmp_path):
    exe = home / ".local/bin/claude.exe"
    exe.parent.mkdir(parents=True)
    exe.touch()
    p = plan(home, tmp_path, tools=str(exe))
    assert p["chore"] and p["programs"][0] == str(exe) and len(p["programs"]) == 3
    assert str(exe) in p["read"] and str(tmp_path / "sock") in p["read"]


def test_nothing_that_steers_lies_in_a_folder_that_may_be_written(home, tmp_path):
    """Who may write in a folder may on Windows delete and move what is in it: so a colleague could
    throw the user's settings away, though the file itself was closed."""
    for name in ("settings.json", "agents/a.md", "local/claude.exe", "hook.PS1", "history.jsonl", "ide/x.lock"):
        (home / ".claude" / name).parent.mkdir(parents=True, exist_ok=True)
        (home / ".claude" / name).touch()
    (home / ".gemini/antigravity-cli").mkdir()
    p = plan(home, tmp_path)
    write, shut = [Path(x) for x in p["write"]], [Path(x) for x in (*p["keep"], *p["still"])]
    assert shut and not [(s, w) for s in shut for w in write if s == w or s.is_relative_to(w)]
    # Each folder that holds one is shut itself, up to the tool's own.
    assert all(x.parent in shut or x.parent == home for x in shut)
    claude = home / ".claude"
    assert {claude, home / ".gemini", home / ".gemini/antigravity-cli"} <= set(map(Path, p["still"]))
    # What is loaded or run later is closed though no list names it; what the tool writes down is open.
    assert {claude / "local", claude / "hook.PS1"} <= set(shut) and claude / "agents" in shut
    assert {claude / "history.jsonl", claude / "ide"} <= set(write)


@pytest.mark.skipif(sys.platform == "win32", reason="making links needs a right there")
def test_a_link_among_the_tools_folders_is_not_opened(home, tmp_path):
    (tmp_path / "far").mkdir()
    (home / ".claude/notes").symlink_to(tmp_path / "far")
    assert not any("far" in x or "notes" in x for x in plan(home, tmp_path)["write"])


@pytest.mark.skipif(sys.platform == "win32", reason="making links needs a right there")
def test_a_link_in_place_of_a_steering_file_is_refused(home, tmp_path):
    (tmp_path / "elsewhere.json").touch()
    (home / ".claude/settings.json").symlink_to(tmp_path / "elsewhere.json")
    with pytest.raises(lock.LockUnavailable, match="is a link"):
        plan(home, tmp_path)


@pytest.fixture
def client(tmp_path, monkeypatch):
    exe = tmp_path / "colleo-windows.exe"
    exe.touch()
    monkeypatch.setenv("COLLEO_APPRUN", str(exe))
    for name in ("HOME", "USERPROFILE"):  # Windows reads the second
        monkeypatch.setenv(name, str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    lock_windows._missing.cache_clear()
    yield exe
    lock_windows._missing.cache_clear()


def test_nobody_starts_when_the_lock_does_not_hold(client, tmp_path, monkeypatch):
    tried, places, where = [], [], ""

    def run(argv, **_):
        asked = json.loads(argv[2])
        if argv[5].endswith("powershell.exe") or "powershell" in argv[4]:
            cwd = Path(_["cwd"])
            assert str(cwd) in asked["write"]
            places.append(cwd)
            (cwd / "here.txt").touch()
            return subprocess.CompletedProcess(argv, 0, f"{where or cwd}\n", "")
        assert asked["secret"] == [str(tmp_path / ".colleo")] and argv[3] == "--"
        if argv[5] == "lock-state":
            return subprocess.CompletedProcess(argv, 0, "work\n  O:SYD:(A;;FA;;;SY)\n", "")
        about = json.loads(argv[6])
        assert argv[5] == "lock-probe" and about["chore"] == asked["chore"] and about["kept"] in asked["keep"]
        assert about["parent"] == os.getpid() and Path(about["kept"]).is_file() and Path(about["file"]).is_file()
        tried.append(asked)
        both = "OPEN it cannot start another program\nOPEN it cannot move it\n"
        out = "ok   it can read it\n" + both * asked["chore"]
        return subprocess.CompletedProcess(argv, int(asked["chore"]), out, "")

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(
        lock.LockUnavailable, match="for a chore: it cannot start another program; for a chore: it cannot move it"
    ):
        lock_windows.argv(["x"], tmp_path, tmp_path, None, tmp_path, (), ((), ()), ())
    assert (
        len(tried) == 2
        and not list((tmp_path / ".colleo").iterdir())
        and not (tmp_path / "local/ColleoWork/lock").exists()
    )
    # For whoever looks for the reason: which try, and what the folders say.
    said = lock_windows.report()
    assert "--- a colleague, code 0" in said and "--- a chore, code 1" in said and "O:SYD:" in said
    assert "ok    its PowerShell starts in its own folder" in said and len(places) == 1
    # In a folder it cannot find it says nothing, and works in its own.
    where = r"C:\Windows\System32\WindowsPowerShell\v1.0"
    lock_windows._missing.cache_clear()
    assert (
        f"for a colleague: its PowerShell starts in its own folder and writes there: {where}" in lock_windows.missing()
    )
    assert "OPEN  its PowerShell" in lock_windows.report()
    # A probe that says nothing has proved nothing.
    monkeypatch.setattr(subprocess, "run", lambda argv, **_: subprocess.CompletedProcess(argv, 0, "", ""))
    lock_windows._missing.cache_clear()
    assert "it said nothing" in lock_windows.missing()
    monkeypatch.setenv("COLLEO_APPRUN", "")
    lock_windows._missing.cache_clear()
    assert "need the installed Colleo" in lock_windows.missing()


def test_no_copy_lies_in_a_folder_the_lock_hides(home, tmp_path, monkeypatch):
    """What lies below a folder marked as secret is marked with it, and could not be written."""
    monkeypatch.setenv("LOCALAPPDATA", str(home / "AppData/Local"))
    monkeypatch.setattr(lock.sys, "platform", "win32")
    place = lock.workshop(home / ".colleo/team")
    hidden = [home / n for n in (*lock._SECRET, *lock_windows.SECRET)]
    assert not any(place == h or place.is_relative_to(h) or h.is_relative_to(place) for h in hidden)
    monkeypatch.setattr(lock.sys, "platform", "linux")
    assert lock.workshop(home / ".colleo/team") == home / ".colleo/team"


def test_commands_that_prove_nothing_are_known_in_powershell_too():
    assert checks.wanted(["Write-Output ok", "dir", "Get-ChildItem; exit 0", "npm test"]) == ["npm test"]
    argv = lock_windows.shell("npm test")
    assert argv[0].endswith("powershell.exe") and "-NoProfile" in argv and argv[-1].startswith("npm test\n")
    assert "-NoProfile" not in lock_windows.shell("x", own_settings=True)


@pytest.mark.skipif(sys.platform != "win32" or lock_windows.client() is None, reason="needs Windows and its client")
def test_the_lock_holds_here(tmp_path):
    assert lock_windows.missing() == ""
    copy, tmp = tmp_path / "copy", tmp_path / "tmp"
    copy.mkdir()
    tmp.mkdir()
    out = tmp_path / "out.txt"
    argv = lock.locked(lock.shell(f"Set-Content in.txt yes; Set-Content '{out}' no"), copy, tmp)
    subprocess.run(argv, cwd=copy, env=lock.child_env(tmp), timeout=60)
    assert (copy / "in.txt").exists() and not out.exists()
    assert not Path.home().joinpath("colleo-probe.txt").exists()
