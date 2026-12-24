"""One private way for two programs of Colleo to talk, named by a path.

On macOS and Linux it is a unix socket, which only the user can open. Windows'
Python has none for asyncio, so there it is a port on this computer alone, and
the file at the path holds the port and a fresh token. Who can read the file
may connect: the token is the first line, and nothing is answered without it.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import os
import secrets
import sys
import tempfile
from pathlib import Path

TOKEN_S = 10


def by_port() -> bool:
    return sys.platform == "win32" or os.environ.get("COLLEO_CHANNEL") == "port"  # the second for tests


def write(path: Path, port: int, token: str) -> None:
    """In one move, so that nobody reads half of it."""
    fd, name = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps({"port": port, "token": token}))
        os.replace(name, path)
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise


def read(path: Path | str) -> tuple[int, str]:
    """ConnectionRefusedError when nobody can be there."""
    try:
        about = json.loads(Path(path).read_text(encoding="utf-8"))
        return int(about["port"]), str(about["token"])
    except (ValueError, KeyError, TypeError):
        raise ConnectionRefusedError(f"{path} names no channel") from None


async def serve(handle, path: Path | str, limit: int = 1 << 16) -> asyncio.Server:
    if not by_port():
        return await asyncio.start_unix_server(handle, str(path), limit=limit)
    token = secrets.token_hex(32)

    async def checked(reader, writer):
        try:
            async with asyncio.timeout(TOKEN_S):
                said = await reader.readline()
        except (TimeoutError, ValueError, OSError):
            said = b""
        if not hmac.compare_digest(said.strip(), token.encode()):
            writer.close()
            return
        await handle(reader, writer)

    server = await asyncio.start_server(checked, "127.0.0.1", 0, limit=limit)
    try:
        write(Path(path), server.sockets[0].getsockname()[1], token)
    except BaseException:
        server.close()
        raise
    return server


async def connect(path: Path | str, limit: int = 1 << 16):
    if not by_port():
        return await asyncio.open_unix_connection(str(path), limit=limit)
    port, token = read(path)
    reader, writer = await asyncio.open_connection("127.0.0.1", port, limit=limit)
    writer.write(token.encode() + b"\n")
    return reader, writer


def answers(path: Path | str) -> bool:
    """Whether somebody listens there now."""
    import socket

    try:
        if by_port():
            socket.create_connection(("127.0.0.1", read(path)[0]), timeout=1).close()
            return True
        with socket.socket(socket.AF_UNIX) as s:
            s.connect(str(path))
        return True
    except OSError:
        return False
