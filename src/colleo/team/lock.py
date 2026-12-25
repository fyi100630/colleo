"""The lock around a colleague: it writes only in its own copy of a project.

The coding agents each have their own idea of what needs a question (AGY ran a
command that wrote outside its folder without asking), so none of them is
relied on. The agent and everything it starts run under one macOS sandbox
profile, or the same rules on Linux (`lock_linux.py`) and Windows (`lock_windows.py`). What it needs outside goes through Colleo, which asks the user and
runs it itself. Without this lock no colleague starts.
"""

from __future__ import annotations

import asyncio
import os
import re
import sys
from pathlib import Path

from .. import browser

SANDBOX = "/usr/bin/sandbox-exec"
# What a command is written for. Ubuntu has no zsh.
SHELL = "/bin/zsh" if sys.platform == "darwin" else "/bin/bash"
BARE = (SHELL, "-fc") if sys.platform == "darwin" else (SHELL, "--noprofile", "--norc", "-c")  # nobody's own settings

# Where the agents keep their sign-in, sessions and caches.
_STATE = (".claude", ".codex", ".gemini", ".npm", ".cache", "Library/Caches")
# What in there steers later runs outside the lock: never writable, or a
# colleague could leave the user's own agent a hook to run.
_STEERING_FILES = (
    ".claude/settings.json",
    ".claude/settings.local.json",
    ".claude/CLAUDE.md",
    ".codex/config.toml",
    ".codex/AGENTS.md",
    ".codex/hooks.json",
    ".gemini/settings.json",
    ".gemini/GEMINI.md",
    ".gemini/antigravity-cli/settings.json",
)
_STEERING_DIRS = (
    ".claude/hooks",
    ".claude/skills",
    ".claude/agents",
    ".claude/commands",
    ".claude/plugins",
    ".codex/rules",
    ".codex/skills",
    ".codex/plugins",
)
_SECRET = (
    ".ssh",
    ".aws",
    ".gnupg",
    ".netrc",
    ".config/gh",
    ".colleo",
    "Library/WebKit/ai.colleo.app.webkit",
    "Library/HTTPStorages/ai.colleo.app.webkit",
)


def why_not() -> str:
    """On Windows the lock is tried first: why it does not hold here, or ""."""
    if sys.platform != "win32":
        return ""
    from . import lock_windows

    return lock_windows.missing()


def workshop(usual: Path) -> Path:
    """The folder that holds the copies colleagues work in."""
    if sys.platform != "win32":
        return usual
    from . import lock_windows

    return lock_windows.workshop()


async def ready() -> None:
    """So that the first colleague does not wait for the try."""
    if sys.platform == "win32":
        await asyncio.to_thread(why_not)


def shell(command: str) -> list[str]:
    """A command with nobody's own settings."""
    if sys.platform == "win32":
        from . import lock_windows

        return lock_windows.shell(command)
    return [*BARE, command]


def users_shell(command: str) -> list[str]:
    """The same as the user would run it."""
    if sys.platform == "win32":
        from . import lock_windows

        return lock_windows.shell(command, own_settings=True)
    return [SHELL, "-lc", command]


class LockUnavailable(RuntimeError):
    """This computer cannot lock a colleague in, so none may start."""


def _q(path: str | Path) -> str:
    text = str(path)
    if not text.isprintable():
        raise LockUnavailable("a folder name holds control characters")
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def profile(copy: Path, tmp: Path, socket: Path | None = None, home: Path | None = None) -> str:
    """The sandbox profile. `socket`: the one Colleo channel it may use."""
    home = Path(os.path.realpath(home or Path.home()))
    copy, tmp = Path(os.path.realpath(copy)), Path(os.path.realpath(tmp))
    rx = re.escape(str(home)).replace('"', '\\"')
    subs = lambda paths: " ".join(f"(subpath {_q(p)})" for p in paths)  # noqa: E731
    lines = [
        "(version 1)",
        "(allow default)",
        "(deny file-write*)",
        f"(allow file-write* {subs([copy, tmp, *(home / s for s in _STATE)])}",
        f'  (regex #"^{rx}/\\.claude\\.json") (regex #"^/private/tmp/claude-[0-9a-f]+-cwd$")',
        '  (literal "/dev/null") (literal "/dev/zero") (literal "/dev/tty") (literal "/dev/ptmx")',
        '  (regex #"^/dev/(ttys[0-9]+|fd/.*|dtracehelper)$"))',
        f"(deny file-write* {subs(home / d for d in (*_STEERING_FILES, *_STEERING_DIRS))})",
        f"(deny file-read* {subs(home / s for s in _SECRET)})",
        # Its own copy is in Colleo's folder, between things it must not read.
        # A later rule wins; the way there can be walked, not listed.
        f"(allow file-read* {subs([copy, tmp])})",
        *(f"(allow file-read-metadata (literal {_q(d)}))" for d in copy.parents if d.is_relative_to(home / ".colleo")),
        # The app's own control channel would let it click and type unasked.
        f"(deny network-outbound (remote unix-socket (subpath {_q(home / '.colleo')})))",
        # No steering of other apps: AppleScript, or opening something with them.
        "(deny appleevent-send)",
        "(deny lsopen)",
        '(deny process-exec (literal "/usr/bin/osascript") (literal "/usr/bin/open"))',
    ]
    if (web := browser.port(home / ".colleo" / "browser")) is not None:
        # The browser holds the user's sign-ins: only through Colleo's tool.
        lines.append(f'(deny network-outbound (remote tcp "localhost:{web}"))')
    if socket is not None:
        sock = Path(os.path.realpath(socket.parent)) / socket.name
        lines.append(f"(allow network-outbound (remote unix-socket (literal {_q(sock)})))")
        lines.append(f"(allow file-read* (literal {_q(sock)}))")
    return "\n".join(lines)


def only_tools(exe: str, home: Path | None = None) -> str:
    """More rules for a chore, where the agent has two tools and nothing else.
    AGY runs commands and reads files without asking in every mode, and what
    it sees on screen may try to talk it into that: so it starts no other
    program and cannot read the user's files, only its own and Colleo's."""
    home = Path(os.path.realpath(home or Path.home()))
    real = Path(os.path.realpath(exe))
    ours = {Path(os.path.realpath(p)) for p in (sys.prefix, sys.base_prefix, Path(__file__).parents[1])}
    run = {Path(sys.prefix), *(p for p in ours if p.name != "colleo")}
    itself = " ".join(f"(literal {_q(p)})" for p in dict.fromkeys((Path(exe), real)))
    beside = _q(Path(os.path.realpath(__file__)).parents[2])  # listed when Python looks for `colleo`
    state = [home / s for s in (*_STATE, ".local/share/claude", "Library/Keychains", "Library/Preferences")]
    subs = lambda paths: " ".join(f"(subpath {_q(p)})" for p in sorted(paths))  # noqa: E731
    rx = re.escape(str(home)).replace('"', '\\"')
    return "\n".join(
        [
            "(deny process-exec)",
            # Claude Code reads its own sign-in from the Keychain with `security`.
            f'(allow process-exec {subs(run)} {itself} (literal "/usr/bin/security"))',
            '(deny file-read-data (subpath "/Users") (subpath "/Volumes"))',
            f'(allow file-read-data {subs({*ours, *run, *state})} {itself} (literal {beside}) (regex #"^{rx}/\\.claude\\.json"))',
        ]
    )


def locked(
    argv: list[str],
    copy: Path,
    tmp: Path,
    socket: Path | None = None,
    home: Path | None = None,
    tools: str | None = None,
) -> list[str]:
    """`argv` inside the lock. `tools`: for a chore, the agent's program: see `only_tools`."""
    if sys.platform == "linux":
        from . import lock_linux

        steering = (_STEERING_FILES, _STEERING_DIRS)
        web = browser.port(Path(home or Path.home()) / ".colleo" / "browser")
        return lock_linux.argv(argv, copy, tmp, socket, home, _STATE, steering, _SECRET, tools, web)
    if sys.platform == "win32":
        from . import lock_windows

        home = Path(os.path.realpath(home or Path.home()))
        steering = (_STEERING_FILES, _STEERING_DIRS)
        return lock_windows.argv(argv, copy, tmp, socket, home, _STATE, steering, _SECRET, tools=tools)
    more = only_tools(tools, home) if tools else ""
    if sys.platform != "darwin" or not os.access(SANDBOX, os.X_OK):
        raise LockUnavailable(
            "colleagues need macOS, Linux or Windows: this computer has no sandbox to keep them in their own copy"
        )
    return [SANDBOX, "-p", "\n".join(filter(None, [profile(copy, tmp, socket, home), more])), *argv]


def child_env(tmp: Path, extra: dict[str, str] | None = None, env: dict[str, str] | None = None) -> dict[str, str]:
    """The user's environment without keys, tokens and ways to push."""
    env = dict(os.environ if env is None else env)
    drop = re.compile(r"KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL|^SSH_|^COLLEO|^CLAUDE|^ANTHROPIC|^OPENAI|^GIT_", re.I)
    out = {k: v for k, v in env.items() if not drop.search(k)}
    # Every push goes to an address that does not exist; merging is Colleo's.
    pairs = [
        ("url.colleo-no-push:.pushInsteadOf", scheme)
        for scheme in ("https://", "http://", "ssh://", "git@", "git://", "/", "file://")
    ]
    pairs += [("credential.helper", ""), ("commit.gpgsign", "false")]
    out["GIT_CONFIG_COUNT"] = str(len(pairs))
    for i, (key, value) in enumerate(pairs):
        out[f"GIT_CONFIG_KEY_{i}"], out[f"GIT_CONFIG_VALUE_{i}"] = key, value
    out.update(GIT_TERMINAL_PROMPT="0", TMPDIR=str(tmp), CLAUDE_CODE_TMPDIR=str(tmp))
    if sys.platform == "win32":  # the Bash of Git for Windows cannot run inside the lock
        out.update(TEMP=str(tmp), TMP=str(tmp), CLAUDE_CODE_USE_POWERSHELL_TOOL="1")
        out["CODEX_SQLITE_HOME"] = str(tmp)  # it makes new files beside its database, which ~/.codex does not take
    out.update(extra or {})
    return out
