"""Windows' answer to "who can replace this program": judged from the bytes of
security descriptors, so it runs on every system."""

import struct
import sys
from pathlib import Path

import pytest

from colleo import accounts
from colleo.providers import antigravity, chatgpt, win_trust

ME = "S-1-5-21-1111111111-2222222222-3333333333-1001"
OTHER = "S-1-5-21-1111111111-2222222222-3333333333-1002"
USERS, EVERYONE, CREATOR = "S-1-5-32-545", "S-1-1-0", "S-1-3-0"
FULL, READ, MODIFY = 0x1F01FF, 0x1200A9, 0x1301BF


def sid(text: str) -> bytes:
    _, revision, authority, *parts = text.split("-")
    head = bytes([int(revision), len(parts)]) + int(authority).to_bytes(6, "big")
    return head + struct.pack(f"<{len(parts)}I", *map(int, parts))


def ace(who: str, mask: int, kind: int = 0, flags: int = 0) -> bytes:
    body = struct.pack("<I", mask) + sid(who)
    return struct.pack("<BBH", kind, flags, 4 + len(body)) + body


def descriptor(owner: str, *aces: bytes, control: int = 0x8004) -> bytes:
    acl = struct.pack("<BBHHH", 2, 0, 8 + sum(map(len, aces)), len(aces), 0) + b"".join(aces)
    dacl = 20 + len(sid(owner))
    return struct.pack("<BBHIIII", 1, 0, control, 20, 0, 0, dacl) + sid(owner) + acl


def test_a_users_own_install_is_trusted():
    d = descriptor(ME, ace(win_trust.SYSTEM, FULL), ace(win_trust.ADMINS, FULL), ace(ME, FULL))
    assert win_trust.safe(d, ME)
    assert not win_trust.safe(d, OTHER)


def test_program_files_is_trusted():
    d = descriptor(
        win_trust.INSTALLER,
        ace(win_trust.INSTALLER, FULL),
        ace(USERS, READ),
        ace(CREATOR, 0x10000000, flags=0xB),  # for what is made inside only
    )
    assert win_trust.safe(d, ME)


@pytest.mark.parametrize(
    "d",
    [
        descriptor(OTHER, ace(ME, FULL)),
        descriptor(ME, ace(ME, FULL), ace(USERS, MODIFY)),
        descriptor(ME, ace(EVERYONE, 0x2)),
        descriptor(ME, ace(OTHER, 0x40000)),
        descriptor(ME, ace(EVERYONE, 0x40000000)),
        descriptor(ME, ace(ME, FULL, kind=9)),
        descriptor(ME, ace(ME, FULL), control=0x8000),
        descriptor(ME, ace(ME, FULL))[:-6],
        b"",
        bytes(64),
    ],
    ids="other-owner users-modify everyone-write other-dacl generic conditional no-list cut empty zeros".split(),
)
def test_anything_another_user_can_change_or_nobody_can_read_is_not(d):
    assert not win_trust.safe(d, ME)


def test_a_deny_entry_takes_nothing_away():
    assert win_trust.safe(descriptor(ME, ace(EVERYONE, FULL, kind=1), ace(ME, FULL)), ME)


@pytest.fixture
def windows(tmp_path, monkeypatch):
    """A Windows profile. The descriptors are taken as good: `safe` has its own tests."""
    monkeypatch.setattr(chatgpt, "WINDOWS", True)
    monkeypatch.setattr(win_trust, "safe_path", lambda p: "bad" not in Path(p).parts)
    env = {
        "LOCALAPPDATA": str(tmp_path / "AppData/Local"),
        "APPDATA": str(tmp_path / "AppData/Roaming"),
        "SystemRoot": str(tmp_path / "Windows"),
        "PATH": "",
        "OPENAI_API_KEY": "sk-secret",
    }
    for k, v in env.items():
        monkeypatch.setenv(k, v)

    def put(path):
        p = tmp_path / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.touch(mode=0o755)
        return str(p)

    return tmp_path, env, put


CLI = {c.id: c for c in accounts.CLIS}


def test_the_makers_installers_are_found(windows):
    home, env, put = windows
    assert all(accounts.find(c, env, home) is None for c in accounts.CLIS)
    codex = put("AppData/Local/Programs/OpenAI/Codex/bin/codex.exe")
    agy = put("AppData/Local/agy/bin/agy.exe")
    claude = put(".local/bin/claude.exe")
    assert chatgpt.find_codex(None, env, home) == codex
    assert antigravity.find_agy(None, env, home) == agy
    assert accounts.find(CLI["claude"], env, home) == claude


def test_npm_gives_the_program_behind_its_cmd(windows):
    home, env, put = windows
    put("AppData/Roaming/npm/codex.cmd")
    put("AppData/Roaming/npm/claude.cmd")
    assert chatgpt.find_codex(None, env, home) is None  # never the .cmd itself
    modules = "AppData/Roaming/npm/node_modules/"
    codex = put(
        modules + "@openai/codex/node_modules/@openai/codex-win32-x64/vendor/x86_64-pc-windows-msvc/bin/codex.exe"
    )
    claude = put(modules + "@anthropic-ai/claude-code/bin/claude.exe")
    assert chatgpt.find_codex(None, env, home) == codex
    assert accounts.find(CLI["claude"], env, home) == claude


def test_a_program_others_can_replace_is_passed_over(windows):
    home, env, put = windows
    bad = put("bad/codex.exe")
    env["PATH"] = str(Path(bad).parent)
    assert chatgpt.find_codex(None, env, home) is None


def test_the_program_gets_what_windows_needs_and_no_key(windows):
    home, env, put = windows
    (home / "Windows/System32").mkdir(parents=True)
    codex = put("AppData/Local/Programs/OpenAI/Codex/bin/codex.exe")
    got = chatgpt.child_env(codex, env, home)
    assert got["SystemRoot"] == env["SystemRoot"] and "OPENAI_API_KEY" not in got
    assert str(home / "Windows/System32") in got["PATH"] and str(Path(codex).parent) in got["PATH"]


@pytest.mark.skipif(sys.platform != "win32", reason="asks Windows")
def test_windows_itself_answers(tmp_path):
    import subprocess

    assert win_trust.current_user().startswith("S-1-5-")
    mine = tmp_path / "x.exe"
    mine.touch()
    assert win_trust.safe_path(mine)
    subprocess.run(["icacls", str(mine), "/grant", "*S-1-1-0:(M)"], check=True, capture_output=True)
    assert not win_trust.safe_path(mine)
    assert not win_trust.safe_path(tmp_path / "missing.exe")
