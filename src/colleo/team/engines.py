"""Claude Code, AGY and Codex behind one interface.

Each engine is one long-lived CLI process per colleague, started inside the
lock (lock.py) with only Colleo's colleague tools. `turn` sends one message
and yields what happens: Doing (a step, for the progress line), Said (words),
and at the end Finished. `interrupt` stops the turn and keeps the
conversation; `session` resumes it after a restart.
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path

from ..ends import HARD, end
from ..redact import redact

LINE_LIMIT = 32 << 20  # one JSON line can hold a whole file
START_S = 60
SILENT_S = 900  # no line at all for this long: the engine hangs


class EngineError(RuntimeError):
    """The engine cannot run; the message is for the user."""


@dataclass(frozen=True)
class Doing:
    text: str


@dataclass(frozen=True)
class Said:
    text: str


@dataclass(frozen=True)
class Finished:
    ok: bool
    text: str = ""  # the last words, or why it failed
    limit: bool = False  # the user's plan is used up for now


@dataclass
class Setup:
    exe: str
    cwd: Path
    env: dict[str, str]
    wrap: object  # argv -> argv inside the lock
    tools: dict  # {"command", "args", "env"} of the colleague tools (stdio MCP)
    system: str  # who the colleague is
    model: str = ""
    session: str = ""


def _short(text, n=140) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"


def _is_limit(text: str) -> bool:
    text = text.lower()
    return any(
        w in text
        for w in ("usage limit", "rate limit", "limit reached", "quota", "resource_exhausted", "hit your limit")
    )


def _file(path) -> str:
    return Path(str(path)).name if path else "a file"


class Engine:
    id = ""
    name = ""

    def __init__(self, setup: Setup):
        self.s = setup
        self.session = setup.session
        self.p: asyncio.subprocess.Process | None = None
        self._err: list[str] = []
        self._drain: asyncio.Task | None = None

    # ------------------------------------------------------------ process
    def argv(self) -> list[str]:
        raise NotImplementedError

    async def start(self) -> None:
        if self.p is not None and self.p.returncode is None:
            return
        self.p = await asyncio.create_subprocess_exec(
            *self.s.wrap(self.argv()),
            cwd=self.s.cwd,
            env=self.s.env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=LINE_LIMIT,
            start_new_session=True,  # its whole group ends with it
        )
        self._err = []
        self._drain = asyncio.create_task(self._read_err(self.p))
        try:
            async with asyncio.timeout(START_S):
                await self.hello()
        except TimeoutError:
            await self.close()
            raise EngineError(f"{self.name} did not start in {START_S} s") from None
        except BaseException:
            await self.close()
            raise

    async def hello(self) -> None:
        pass

    async def _read_err(self, p) -> None:
        while line := await p.stderr.readline():
            self._err = [*self._err[-19:], line.decode(errors="replace").strip()]

    async def send(self, msg: dict) -> None:
        if self.p is None or self.p.returncode is not None:
            raise EngineError(self._gone())
        try:
            self.p.stdin.write(json.dumps(msg).encode() + b"\n")
            await self.p.stdin.drain()
        except (ConnectionError, RuntimeError):
            raise EngineError(self._gone()) from None

    async def recv(self) -> dict:
        while True:
            try:
                async with asyncio.timeout(SILENT_S):
                    line = await self.p.stdout.readline()
            except TimeoutError:
                raise EngineError(f"{self.name} stopped answering") from None
            except ValueError:
                raise EngineError(f"{self.name} sent more than Colleo can read") from None
            if not line:
                await asyncio.sleep(0.05)  # let the reason arrive
                raise EngineError(self._gone())
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if isinstance(msg, dict):
                return msg

    def _gone(self) -> str:
        why = redact(_short(" ".join(self._err[-3:]), 200))
        return f"{self.name} stopped" + (f": {why}" if why else "")

    async def close(self) -> None:
        p, self.p = self.p, None
        if p is not None:
            for sig in (signal.SIGTERM, HARD):
                try:
                    end(p, sig)
                except (ProcessLookupError, PermissionError):
                    break
                try:
                    async with asyncio.timeout(3):
                        await p.wait()
                except TimeoutError:
                    continue
            await p.wait()
        if self._drain is not None:
            self._drain.cancel()
            self._drain = None

    # ------------------------------------------------------------ talking
    async def turn(self, text: str) -> AsyncIterator[Doing | Said | Finished]:
        raise NotImplementedError
        yield

    async def interrupt(self) -> None:
        raise NotImplementedError


class ClaudeCode(Engine):
    id, name = "claude", "Claude Code"

    def argv(self):
        a = [self.s.exe, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose"]
        # The lock decides what it may touch. The user's own settings, hooks
        # and servers stay out; the project's CLAUDE.md is read.
        a += ["--permission-mode", "bypassPermissions", "--setting-sources", "project", "--strict-mcp-config"]
        a += ["--mcp-config", json.dumps({"mcpServers": {"colleo": self.s.tools}})]
        a += ["--append-system-prompt", self.s.system]
        a += ["--model", self.s.model] if self.s.model else []
        a += ["--resume", self.session] if self.session else []
        return a

    async def turn(self, text):
        await self.start()
        await self.send({"type": "user", "message": {"role": "user", "content": text}})
        while True:
            m = await self.recv()
            self.session = m.get("session_id") or self.session
            if m.get("type") == "control_request":  # nothing is granted here: the lock is the rule
                await self.send(
                    {
                        "type": "control_response",
                        "response": {
                            "subtype": "success",
                            "request_id": m.get("request_id"),
                            "response": {
                                "behavior": "deny",
                                "message": "Use the outside_action tool; Colleo asks the user.",
                            },
                        },
                    }
                )
            elif m.get("type") == "assistant" and not m.get("parent_tool_use_id"):
                for part in (m.get("message") or {}).get("content") or []:
                    if part.get("type") == "text" and part.get("text", "").strip():
                        yield Said(part["text"].strip())
                    elif part.get("type") == "tool_use" and (doing := self._doing(part)):
                        yield Doing(doing)
            elif m.get("type") == "result":
                said = m.get("result") or "; ".join(map(str, m.get("errors") or [])) or m.get("subtype", "")
                ok = m.get("subtype") == "success" and not m.get("is_error")
                yield Finished(ok, said, not ok and _is_limit(said))
                return

    @staticmethod
    def _doing(part) -> str:
        name, a = part.get("name", ""), part.get("input") or {}
        if name in ("Bash", "PowerShell"):
            return _short(a.get("description") or f"Running {a.get('command')}")
        if name in ("Edit", "Write", "NotebookEdit"):
            return f"Editing {_file(a.get('file_path') or a.get('notebook_path'))}"
        if name == "Read":
            return f"Reading {_file(a.get('file_path'))}"
        if name in ("Grep", "Glob"):
            return "Searching the project"
        if name in ("WebSearch", "WebFetch"):
            return "Looking something up"
        return ""

    async def interrupt(self):
        await self.send(
            {"type": "control_request", "request_id": os.urandom(8).hex(), "request": {"subtype": "interrupt"}}
        )


class _Rpc(Engine):
    """JSON-RPC over stdio: Codex and AGY."""

    extra: dict = {}

    def __init__(self, setup):
        super().__init__(setup)
        self._n = 0
        self._early: list[dict] = []  # events that came while a request waited

    async def ask(self, method: str, params: dict) -> int:
        self._n += 1
        await self.send({**self.extra, "id": self._n, "method": method, "params": params})
        return self._n

    async def call(self, method: str, params: dict) -> dict:
        n = await self.ask(method, params)
        while True:
            m = await self.recv()
            if "method" in m:
                if "id" in m:
                    await self.answer(m)
                else:
                    self._early.append(m)
            elif m.get("id") == n:
                if "error" in m:
                    raise EngineError(f"{self.name}: {redact(_short((m['error'] or {}).get('message'), 200))}")
                return m.get("result") or {}

    async def answer(self, m: dict) -> None:
        raise NotImplementedError


class Codex(_Rpc):
    id, name = "codex", "Codex"

    def argv(self):
        off = [x for f in ("plugins", "apps") for x in ("--disable", f)]
        return [self.s.exe, "app-server", *off]

    async def hello(self):
        self._turn = ""
        await self.call(
            "initialize",
            {
                "clientInfo": {"name": "colleo", "title": "Colleo", "version": "1"},
                "capabilities": {"experimentalApi": True},
            },
        )
        await self.send({"method": "initialized"})
        models = (await self.call("model/list", {})).get("data") or []
        known = [m.get("id") for m in models]
        model = self.s.model or next((m["id"] for m in models if m.get("isDefault")), known[0] if known else None)
        # The user's own servers stay out: each one is switched off by name.
        servers = {}
        cfg = (await self.call("config/read", {"includeLayers": False})).get("config") or {}
        for name in cfg.get("mcp_servers") or {}:
            servers[name] = {"enabled": False}
        servers["colleo"] = {**self.s.tools, "enabled": True, "default_tools_approval_mode": "approve"}
        params = {
            "cwd": str(self.s.cwd),
            "model": model,
            "developerInstructions": self.s.system,
            # The lock around the whole process replaces Codex's own sandbox, which cannot run inside it.
            "sandbox": "danger-full-access",
            "approvalPolicy": "never",
            "config": {"mcp_servers": servers},
        }
        if self.session:
            r = await self.call("thread/resume", {**params, "threadId": self.session})
        else:
            r = await self.call("thread/start", params)
        self.session = r["thread"]["id"]

    async def answer(self, m):
        await self.send({"id": m["id"], "error": {"code": -32601, "message": "use the outside_action tool"}})

    async def turn(self, text):
        await self.start()
        self._early.clear()
        r = await self.call("turn/start", {"threadId": self.session, "input": [{"type": "text", "text": text}]})
        self._turn = (r.get("turn") or {}).get("id", "")
        last, why = "", ""
        early, self._early = self._early, []
        while True:
            m = early.pop(0) if early else await self.recv()
            method, p = m.get("method"), m.get("params") or {}
            if method and "id" in m:
                await self.answer(m)
                continue
            if p.get("threadId") not in (None, self.session):
                continue
            item = p.get("item") or {}
            if method == "item/completed" and item.get("type") == "agentMessage" and item.get("text", "").strip():
                last = item["text"].strip()
                yield Said(last)
            elif method == "item/started" and (doing := self._doing(item)):
                yield Doing(doing)
            elif method == "error" and not p.get("willRetry"):
                why = (p.get("error") or {}).get("message", "")
            elif method == "turn/completed":
                turn = p.get("turn") or {}
                ok = turn.get("status") == "completed"
                why = why or (turn.get("error") or {}).get("message", "") or turn.get("status", "")
                yield Finished(ok, last if ok else redact(why), not ok and _is_limit(why))
                return

    @staticmethod
    def _doing(item) -> str:
        kind = item.get("type")
        if kind == "commandExecution":
            return _short(
                f"Running {item.get('command', '').removeprefix('/bin/zsh -lc ').removeprefix('/bin/bash -lc ')}"
            )
        if kind == "fileChange":
            names = [_file(c.get("path")) for c in item.get("changes") or []]
            return f"Editing {', '.join(names[:3]) or 'files'}"
        return "Looking something up" if kind == "webSearch" else ""

    async def interrupt(self):
        await self.ask("turn/interrupt", {"threadId": self.session, "turnId": self._turn})


class Agy(_Rpc):
    id, name = "agy", "AGY"
    extra = {"jsonrpc": "2.0"}

    def argv(self):
        return [self.s.exe, "acp", "--disable-telemetry"]

    async def hello(self):
        await self.call(
            "initialize",
            {
                "protocolVersion": 1,
                "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False},
            },
        )
        env = [{"name": k, "value": v} for k, v in (self.s.tools.get("env") or {}).items()]
        tools = {"name": "colleo", "command": self.s.tools["command"], "args": self.s.tools["args"], "env": env}
        params = {
            "cwd": str(self.s.cwd),
            "mcpServers": [tools],
            "_meta": {"antigravity": {"systemPrompt": {"append": self.s.system}}},
        }
        if self.session:
            await self.call("session/load", {**params, "sessionId": self.session})
        else:
            self.session = (await self.call("session/new", params))["sessionId"]
        await self.call("session/set_mode", {"sessionId": self.session, "modeId": "auto"})
        if self.s.model:
            await self.call("session/set_model", {"sessionId": self.session, "modelId": self.s.model})

    async def answer(self, m):
        """Inside the lock everything it asks for may be tried."""
        if m.get("method") != "session/request_permission":
            await self.send({**self.extra, "id": m["id"], "error": {"code": -32601, "message": "not supported"}})
            return
        options = (m.get("params") or {}).get("options") or []
        pick = next((o for o in options if o.get("kind") == "allow_once"), None)
        outcome = {"outcome": "selected", "optionId": pick["optionId"]} if pick else {"outcome": "cancelled"}
        await self.send({**self.extra, "id": m["id"], "result": {"outcome": outcome}})

    async def turn(self, text):
        await self.start()
        self._early.clear()  # a loaded session replays its history
        n = await self.ask("session/prompt", {"sessionId": self.session, "prompt": [{"type": "text", "text": text}]})
        words, last = "", ""
        while True:
            m = await self.recv()
            if "method" in m and "id" in m:
                await self.answer(m)
                continue
            u = ((m.get("params") or {}).get("update") or {}) if m.get("method") == "session/update" else {}
            kind = u.get("sessionUpdate")
            if kind == "agent_message_chunk":
                words += (u.get("content") or {}).get("text", "")
                continue
            if words.strip() and (kind == "tool_call" or m.get("id") == n):
                last, words = words.strip(), ""
                yield Said(last)
            if kind == "tool_call" and (doing := self._doing(u)):
                yield Doing(doing)
            elif "method" not in m and m.get("id") == n:
                why = redact(str((m.get("error") or {}).get("message", "")))
                stop = (m.get("result") or {}).get("stopReason", "")
                ok = not why and stop == "end_turn"
                yield Finished(ok, last if ok else why or stop, not ok and _is_limit(why))
                return

    @staticmethod
    def _doing(u) -> str:
        a, kind = u.get("args") or {}, u.get("kind")
        if u.get("name") == "call_mcp_tool" or "/mcp/" in str(a.get("Path", "")):
            return ""
        if kind == "edit":
            return f"Editing {_file(a.get('Path'))}"
        if kind == "read":
            return f"Reading {_file(a.get('Path'))}"
        return _short(a.get("toolSummary") or u.get("title"))

    async def interrupt(self):
        await self.send({**self.extra, "method": "session/cancel", "params": {"sessionId": self.session}})


ENGINES = {e.id: e for e in (ClaudeCode, Agy, Codex)}
