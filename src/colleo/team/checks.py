"""Proof that work is done. A colleague names commands; Colleo runs them
itself, in the colleague's copy and inside the same lock, and reads the exit
code. What nobody ran is never shown as checked."""

from __future__ import annotations

import asyncio
import re
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from ..ends import end
from ..redact import redact
from . import lock

CHECK_S = 300
MOST = 6
CARE = ("fast", "balanced", "thorough")
# Always succeed, whatever the state of the work.
_EMPTY = re.compile(
    r"(?:\s*(?:true|:|exit\s+0|echo\b[^|&;<>]*|printf\b[^|&;<>]*|pwd|ls\b[^|&;<>]*|date|dir\b[^|&;<>]*|Get-ChildItem\b[^|&;<>]*|Write-(?:Host|Output)\b[^|&;<>]*|\$true)\s*(?:$|&&|;))+\s*"
)
_HIDES = re.compile(r"(?:\|\||;)\s*(?:true|:|exit\s+0|echo\b[^|&;]*)\s*$")


@dataclass(frozen=True)
class Check:
    command: str
    ok: bool
    out: str = ""

    def doc(self) -> dict:
        return {"command": self.command[:300], "ok": self.ok, "out": self.out[-600:]}


def wanted(value) -> list[str]:
    """The commands somebody named, without those that prove nothing."""
    items = [value] if isinstance(value, str) else value if isinstance(value, list) else []
    out = [str(c).strip()[:2000] for c in items if str(c).strip()]
    return [c for c in dict.fromkeys(out) if not _EMPTY.fullmatch(c) and not _HIDES.search(c)][:MOST]


async def run(command: str, copy: Path, tmp: Path, env: dict[str, str], seconds: float = CHECK_S) -> Check:
    """One command as the colleague could run it: no more rights than theirs."""
    tmp.mkdir(mode=0o700, parents=True, exist_ok=True)
    p = await asyncio.create_subprocess_exec(
        *lock.locked(lock.shell(command), copy, tmp),
        cwd=copy,
        env=env,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        start_new_session=True,
    )
    tail = bytearray()

    async def read():
        while block := await p.stdout.read(1 << 16):
            tail.extend(block)
            del tail[:-8000]

    late, reading = False, asyncio.create_task(read())
    try:
        async with asyncio.timeout(seconds):
            # Not p.wait(): some Pythons also wait there for everything the command left running.
            while p.returncode is None:
                await asyncio.sleep(0.03)
    except TimeoutError:
        late = True
    finally:
        with suppress(ProcessLookupError, PermissionError):
            end(p)  # and what it left running, such as a server
        await asyncio.wait([reading], timeout=2)
        reading.cancel()
    text = redact(tail.decode(errors="replace").strip())[-3000:]
    if late:
        return Check(command, False, f"{text}\nstopped after {int(seconds)} seconds".strip())
    return Check(command, p.returncode == 0, text or f"exit code {p.returncode}")
