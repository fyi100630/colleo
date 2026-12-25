"""Antigravity plan provider: plans through the user's own Antigravity CLI (`agy`).

`antigravity:` (alias `agy:`) runs the Antigravity CLI the user already
installed and signed in with (`agy login`), in Agent Client Protocol (`agy acp`)
server mode over stdio (JSON-RPC 2.0, newline-delimited JSON objects), with a
Quota-Smart Auto Router (`antigravity:auto`, the default) that dynamically
tiers across fast (`gemini-4-hydrogen-low` / `gemini-helium-low`), standard
visual (`gemini-4-carbon-low`), and flagship deep-reasoning (`gemini-4-neon-*`
/ `gemini-4-carbon-high`) models while monitoring live quota fractions from
`agy usage --output-format json`.

Security and credential boundary (identical to `providers/chatgpt.py`):

- `agy` is found in the usual install folders (`~/.local/bin`,
  `~/.gemini/antigravity-cli/bin`, `/opt/homebrew/bin`, `/usr/local/bin`, ...),
  then absolute PATH folders (never empty, relative or current-folder entries),
  or takes an explicit absolute `agy_bin` / `COLLEO_AGY_BIN`. Every candidate
  must pass `trusted_executable` (owned by root or this user, not writable by
  others). Colleo never installs or downloads `agy`.
- Colleo never reads, copies or opens `~/.gemini/antigravity-cli` credential
  files or tokens; `agy` keeps its own sign-in state. Every `agy` process gets
  a trimmed environment with no API keys (`GEMINI_API_KEY` and friends are
  stripped so `agy` always uses the user's Antigravity plan, never a key).
- `agy acp` runs locked down in an isolated workdir containing a zero-tool
  custom agent (`colleo_planner`: `excludeDefaultComponents: true`,
  `commandExecutionPolicy: off`, `tools: []`), `--include-default-customizations=false`,
  `--disable-telemetry`, `--sandbox`, and `mcpServers: []`. This both strips
  ~97% of prompt overhead (saving quota on every turn) and prevents any shell,
  file, browser or MCP tool from mounting. If `agy` ever asks for tool
  permission or emits a tool call, the turn is cancelled and fails closed.
"""

from __future__ import annotations

import asyncio
import base64
import atexit
import json
import os
import re
import subprocess
import sys
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Sequence

from .. import __version__
from . import chatgpt
from .base import Frame, Message, ProviderError, StreamTiming, ToolSpec

AGENT_NAME = "colleo_planner"
AGENT_DEFINITION = f"""---
name: {AGENT_NAME}
description: "Colleo computer-control planner"
excludeDefaultComponents: true
mainAgent: true
subagent: false
commandExecutionPolicy: off
tools: []
---
You are Colleo. Never call tools. Reply with Colleo command lines ONLY: one command per line, no prose, no numbering, no markdown, no code fences.
"""

SIGN_IN_HINT = "Run `agy login` in Terminal and sign in with your Google or Antigravity account."
INSTALL_HINT = (
    "Colleo could not find a trusted Antigravity CLI (`agy`). Install it (see antigravity.google/docs/install), "
    "run `agy login`, or set agy_bin / COLLEO_AGY_BIN to its absolute path."
)

AUTO_PROFILES = frozenset({"", "default", "auto", "auto-balanced", "auto-max", "auto-saver"})
RATE_LIMIT_RE = re.compile(
    r"quota|rate[ _-]?limit|resource[ _-]?exhausted|429|capacity|overloaded|temporarily unavailable",
    re.I,
)
AUTH_REQUIRED_RE = re.compile(r"auth(?:entication)? required|not logged in|unauthenticated|sign in", re.I)

# Signals in Colleo's planner context (`brain/prompt.py`) used by the Auto Router
_TURN_RE = re.compile(r"(?:^|\n)Turn\s+(\d+)(?:\s+of\s+(\d+))?\.", re.I)
_TASK_RE = re.compile(r"(?:^|\n)(?:Task|User asks):\s*(.+?)(?:\n|$)")
_FRICTION_RE = re.compile(
    r"\(refused|\(denied|\(skipped|\(failed|stale_target|ax_focus_failed|not drawn|"
    r"did not change|every line|unreadable|malformed|cannot|error",
    re.I,
)
_DEEP_INTENT_RE = re.compile(
    r"\b(explain|why|how\s+do|how\s+to|compare|summarize|summary|analyze|analyse|debug|troubleshoot|"
    r"fix\s+the|review|calculate|formula|spreadsheet|write\s+a|draft|compose|translate|refactor|"
    r"difference\s+between|figure\s+out|what\s+is\s+wrong|step\s+by\s+step|carefully)\b",
    re.I,
)
_MULTI_STAGE_RE = re.compile(
    r"\b(and\s+then|after\s+that|once\s+(?:it|you|that)|next\s+,|if\s+there|otherwise|unless|finally)\b",
    re.I,
)
_FAST_ACTION_RE = re.compile(
    r"^\s*(open|launch|switch\s+to|focus|click|tap|press|hit|type|enter|scroll|close|minimize|"
    r"zoom|play|pause|mute|unmute|go\s+back|refresh|reload|new\s+tab|next\s+tab|previous\s+tab|search\s+for)\b",
    re.I,
)
_FENCE_LINE_RE = re.compile(r"^\s*```(?:[A-Za-z0-9_-]+)?\s*$")


# ------------------------------------------------------------------ finding the CLI
def _agy_candidate_dirs(home: Path) -> list[str]:
    return [
        str(home / ".local/bin"),
        str(home / ".gemini/antigravity-cli/bin"),
        *chatgpt._candidate_dirs(home),
    ]


def find_agy(config: Any = None, env: dict[str, str] | None = None, home: Path | None = None) -> str | None:
    """Absolute path to a trusted `agy` executable, or None. Never installs."""
    if chatgpt.ownership_issue():
        return None
    env = os.environ if env is None else env
    explicit = (getattr(config, "agy_bin", "") or env.get("COLLEO_AGY_BIN") or "").strip()
    if explicit:
        p = os.path.expanduser(explicit)
        return chatgpt.trusted_executable(p) if os.path.isabs(p) else None
    base_home = home or Path.home()
    seen: set[str] = set()
    for folder in [*_agy_candidate_dirs(base_home), *chatgpt._path_dirs(env)]:
        if folder in seen or not chatgpt._safe_owner(Path(folder)):
            continue
        seen.add(folder)
        found = chatgpt.find_in(folder, "agy")
        if found:
            return found
    return None


# On Linux agy keeps its sign-in in the keyring, which is on the session bus. A
# colleague's lock hides that bus, for whoever is on it can run anything. When agy
# does not reach the keyring it keeps the sign-in in a file of its own in ~/.gemini,
# as Codex and Claude Code do. So Colleo always runs it that way: what it says about
# the sign-in is then also true for a colleague.
NO_KEYRING = "unix:path=/dev/null"


def child_env(agy: str, env: dict[str, str] | None = None, home: Path | None = None) -> dict[str, str]:
    """Trimmed environment for `agy`: no API keys, no ambient ANTIGRAVITY_* vars."""
    out = chatgpt.child_env(agy, env=env, home=home)
    agi_bin = str((home or Path.home()) / ".gemini/antigravity-cli/bin")
    if os.path.isdir(agi_bin) and chatgpt._safe_owner(Path(agi_bin)):
        parts = out.get("PATH", "").split(os.pathsep) if out.get("PATH") else []
        if agi_bin not in parts:
            out["PATH"] = os.pathsep.join([agi_bin, *parts])
    if sys.platform == "linux":
        out["DBUS_SESSION_BUS_ADDRESS"] = NO_KEYRING
    return out


def _run(argv: list[str], timeout: float = 12) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=timeout,
            stdin=subprocess.DEVNULL,
            env=child_env(argv[0]),
            cwd=str(Path.home()),
        )
    except (OSError, subprocess.SubprocessError):
        return None


def login_status(agy: str, run: Callable[..., Any] = _run) -> str:
    """`signed-in`, `signed-out`, or `unknown` from `agy login --status`."""
    r = run([agy, "login", "--status"])
    if r is None:
        return "unknown"
    return "signed-in" if r.returncode == 0 else "signed-out"


# ------------------------------------------------------------------ quota monitor
@dataclass(frozen=True)
class QuotaSnapshot:
    """Normalized remaining fractions (0.0..1.0) from `agy usage --output-format json`.
    Contains percentages and reset timestamps only; never account identifiers."""

    gemini_weekly: float | None = None
    gemini_5h: float | None = None
    claude_weekly: float | None = None
    claude_5h: float | None = None
    gemini_weekly_reset: str = ""
    gemini_5h_reset: str = ""
    claude_weekly_reset: str = ""
    fetched_at: float = 0.0

    @property
    def gemini_min(self) -> float | None:
        vals = [v for v in (self.gemini_weekly, self.gemini_5h) if v is not None]
        return min(vals) if vals else None

    @property
    def gemini_exhausted(self) -> bool:
        m = self.gemini_min
        return m is not None and m <= 0.0

    @property
    def next_gemini_reset(self) -> str:
        if self.gemini_5h is not None and self.gemini_5h <= 0.0 and self.gemini_5h_reset:
            return self.gemini_5h_reset
        if self.gemini_weekly is not None and self.gemini_weekly <= 0.0 and self.gemini_weekly_reset:
            return self.gemini_weekly_reset
        return self.gemini_5h_reset or self.gemini_weekly_reset

    def summary_line(self) -> str:
        parts = []
        if self.gemini_5h is not None:
            parts.append(f"5h {round(self.gemini_5h * 100)}%")
        if self.gemini_weekly is not None:
            parts.append(f"weekly {round(self.gemini_weekly * 100)}%")
        return ", ".join(parts) if parts else "quota available"


def parse_usage_json(raw: str) -> QuotaSnapshot | None:
    """Extract normalized quota bucket fractions from `agy usage --output-format json`."""
    start = raw.find("{")
    if start < 0:
        return None
    try:
        obj = json.loads(raw[start:])
    except ValueError:
        return None
    if not isinstance(obj, dict):
        return None
    groups = ((obj.get("command") or {}).get("data") or {}).get("groups")
    if not isinstance(groups, list):
        return None
    gw = g5 = cw = c5 = None
    gw_r = g5_r = cw_r = ""
    for g in groups:
        if not isinstance(g, dict):
            continue
        gname = str(g.get("name") or "").lower()
        buckets = g.get("buckets")
        if not isinstance(buckets, list):
            continue
        for b in buckets:
            if not isinstance(b, dict) or b.get("disabled") is True:
                continue
            bid = str(b.get("id") or "").lower()
            win = str(b.get("window") or "").lower()
            frac = b.get("remaining_fraction")
            val = float(frac) if isinstance(frac, (int, float)) and not isinstance(frac, bool) else None
            if val is not None:
                val = max(0.0, min(1.0, val))
            reset = str(b.get("reset_time") or "")
            if "gemini" in bid or "gemini" in gname:
                if win == "weekly" or "weekly" in bid:
                    gw, gw_r = val, reset
                elif win == "5h" or "5h" in bid:
                    g5, g5_r = val, reset
            elif "3p" in bid or "claude" in gname:
                if win == "weekly" or "weekly" in bid:
                    cw, cw_r = val, reset
                elif win == "5h" or "5h" in bid:
                    c5 = val
    if all(v is None for v in (gw, g5, cw, c5)):
        return None
    return QuotaSnapshot(
        gemini_weekly=gw,
        gemini_5h=g5,
        claude_weekly=cw,
        claude_5h=c5,
        gemini_weekly_reset=gw_r,
        gemini_5h_reset=g5_r,
        claude_weekly_reset=cw_r,
        fetched_at=time.monotonic(),
    )


async def fetch_quota_async(agy: str, timeout: float = 10.0) -> QuotaSnapshot | None:
    """Non-blocking `agy usage --output-format json` probe."""
    try:
        proc = await asyncio.create_subprocess_exec(
            agy,
            "usage",
            "--output-format",
            "json",
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env=child_env(agy),
            cwd=str(Path.home()),
        )
    except OSError:
        return None
    try:
        async with asyncio.timeout(timeout):
            out, _ = await proc.communicate()
    except (TimeoutError, OSError):
        try:
            proc.kill()
            await proc.wait()
        except ProcessLookupError:
            pass
        return None
    if proc.returncode != 0:
        return None
    return parse_usage_json(out[: 128 * 1024].decode("utf-8", "replace"))


class QuotaCache:
    """Per-binary non-blocking quota cache so routing never stalls a planner turn."""

    def __init__(self, ttl_s: float = 180.0):
        self.ttl_s = ttl_s
        self._snapshots: dict[str, QuotaSnapshot] = {}
        self._inflight: dict[str, asyncio.Task] = {}

    def get(self, agy: str | None) -> QuotaSnapshot | None:
        if not agy:
            return None
        snap = self._snapshots.get(agy)
        now = time.monotonic()
        if snap is None or (now - snap.fetched_at) >= self.ttl_s:
            self.refresh_background(agy)
        return snap

    def set(self, agy: str, snapshot: QuotaSnapshot) -> None:
        self._snapshots[agy] = snapshot

    def refresh_background(self, agy: str) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        task = self._inflight.get(agy)
        if task is not None and not task.done():
            return

        async def _job() -> None:
            snap = await fetch_quota_async(agy)
            if snap is not None:
                self._snapshots[agy] = snap

        t = loop.create_task(_job())
        self._inflight[agy] = t
        t.add_done_callback(lambda _: self._inflight.pop(agy, None))


QUOTA_CACHE = QuotaCache()


# ------------------------------------------------------------------ Auto Router
@dataclass(frozen=True)
class RouteDecision:
    """Which Antigravity model was chosen for a turn, and why."""

    tier: str  # "pinned" | "fast" | "standard" | "deep"
    reason: str
    candidates: tuple[str, ...]

    @property
    def primary(self) -> str:
        return self.candidates[0]


def classify_turn(messages: Sequence[Message], images: Sequence[Frame]) -> tuple[str, str]:
    """Classify a planner turn into ('fast' | 'standard' | 'deep', reason)."""
    user_text = "\n".join(m.content for m in messages if m.role != "system" and m.content)
    sys_text = "\n".join(m.content for m in messages if m.role == "system" and m.content)

    # 1. Guide mode teaches with full markdown cards + spatial callouts -> deep
    if "Mode: guide." in user_text or "Colleo in Guide mode" in sys_text:
        return "deep", "guide_mode"

    # 2. Mid-task friction / zoom-inspect / stuck turns -> automatic self-healing escalation!
    if len(images) > 1:
        return "deep", "inspect_zoom"
    for line in user_text.splitlines():
        if line.startswith(("Feedback:", "Confirmed commands:")) and _FRICTION_RE.search(line):
            return "deep", "recovery_escalation"
    turn_m = _TURN_RE.search(user_text)
    turn_num = int(turn_m.group(1)) if turn_m else 1
    if turn_num >= 8:
        return "standard", f"multi_turn_{turn_num}"
    if turn_num == 3:
        return "standard", "turn_3_progress"

    # 3. Inspect task complexity
    task_m = _TASK_RE.search(user_text)
    task = (task_m.group(1) if task_m else user_text).strip()
    words = task.split()

    if _DEEP_INTENT_RE.search(task):
        return "deep", "analytical_task"
    if _MULTI_STAGE_RE.search(task) or len(words) >= 20 or task.count(",") >= 3:
        return "deep" if len(words) >= 24 else "standard", "multi_step_task"

    has_elements = "Elements (accessibility" in user_text
    if len(words) <= 10 and _FAST_ACTION_RE.search(task):
        # With an AX element table, `#N` actions need zero pixel-hunting; simple
        # app opens / key shortcuts / direct clicks are also routine for Tier 1.
        if has_elements or len(words) <= 6 or task.lower().startswith(("open ", "press ", "scroll ", "close ")):
            return "fast", "direct_ui_action"
    if turn_num == 2 and has_elements and len(words) <= 12:
        return "fast", "ax_followup"

    return "standard", "visual_grounding"


# Tier chains ordered from best fit to universal fallback (Helium & Hydrogen are on every plan).
_CHAINS: dict[str, dict[str, tuple[str, ...]]] = {
    "abundant": {
        "fast": ("gemini-4-hydrogen-low", "gemini-helium-low", "gemini-4-carbon-low"),
        "standard": ("gemini-4-carbon-low", "gemini-helium-medium", "gemini-4-hydrogen-medium", "gemini-helium-low"),
        "deep": (
            "gemini-4-neon-medium",
            "gemini-4-carbon-high",
            "gemini-4-neon-high",
            "gemini-helium-high",
            "gemini-4-hydrogen-high",
        ),
        "deep_recovery": (
            "gemini-4-neon-high",
            "gemini-4-neon-medium",
            "gemini-4-carbon-high",
            "gemini-helium-high",
            "gemini-4-hydrogen-high",
        ),
    },
    "conserving": {
        "fast": ("gemini-4-hydrogen-low", "gemini-helium-low"),
        "standard": ("gemini-helium-low", "gemini-4-hydrogen-medium", "gemini-4-carbon-low"),
        "deep": ("gemini-4-carbon-low", "gemini-4-neon-low", "gemini-helium-medium", "gemini-4-hydrogen-high"),
        "deep_recovery": (
            "gemini-4-neon-medium",
            "gemini-4-carbon-high",
            "gemini-helium-high",
            "gemini-4-hydrogen-high",
        ),
    },
    "critical": {
        "fast": ("gemini-4-hydrogen-low", "gemini-helium-low"),
        "standard": ("gemini-4-hydrogen-low", "gemini-helium-low"),
        "deep": ("gemini-helium-medium", "gemini-4-carbon-low", "gemini-4-hydrogen-medium", "gemini-4-hydrogen-low"),
        "deep_recovery": ("gemini-4-carbon-low", "gemini-helium-medium", "gemini-4-hydrogen-medium"),
    },
    "max": {
        "fast": ("gemini-4-carbon-low", "gemini-helium-medium", "gemini-4-hydrogen-medium"),
        "standard": ("gemini-4-carbon-high", "gemini-4-neon-medium", "gemini-helium-high", "gemini-4-hydrogen-high"),
        "deep": ("gemini-4-neon-high", "gemini-4-carbon-high", "gemini-helium-xhigh", "gemini-4-hydrogen-xhigh"),
        "deep_recovery": ("gemini-4-neon-xhigh", "gemini-4-neon-high", "gemini-4-carbon-high", "gemini-helium-xhigh"),
    },
    "saver": {
        "fast": ("gemini-4-hydrogen-low", "gemini-helium-low"),
        "standard": ("gemini-4-hydrogen-low", "gemini-helium-low"),
        "deep": ("gemini-helium-low", "gemini-4-hydrogen-medium", "gemini-4-carbon-low"),
        "deep_recovery": ("gemini-4-carbon-low", "gemini-helium-medium", "gemini-4-hydrogen-medium"),
    },
}


def route_turn(
    requested: str,
    messages: Sequence[Message],
    images: Sequence[Frame],
    *,
    available_models: set[str] | None = None,
    quota: QuotaSnapshot | None = None,
) -> RouteDecision:
    """Choose the ordered candidate model chain for this turn."""
    norm = requested.strip().lower()
    if norm not in AUTO_PROFILES:
        return RouteDecision(tier="pinned", reason="user_selected", candidates=(requested.strip(),))

    tier, why = classify_turn(messages, images)
    rem = quota.gemini_min if quota is not None else None

    if norm == "auto-saver":
        band = "saver"
    elif norm == "auto-max":
        band = "conserving" if (rem is not None and rem < 0.12) else "max"
    else:
        if rem is None or rem >= 0.30:
            band = "abundant"
        elif rem >= 0.12:
            band = "conserving"
        else:
            band = "critical"

    chain_key = "deep_recovery" if (tier == "deep" and why in ("recovery_escalation", "inspect_zoom")) else tier
    raw_chain = _CHAINS[band][chain_key]

    if available_models:
        filtered = tuple(m for m in raw_chain if m in available_models)
        if not filtered:
            # Fall back to any Gemini model the account exposes, preferring helium/hydrogen
            gemini_avail = sorted(m for m in available_models if m.startswith("gemini-"))
            filtered = tuple(gemini_avail) if gemini_avail else tuple(sorted(available_models))
    else:
        filtered = raw_chain

    quota_note = f",quota={round(rem * 100)}%" if rem is not None else ""
    return RouteDecision(tier=tier, reason=f"{why},band={band}{quota_note}", candidates=filtered)


# ------------------------------------------------------------------ workdir & transport
def ensure_workdir(workdir: str) -> str:
    """Create the isolated workdir with the zero-tool `colleo_planner` agent."""
    root = Path(workdir)
    agents = root / ".agents" / "agents"
    agents.mkdir(mode=0o700, parents=True, exist_ok=True)
    agent_file = agents / f"{AGENT_NAME}.md"
    if not agent_file.is_file() or agent_file.read_text(encoding="utf-8") != AGENT_DEFINITION:
        agent_file.write_text(AGENT_DEFINITION, encoding="utf-8")
        try:
            agent_file.chmod(0o600)
        except OSError:
            pass
    return str(root)


def launch_argv(agy: str) -> list[str]:
    return [
        agy,
        "acp",
        "--agent",
        AGENT_NAME,
        "--include-default-customizations=false",
        "--disable-telemetry",
        "--sandbox",
    ]


_LIVE_PIDS: set[int] = set()


@atexit.register
def _kill_leftovers() -> None:
    for pid in list(_LIVE_PIDS):
        try:
            os.kill(pid, 15)
        except OSError:
            pass


class ACPProcessTransport(chatgpt.Transport):
    """Runs `agy acp` as a child process and speaks JSON-RPC 2.0 on its stdio."""

    def __init__(self, argv: list[str], cwd: str | None = None, env: dict[str, str] | None = None):
        self.argv, self.cwd = argv, cwd
        self.env = child_env(argv[0]) if env is None else env
        self.proc: asyncio.subprocess.Process | None = None
        self._err: deque[str] = deque(maxlen=20)
        self._err_task: asyncio.Task | None = None

    async def start(self) -> None:
        try:
            self.proc = await asyncio.create_subprocess_exec(
                *self.argv,
                cwd=self.cwd,
                env=self.env,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                limit=32 * 1024 * 1024,
            )
        except OSError as exc:
            raise ProviderError(f"could not start the Antigravity CLI ({exc.strerror or exc})") from exc
        _LIVE_PIDS.add(self.proc.pid)
        self._err_task = asyncio.create_task(self._drain_stderr())

    async def _drain_stderr(self) -> None:
        assert self.proc and self.proc.stderr
        while line := await self.proc.stderr.readline():
            self._err.append(line.decode("utf-8", "replace").rstrip())

    def stderr_tail(self) -> str:
        return " | ".join(list(self._err)[-3:])[-400:]

    async def send(self, msg: dict) -> None:
        if not self.proc or not self.proc.stdin or self.proc.stdin.is_closing():
            raise ProviderError("the Antigravity CLI is not running")
        payload = {"jsonrpc": "2.0", **msg} if "jsonrpc" not in msg else msg
        self.proc.stdin.write((json.dumps(payload, separators=(",", ":")) + "\n").encode())
        try:
            await self.proc.stdin.drain()
        except (BrokenPipeError, ConnectionResetError) as exc:
            raise ProviderError("the Antigravity CLI closed its input") from exc

    async def recv(self) -> dict | None:
        assert self.proc and self.proc.stdout
        while True:
            try:
                line = await self.proc.stdout.readline()
            except (ValueError, asyncio.LimitOverrunError):
                continue
            if not line:
                return None
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if isinstance(msg, dict):
                return msg

    async def close(self) -> None:
        p = self.proc
        if p is None:
            return
        if p.returncode is None:
            try:
                if p.stdin and not p.stdin.is_closing():
                    p.stdin.close()
                async with asyncio.timeout(2):
                    await p.wait()
            except (TimeoutError, ProcessLookupError, OSError):
                try:
                    p.kill()
                    await p.wait()
                except ProcessLookupError:
                    pass
        _LIVE_PIDS.discard(p.pid)
        if self._err_task:
            self._err_task.cancel()


def agy_error(prefix: str, err: Any, model: str | None = None) -> str:
    raw = str((err.get("message") if isinstance(err, dict) else err) or "unknown").strip()
    if AUTH_REQUIRED_RE.search(raw):
        return f"{prefix}: the Antigravity CLI is not signed in. {SIGN_IN_HINT}"
    out = f"{prefix}: {raw[:300]}"
    if model and ("not recognized" in raw.lower() or "unknown model" in raw.lower() or "not available" in raw.lower()):
        out += f' (asked for "{model[:80]}"; use "auto" to pick from your Antigravity plan automatically).'
    return out


class AntigravityClient:
    """JSON-RPC 2.0 client for `agy acp`."""

    def __init__(self, transport: chatgpt.Transport):
        self.t = transport
        self._next = 0
        self._pending: dict[Any, asyncio.Future] = {}
        self._sessions: dict[str, asyncio.Queue] = {}
        self._reader: asyncio.Task | None = None
        self.closed = False
        self.available_models: set[str] = set()
        self.loop = asyncio.get_running_loop()

    async def start(self) -> None:
        self._reader = asyncio.create_task(self._read_loop())
        await self.request(
            "initialize",
            {
                "protocolVersion": 1,
                "clientCapabilities": {},
                "clientInfo": {"name": "colleo", "version": __version__},
            },
            timeout=30,
        )

    async def _read_loop(self) -> None:
        try:
            while (msg := await self.t.recv()) is not None:
                if "method" in msg:
                    params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
                    sid = params.get("sessionId") if isinstance(params, dict) else None
                    q = self._sessions.get(sid) if isinstance(sid, str) else None
                    if "id" in msg:
                        # Server request (e.g. session/request_permission, fs/*, terminal/*):
                        # always deny/cancel immediately and notify the session so it fails closed.
                        await self._deny_server_request(msg)
                        if q is not None:
                            q.put_nowait({"_denied_request": msg.get("method") or "tool"})
                    elif q is not None:
                        q.put_nowait(msg)
                elif "id" in msg:
                    fut = self._pending.pop(msg["id"], None)
                    if fut and not fut.done():
                        fut.set_result(msg)
        except ProviderError:
            pass
        finally:
            self.closed = True
            tail = self.t.stderr_tail()
            gone = ProviderError("the Antigravity CLI stopped" + (f": {tail}" if tail else ""))
            for fut in self._pending.values():
                if not fut.done():
                    fut.set_exception(gone)
            self._pending.clear()
            for q in self._sessions.values():
                q.put_nowait(None)

    async def _deny_server_request(self, msg: dict) -> None:
        method = msg.get("method")
        if method == "session/request_permission":
            body: dict[str, Any] = {"jsonrpc": "2.0", "id": msg["id"], "result": {"outcome": {"outcome": "cancelled"}}}
        else:
            body = {
                "jsonrpc": "2.0",
                "id": msg["id"],
                "error": {"code": -32601, "message": "tools are disabled by Colleo"},
            }
        try:
            await self.t.send(body)
        except ProviderError:
            pass

    async def request(self, method: str, params: dict, timeout: float = 60, model: str | None = None) -> Any:
        if self.closed:
            raise ProviderError("the Antigravity CLI is not running")
        self._next += 1
        rid = self._next
        fut = asyncio.get_running_loop().create_future()
        self._pending[rid] = fut
        await self.t.send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        try:
            async with asyncio.timeout(timeout):
                msg = await fut
        except TimeoutError as exc:
            self._pending.pop(rid, None)
            raise ProviderError(f"the Antigravity CLI did not answer {method} in {timeout:.0f} s") from exc
        if "error" in msg:
            raise ProviderError(agy_error(f"Antigravity {method} failed", msg["error"], model))
        return msg.get("result")

    async def notify(self, method: str, params: dict) -> None:
        if not self.closed:
            try:
                await self.t.send({"jsonrpc": "2.0", "method": method, "params": params})
            except ProviderError:
                pass

    def subscribe(self, session_id: str) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue()
        self._sessions[session_id] = q
        if self.closed:
            q.put_nowait(None)
        return q

    def unsubscribe(self, session_id: str) -> None:
        self._sessions.pop(session_id, None)

    async def start_session(self, cwd: str) -> tuple[str, str | None]:
        """Return a pre-warmed ACP session if available, else open a fresh one."""
        warm_task = getattr(self, "_warm_session_task", None)
        if warm_task is not None:
            self._warm_session_task = None
            try:
                sid, model = await warm_task
                if sid:
                    return sid, model
            except Exception:
                pass
        started = await self.request("session/new", {"cwd": cwd, "mcpServers": []}, timeout=30)
        session_id = str((started or {}).get("sessionId") or "")
        if not session_id:
            raise ProviderError("Antigravity session/new returned no sessionId")
        avail = ((started or {}).get("models") or {}).get("availableModels")
        if isinstance(avail, list):
            names = {str(m.get("modelId")) for m in avail if isinstance(m, dict) and m.get("modelId")}
            if names:
                self.available_models = names
        cur = ((started or {}).get("models") or {}).get("currentModelId")
        return session_id, (str(cur) if cur else None)

    def prewarm_session(self, cwd: str) -> None:
        """Open the next turn's fresh ACP session in the background to cut turn latency."""
        if self.closed:
            return
        existing = getattr(self, "_warm_session_task", None)
        if existing is not None and not existing.done():
            return

        async def _create() -> tuple[str, str | None]:
            started = await self.request("session/new", {"cwd": cwd, "mcpServers": []}, timeout=30)
            session_id = str((started or {}).get("sessionId") or "")
            avail = ((started or {}).get("models") or {}).get("availableModels")
            if isinstance(avail, list):
                names = {str(m.get("modelId")) for m in avail if isinstance(m, dict) and m.get("modelId")}
                if names:
                    self.available_models = names
            cur = ((started or {}).get("models") or {}).get("currentModelId")
            return session_id, (str(cur) if cur else None)

        try:
            self._warm_session_task = asyncio.get_running_loop().create_task(_create())
        except RuntimeError:
            pass

    async def close(self) -> None:
        self.closed = True
        warm_task = getattr(self, "_warm_session_task", None)
        if warm_task is not None:
            warm_task.cancel()
            self._warm_session_task = None
        await self.t.close()
        if self._reader:
            self._reader.cancel()


_CLIENTS: dict[tuple[tuple[str, ...], str], AntigravityClient] = {}
_LOCKS: dict[tuple[tuple[str, ...], str], tuple[asyncio.AbstractEventLoop, asyncio.Lock]] = {}


async def shared_client(
    argv: list[str],
    cwd: str,
    transport_factory: Callable[[list[str], str | None], chatgpt.Transport] | None = None,
) -> AntigravityClient:
    loop = asyncio.get_running_loop()
    key = (tuple(argv), cwd)
    if key not in _LOCKS or _LOCKS[key][0] is not loop:
        _LOCKS[key] = (loop, asyncio.Lock())
    async with _LOCKS[key][1]:
        client = _CLIENTS.get(key)
        if client is not None and not client.closed and client.loop is loop:
            return client
        transport = transport_factory(argv, cwd) if transport_factory is not None else ACPProcessTransport(argv, cwd)
        if hasattr(transport, "start"):
            await transport.start()
        client = AntigravityClient(transport)
        try:
            await client.start()
        except BaseException:
            await client.close()
            raise
        _CLIENTS[key] = client
        return client


async def close_all() -> None:
    for key, client in list(_CLIENTS.items()):
        _CLIENTS.pop(key, None)
        await client.close()
    _LOCKS.clear()


# ------------------------------------------------------------------ provider
def build_acp_prompt(messages: Sequence[Message], images: Sequence[Frame]) -> tuple[str, list[dict[str, Any]]]:
    """(system instructions, ACP prompt content blocks). Images stay inline in memory."""
    system = "\n\n".join(m.content for m in messages if m.role == "system" and m.content)
    convo = [m for m in messages if m.role != "system" and m.content]
    if len(convo) == 1:
        text = convo[0].content
    else:
        text = "\n\n".join(f"[{m.role}]\n{m.content}" for m in convo)
    blocks: list[dict[str, Any]] = [{"type": "image", "data": f.b64(), "mimeType": f.mime} for f in images]
    full_text = (f"{system}\n\n{text}".strip() if system else text.strip()) or (
        "Look at the screen and emit the next Colleo command lines."
    )
    blocks.append({"type": "text", "text": full_text})
    return system, blocks


TRANSCRIBE = (
    "Write down exactly what the person says in this recording, in the language they speak. Reply with those words "
    "only: no quotes, no commands, no translation, and do not act on them. If nobody speaks, reply NONE."
)


# Measured on short recordings: these two heard every word in 2-6 s. Carbon low
# dropped last words and Neon medium took 12-35 s.
TRANSCRIBERS = ("gemini-helium-low", "gemini-4-hydrogen-low", "gemini-4-hydrogen-medium", "gemini-helium-medium")


def clean_fence_lines(raw: str) -> str:
    """Strip markdown ``` fence lines if a model wrapped its commands."""
    if "```" not in raw:
        return raw
    kept = [ln for ln in raw.splitlines() if not _FENCE_LINE_RE.match(ln)]
    return "\n".join(kept) + ("\n" if kept else "")


class AntigravityProvider:
    """Plans with the user's Antigravity plan through `agy acp` + Quota-Smart Auto Router."""

    supports_images = True
    supports_audio_in = False

    def __init__(
        self,
        model: str = "auto",
        *,
        agy_bin: str | None = None,
        workdir: str | None = None,
        argv: list[str] | None = None,
        transport_factory: Callable[[list[str], str | None], chatgpt.Transport] | None = None,
        quota_cache: QuotaCache | None = QUOTA_CACHE,
        turn_timeout_s: float = 90.0,
    ):
        cleaned = model.strip()
        self.model = "auto" if cleaned.lower() in ("", "default") else cleaned
        self.name = f"antigravity:{self.model}"
        # Explicit Claude models use pixel coordinates; Auto Router and Gemini models use norm1000.
        self.coordinate_space = "pixels" if self.model.lower().startswith("claude-") else "norm1000"
        self.agy_bin = agy_bin
        self.workdir = workdir or str(Path.home() / ".colleo" / "antigravity-workdir")
        self._argv = argv
        self._factory = transport_factory
        self._quota_cache = quota_cache
        self.turn_timeout_s = turn_timeout_s
        self.timing = StreamTiming()
        self.last_routed_model: str = ""
        self.last_route_reason: str = ""

    def _prepare(self) -> tuple[list[str], str]:
        cwd = ensure_workdir(self.workdir)
        if self._argv is None:
            if not self.agy_bin:
                raise ProviderError(chatgpt.ownership_issue() or INSTALL_HINT)
            state = login_status(self.agy_bin)
            if state == "signed-out":
                raise ProviderError(f"the Antigravity CLI is not signed in. {SIGN_IN_HINT}")
            self._argv = launch_argv(self.agy_bin)
        return self._argv, cwd

    async def _client(self) -> tuple[AntigravityClient, str]:
        argv, cwd = await asyncio.to_thread(self._prepare)
        client = await shared_client(argv, cwd, self._factory)
        return client, cwd

    async def warm(self) -> None:
        """Start `agy acp`, pre-warm one ACP session, and kick off a background quota check."""
        client, cwd = await self._client()
        client.prewarm_session(cwd)
        if self._quota_cache is not None and self.agy_bin:
            self._quota_cache.refresh_background(self.agy_bin)

    async def transcribe(self, pcm: bytes, rate: int) -> str:
        """What was said in a recording: the plan's model hears the audio itself."""
        from ..audio.stt import pcm_to_wav

        audio = {"type": "audio", "data": base64.b64encode(pcm_to_wav(pcm, rate)).decode(), "mimeType": "audio/wav"}
        text = ""
        async for part in self.stream([Message("user", TRANSCRIBE)], audio=audio):
            text += part
        text = " ".join(text.split())
        return "" if text.strip("[]().").upper() == "NONE" else text

    async def stream(
        self,
        messages: list[Message],
        *,
        images: Sequence[Frame] = (),
        tools: Sequence[ToolSpec] = (),
        max_tokens: int = 800,
        audio: dict[str, Any] | None = None,
    ) -> AsyncIterator[str]:
        self.timing = StreamTiming()
        client, cwd = await self._client()
        quota = self._quota_cache.get(self.agy_bin) if self._quota_cache is not None else None
        if quota is not None and quota.gemini_exhausted and not self.model.lower().startswith("claude-"):
            reset = f" (resets at {quota.next_gemini_reset})" if quota.next_gemini_reset else ""
            raise ProviderError(f"Antigravity Gemini quota is currently at 0%{reset}.")

        _, prompt_blocks = build_acp_prompt(messages, images)
        if audio is not None:
            prompt_blocks.insert(0, audio)

        # Take a pre-warmed ephemeral ACP session (or open one) so `available_models` is populated.
        session_id, current_model = await client.start_session(cwd)

        decision = route_turn(
            self.model,
            messages,
            images,
            available_models=client.available_models or None,
            quota=quota,
        )
        candidates = list(decision.candidates)
        if audio is not None:
            known = client.available_models
            candidates = [m for m in TRANSCRIBERS if not known or m in known] or candidates
        last_exc: ProviderError | None = None

        for idx, chosen_model in enumerate(candidates):
            if idx > 0:
                # Previous candidate hit a rate-limit/capacity blip before emitting text: try fallback session.
                started = await client.request("session/new", {"cwd": cwd, "mcpServers": []}, timeout=30)
                session_id = str((started or {}).get("sessionId") or "")
                if not session_id:
                    raise ProviderError("Antigravity session/new returned no sessionId")
                current_model = None

            self.last_routed_model = chosen_model
            self.last_route_reason = decision.reason
            queue = client.subscribe(session_id)
            prompt_task: asyncio.Task | None = None
            finished = False
            emitted = False
            buf = ""
            try:
                if current_model != chosen_model:
                    await client.request(
                        "session/set_model",
                        {"sessionId": session_id, "modelId": chosen_model},
                        timeout=20,
                        model=chosen_model,
                    )
                self.timing.mark_headers()
                prompt_task = asyncio.create_task(
                    client.request(
                        "session/prompt",
                        {"sessionId": session_id, "prompt": prompt_blocks},
                        timeout=self.turn_timeout_s,
                        model=chosen_model,
                    )
                )
                deadline = asyncio.get_running_loop().time() + self.turn_timeout_s

                while True:
                    if prompt_task.done() and queue.empty():
                        break
                    remaining = deadline - asyncio.get_running_loop().time()
                    if remaining <= 0:
                        raise TimeoutError
                    get_task = asyncio.create_task(queue.get())
                    done_set, _ = await asyncio.wait(
                        {prompt_task, get_task},
                        timeout=remaining,
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    if not done_set:
                        get_task.cancel()
                        raise TimeoutError
                    if get_task not in done_set:
                        get_task.cancel()
                        if queue.empty():
                            break
                        continue
                    msg = get_task.result()
                    if msg is None:
                        tail = client.t.stderr_tail()
                        raise ProviderError("the Antigravity CLI stopped mid-turn" + (f": {tail}" if tail else ""))
                    if "_denied_request" in msg:
                        raise ProviderError(
                            f"Antigravity asked for {msg['_denied_request']}, which Colleo does not allow; the step was stopped"
                        )
                    update = ((msg.get("params") or {}).get("update")) if isinstance(msg.get("params"), dict) else None
                    if not isinstance(update, dict):
                        continue
                    kind = update.get("sessionUpdate")
                    if kind in ("tool_call", "tool_call_update"):
                        raise ProviderError("Antigravity started a tool call, which Colleo does not allow")
                    if kind == "agent_message_chunk":
                        content = update.get("content")
                        chunk = str(content.get("text") or "") if isinstance(content, dict) else ""
                        if chunk:
                            self.timing.mark_token()
                            buf += chunk
                            # Stream complete lines immediately while filtering ``` fences
                            while "\n" in buf:
                                line, buf = buf.split("\n", 1)
                                if not _FENCE_LINE_RE.match(line):
                                    emitted = True
                                    yield line + "\n"
                    elif kind == "usage_update":
                        tu = (((update.get("_meta") or {}).get("antigravity") or {}).get("turnUsage")) or {}
                        if isinstance(tu, dict):
                            self.timing.input_tokens = tu.get("inputTokens", self.timing.input_tokens)
                            self.timing.output_tokens = tu.get("outputTokens", self.timing.output_tokens)

                result = await prompt_task
                finished = True
                if isinstance(result, dict) and isinstance(result.get("usage"), dict):
                    u = result["usage"]
                    self.timing.input_tokens = u.get("inputTokens", self.timing.input_tokens)
                    self.timing.output_tokens = u.get("outputTokens", self.timing.output_tokens)
                if buf.strip() and not _FENCE_LINE_RE.match(buf):
                    emitted = True
                    yield clean_fence_lines(buf if buf.endswith("\n") else buf + "\n")
                client.prewarm_session(cwd)
                return
            except TimeoutError as exc:
                raise ProviderError(f"the Antigravity turn took longer than {self.turn_timeout_s:.0f} s") from exc
            except ProviderError as exc:
                last_exc = exc
                can_fallback = not emitted and idx + 1 < len(candidates) and RATE_LIMIT_RE.search(str(exc)) is not None
                if not can_fallback:
                    raise
            finally:
                client.unsubscribe(session_id)
                if prompt_task is not None and not prompt_task.done():
                    prompt_task.cancel()
                    prompt_task.add_done_callback(lambda t: t.cancelled() or t.exception())
                if not finished and not client.closed:
                    await client.notify("session/cancel", {"sessionId": session_id})
                if not client.closed:
                    try:
                        close_task = asyncio.ensure_future(
                            client.request("session/close", {"sessionId": session_id}, timeout=5)
                        )
                        close_task.add_done_callback(lambda t: t.cancelled() or t.exception())
                    except RuntimeError:
                        pass
                self.timing.mark_done()

        if last_exc is not None:
            raise last_exc


def create(model: str, config: Any) -> AntigravityProvider:
    data_dir = Path(getattr(config, "data_dir", "") or Path.home() / ".colleo").expanduser()
    profile = getattr(config, "agy_router", "") or ""
    chosen = model or profile or "auto"
    return AntigravityProvider(
        chosen,
        agy_bin=find_agy(config),
        workdir=str(data_dir / "antigravity-workdir"),
    )
