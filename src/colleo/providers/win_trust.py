"""Who can replace a file on Windows, for `chatgpt.trusted_executable`.

The same question the owner and mode bits answer on macOS and Linux: is the
file (or folder) owned by this user, by Windows or by the administrators, and
may nobody else write to it? Windows answers with a security descriptor. It is
read here and judged in `safe`, which works on its bytes alone. Anything that
cannot be read or understood is not trusted.
"""

from __future__ import annotations

import os
import struct
import sys
from functools import lru_cache
from glob import glob
from pathlib import Path

SYSTEM = "S-1-5-18"
ADMINS = "S-1-5-32-544"
INSTALLER = "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464"  # TrustedInstaller
OWNER = "S-1-3-4"  # whoever owns it, and the owner is checked
TRUSTED = frozenset({SYSTEM, ADMINS, INSTALLER})

# Rights that change what is there: write or add data, delete it or something in it,
# change who may do so, and the two generic ones that hold these.
WRITES = 0x2 | 0x4 | 0x40 | 0x10000 | 0x40000 | 0x80000 | 0x10000000 | 0x40000000
_DACL_PRESENT = 0x4
_INHERIT_ONLY = 0x8  # it speaks of what is made inside, not of the folder itself
_ALLOW, _DENY = 0x0, 0x1


def sid_text(raw: bytes, at: int = 0) -> str:
    revision, count = raw[at], raw[at + 1]
    if revision != 1 or count > 15:
        raise ValueError("not a SID")
    authority = int.from_bytes(raw[at + 2 : at + 8], "big")
    parts = struct.unpack_from(f"<{count}I", raw, at + 8)
    return "-".join(["S", "1", str(authority), *map(str, parts)])


def safe(descriptor: bytes, user: str) -> bool:
    """Whether only `user`, Windows and administrators can change what this
    self-relative security descriptor belongs to."""
    trusted = TRUSTED | {user}
    try:
        _, _, control, owner, _, _, dacl = struct.unpack_from("<BBHIIII", descriptor)
        if not owner or sid_text(descriptor, owner) not in trusted:
            return False
        if not control & _DACL_PRESENT or not dacl:
            return False  # no list at all: everyone may do anything
        _, _, _, count, _ = struct.unpack_from("<BBHHH", descriptor, dacl)
        at = dacl + 8
        for _ in range(count):
            kind, flags, size = struct.unpack_from("<BBH", descriptor, at)
            if size < 4:
                return False
            if not flags & _INHERIT_ONLY and kind != _DENY:
                if kind != _ALLOW:
                    return False  # a conditional or object entry: not something an install writes
                (mask,) = struct.unpack_from("<I", descriptor, at + 4)
                if mask & WRITES and sid_text(descriptor, at + 8) not in trusted | {OWNER}:
                    return False
            at += size
    except (struct.error, IndexError, ValueError):
        return False
    return True


def _api():
    import ctypes
    from ctypes import wintypes as w

    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetCurrentProcess.restype = w.HANDLE
    kernel.CloseHandle.argtypes = [w.HANDLE]
    advapi.OpenProcessToken.argtypes = [w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE)]
    advapi.GetTokenInformation.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD, ctypes.POINTER(w.DWORD)]
    advapi.GetFileSecurityW.argtypes = [w.LPCWSTR, w.DWORD, ctypes.c_void_p, w.DWORD, ctypes.POINTER(w.DWORD)]
    return ctypes, w, advapi, kernel


@lru_cache(maxsize=1)
def current_user() -> str:
    """The SID of the account Colleo runs as."""
    ctypes, w, advapi, kernel = _api()
    token, need = w.HANDLE(), w.DWORD()
    if not advapi.OpenProcessToken(kernel.GetCurrentProcess(), 0x8, ctypes.byref(token)):  # TOKEN_QUERY
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        buffer = ctypes.create_string_buffer(256)  # a TOKEN_USER and the longest SID fit
        if not advapi.GetTokenInformation(token, 1, buffer, len(buffer), ctypes.byref(need)):
            raise ctypes.WinError(ctypes.get_last_error())
        start = ctypes.c_void_p.from_buffer(buffer).value - ctypes.addressof(buffer)
        return sid_text(buffer.raw, start)
    finally:
        kernel.CloseHandle(token)


def descriptor(path: str) -> bytes:
    """The owner and access list of `path`."""
    ctypes, w, advapi, _ = _api()
    what, need = 0x1 | 0x4, w.DWORD()  # OWNER_ and DACL_SECURITY_INFORMATION
    advapi.GetFileSecurityW(path, what, None, 0, ctypes.byref(need))
    buffer = ctypes.create_string_buffer(max(need.value, 1))
    if not advapi.GetFileSecurityW(path, what, buffer, len(buffer), ctypes.byref(need)):
        raise ctypes.WinError(ctypes.get_last_error())
    return buffer.raw


def safe_path(path: Path) -> bool:
    if sys.platform != "win32":
        return False
    try:
        return safe(descriptor(os.path.realpath(path, strict=True)), current_user())
    except (OSError, ValueError, IndexError, struct.error):
        return False


# ------------------------------------------------------------------ where the tools are

# npm puts a .cmd in its folder. cmd.exe reads the arguments of one again, by
# rules of its own, so Colleo runs the program behind it instead.
_NPM = {
    "codex": [
        "@openai/codex/node_modules/@openai/codex-win32-*/vendor/*/bin/codex.exe",
        "@openai/codex/node_modules/@openai/codex-win32-*/vendor/*/codex/codex.exe",
        "@openai/codex-win32-*/vendor/*/bin/codex.exe",
        "@openai/codex/vendor/*/codex/codex.exe",
    ],
    "claude": [
        "@anthropic-ai/claude-code/bin/claude.exe",
        "@anthropic-ai/claude-code/node_modules/@anthropic-ai/claude-code-win32-*/claude.exe",
    ],
}


def programs(folder: str, name: str) -> list[str]:
    """The files that may be the program `name` in `folder`."""
    found = [os.path.join(folder, f"{name}.exe")]
    if os.path.isfile(os.path.join(folder, f"{name}.cmd")):
        for pattern in _NPM.get(name, []):
            found += sorted(glob(os.path.join(folder, "node_modules", *pattern.split("/"))))
    return found


def folders(home: Path, env) -> list[str]:
    """Where the makers' installers and npm put the tools."""
    local = env.get("LOCALAPPDATA") or str(home / "AppData" / "Local")
    roaming = env.get("APPDATA") or str(home / "AppData" / "Roaming")
    return [
        str(home / ".local" / "bin"),
        os.path.join(local, "Programs", "OpenAI", "Codex", "bin"),
        os.path.join(local, "agy", "bin"),
        os.path.join(roaming, "npm"),
        str(home / ".bun" / "bin"),
        os.path.join(local, "Volta", "bin"),
        str(home / ".cargo" / "bin"),
    ]


def system_folders(env) -> list[str]:
    root = env.get("SystemRoot") or env.get("SYSTEMROOT") or r"C:\Windows"
    return [os.path.join(root, "System32"), root, os.path.join(root, "System32", "WindowsPowerShell", "v1.0")]


# What a program needs to start, to find its own files and to reach the network. No keys.
KEEP = frozenset(
    "SYSTEMROOT SYSTEMDRIVE WINDIR COMSPEC PATHEXT TEMP TMP USERPROFILE HOMEDRIVE HOMEPATH USERNAME USERDOMAIN "
    "APPDATA LOCALAPPDATA PROGRAMDATA PROGRAMFILES PROGRAMFILES(X86) PROGRAMW6432 PROCESSOR_ARCHITECTURE "
    "NUMBER_OF_PROCESSORS OS".split()
)
