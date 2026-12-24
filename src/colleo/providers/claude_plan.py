"""RISKY connection to a Claude plan: the official Claude Code, unchanged and
with the user's own sign-in, only answers; Colleo runs the loop itself.

This is faster than handing Claude Code the whole chore (server/chores.py, the
STABLE connection), because each step is one short answer. Anthropic's terms do
not clearly allow an app to use a Claude plan this way, so it works only after
the user turned on the switch marked RISKY (`COLLEO_RISKY_CLAUDE=1`).

- Colleo never reads, copies or sends the sign-in: `claude` keeps it.
- API keys are taken out of its environment, so it uses the plan, never a key.
- It runs with no tools, no MCP servers, no settings and no saved session. One
  conversation stays open for the steps of a chore, which makes a step quick.
"""

from __future__ import annotations

import asyncio
import atexit
import json
import os
import signal
import tempfile
from contextlib import suppress
from dataclasses import dataclass
from typing import Any, AsyncIterator, Sequence

from . import chatgpt
from .base import Frame, Message, ProviderError, StreamTiming, ToolSpec

DEFAULT_MODEL = "haiku"
SILENT_S = 60.0
IDLE_S = 60.0  # an open conversation waits this long for the next step
SIGKILL = getattr(signal, "SIGKILL", signal.SIGTERM)  # Windows has none
TURNS = 10  # then a new one: every step adds a picture
LINE_LIMIT = 32 << 20


def argv(exe: str, model: str, system: str) -> list[str]:
    a = [exe, "-p", "--model", model, "--input-format", "stream-json", "--output-format", "stream-json"]
    a += ["--verbose", "--include-partial-messages", "--tools", "", "--strict-mcp-config", "--setting-sources", ""]
    return [*a, "--no-session-persistence", "--system-prompt", system]


def content(messages: Sequence[Message], images: Sequence[Frame]) -> tuple[str, list[dict[str, Any]]]:
    """(system prompt, the one user message that holds the conversation)."""
    system = "\n\n".join(m.content for m in messages if m.role == "system" and m.content)
    convo = [m for m in messages if m.role != "system" and m.content]
    text = convo[0].content if len(convo) == 1 else "\n\n".join(f"[{m.role}]\n{m.content}" for m in convo)
    blocks: list[dict[str, Any]] = [
        {"type": "image", "source": {"type": "base64", "media_type": f.mime, "data": f.b64()}} for f in images
    ]
    blocks.append({"type": "text", "text": text or "Look at the screen and write the next lines."})
    return system, blocks


class ClaudePlanProvider:
    supports_images = True
    supports_audio_in = False
    coordinate_space = "pixels"

    def __init__(self, model: str = DEFAULT_MODEL, *, exe: str | None = None):
        self.model = model or DEFAULT_MODEL
        self.name = f"claude-plan:{self.model}"
        self.exe = exe
        self.timing = StreamTiming()

    async def _start(self, system: str) -> asyncio.subprocess.Process:
        if not self.exe:
            raise ProviderError("Claude Code is not installed on this Mac")
        return await asyncio.create_subprocess_exec(
            *argv(self.exe, self.model, system),
            cwd=tempfile.gettempdir(),
            env=chatgpt.child_env(self.exe),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            limit=LINE_LIMIT,
            start_new_session=True,
        )

    async def _take(self, system: str) -> _Chat:
        """The open conversation for this system prompt, or a new one."""
        key = (self.exe, self.model, system)
        chat = _open.pop(key, None)
        if chat is not None and chat.p.returncode is None and chat.turns < TURNS:
            return chat
        await close_open()
        if chat is not None:
            await _end(chat.p)
        return _Chat(await self._start(system))

    def _keep(self, system: str, chat: _Chat) -> None:
        """Leave it open for the next step; closed when none comes."""
        key = (self.exe, self.model, system)
        _open[key] = chat
        chat.turns += 1
        turns = chat.turns

        def idle():
            if _open.get(key) is chat and chat.turns == turns:
                del _open[key]
                _signal(chat.p, signal.SIGTERM)

        asyncio.get_running_loop().call_later(IDLE_S, idle)

    async def stream(
        self,
        messages: list[Message],
        *,
        images: Sequence[Frame] = (),
        tools: Sequence[ToolSpec] = (),
        max_tokens: int = 800,
    ) -> AsyncIterator[str]:
        self.timing = StreamTiming()
        system, blocks = content(messages, images)
        chat = await self._take(system)
        p, said, kept = chat.p, False, False
        try:
            line = json.dumps({"type": "user", "message": {"role": "user", "content": blocks}}).encode() + b"\n"
            try:
                p.stdin.write(line)
                await p.stdin.drain()
            except (ConnectionError, RuntimeError):
                pass  # it ended: the read below says why
            while True:
                try:
                    async with asyncio.timeout(SILENT_S):
                        raw = await p.stdout.readline()
                except TimeoutError:
                    raise ProviderError("Claude Code stopped answering") from None
                if not raw:
                    raise ProviderError(
                        "Claude Code stopped. Run `claude` in Terminal and check that you are signed in."
                    )
                try:
                    m = json.loads(raw)
                except ValueError:
                    continue
                kind = m.get("type")
                if kind == "stream_event":
                    delta = (m.get("event") or {}).get("delta") or {}
                    if delta.get("type") == "text_delta" and delta.get("text"):
                        said = True
                        yield delta["text"]
                elif kind == "result":
                    text = str(m.get("result") or "")
                    if m.get("is_error") or m.get("subtype") != "success":
                        raise ProviderError(f"Claude Code: {text[:200] or m.get('subtype') or 'no answer'}")
                    self._keep(system, chat)
                    kept = True
                    if not said and text:
                        yield text
                    return
        finally:
            if not kept:  # stopped part way, or failed: this conversation is over
                await _end(p)


@dataclass
class _Chat:
    p: asyncio.subprocess.Process
    turns: int = 0


# Open conversations, shared by every task: (program, model, system) -> the program.
_open: dict[tuple, _Chat] = {}


def _signal(p: asyncio.subprocess.Process, sig: int) -> None:
    if p.returncode is None:
        with suppress(ProcessLookupError, PermissionError):
            if hasattr(os, "killpg"):
                os.killpg(p.pid, sig)
            else:
                p.kill()  # Windows has no process groups to signal


async def _end(p: asyncio.subprocess.Process) -> None:
    if p.returncode is not None:
        return
    _signal(p, signal.SIGTERM)
    try:
        async with asyncio.timeout(2):
            await p.wait()
    except TimeoutError:
        _signal(p, SIGKILL)


async def close_open() -> None:
    while _open:
        await _end(_open.popitem()[1].p)


@atexit.register
def _kill_open() -> None:
    for chat in _open.values():
        _signal(chat.p, SIGKILL)


def create(model: str, config: Any) -> ClaudePlanProvider:
    from ..server.team import find_engine

    return ClaudePlanProvider(model, exe=find_engine("claude"))
