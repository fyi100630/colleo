"""What Colleo's browser needs on Windows: a few questions macOS and Linux
answer with programs of their own.

There is one engine there, and it came with Colleo: the Chromium its windows
are drawn with, as a program and with a folder of its own
(clients/windows/app/shell/browser.js). Nothing is downloaded, and it speaks
as the light browser of the Mac and Linux does.
"""

from __future__ import annotations

import ctypes
import os
import sys
import time
from contextlib import contextmanager, suppress
from pathlib import Path

ONE = sys.platform == "win32" or os.environ.get("COLLEO_BROWSER_ONE") == "1"  # the second for tests


def environment() -> dict[str, str]:
    from ..providers.win_trust import KEEP

    more = ("XAUTHORITY", "COLLEO_UI_DEBUG", "ELECTRON")  # a checkout on Linux
    return {k: v for k, v in os.environ.items() if k.upper() in KEEP or k in more}


@contextmanager
def locked(file):
    """One at a time, whichever program asks."""
    import msvcrt

    while True:
        file.seek(0)
        try:
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            break
        except OSError:
            time.sleep(0.05)
    try:
        yield
    finally:
        file.seek(0)
        with suppress(OSError):
            msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)


def _kernel():
    from ctypes import wintypes as w

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.argtypes, k.OpenProcess.restype = [w.DWORD, w.BOOL, w.DWORD], w.HANDLE
    k.CloseHandle.argtypes = [w.HANDLE]
    k.GetExitCodeProcess.argtypes = [w.HANDLE, ctypes.POINTER(w.DWORD)]
    k.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]
    k.GetProcessTimes.argtypes = [w.HANDLE, *[ctypes.POINTER(w.FILETIME)] * 4]
    return k, w


def born(pid: int, program: Path | None) -> int:
    """When the process with this number began, when it runs and is `program`; else 0."""
    if program is None:
        return 0
    k, w = _kernel()
    handle = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return 0
    try:
        code, size, name = w.DWORD(), w.DWORD(32768), ctypes.create_unicode_buffer(32768)
        if not k.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value != 259:  # STILL_ACTIVE
            return 0
        if not k.QueryFullProcessImageNameW(handle, 0, name, ctypes.byref(size)):
            return 0
        if os.path.normcase(os.path.realpath(name.value)) != os.path.normcase(os.path.realpath(program)):
            return 0
        times = [w.FILETIME() for _ in range(4)]
        if not k.GetProcessTimes(handle, *map(ctypes.byref, times)):
            return 0
        return times[0].dwHighDateTime << 32 | times[0].dwLowDateTime
    finally:
        k.CloseHandle(handle)


class _Memory(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("load", ctypes.c_uint32), *((n, ctypes.c_uint64) for n in "abcdefg")]


class _Power(ctypes.Structure):
    _fields_ = [(n, ctypes.c_ubyte) for n in ("line", "battery", "percent", "saver")] + [
        (n, ctypes.c_uint32) for n in ("left", "full")
    ]


def memory() -> tuple[int, str]:
    """Bytes of memory, and how short of it the computer is: "", "warning" or "critical"."""
    m = _Memory(size=ctypes.sizeof(_Memory))
    if not ctypes.WinDLL("kernel32").GlobalMemoryStatusEx(ctypes.byref(m)):
        return 8 << 30, ""
    return m.a, "critical" if m.load > 95 else "warning" if m.load > 88 else ""


def power() -> tuple[bool, int, bool]:
    """(on battery, percent, saving)."""
    p = _Power()
    if not ctypes.WinDLL("kernel32").GetSystemPowerStatus(ctypes.byref(p)):
        return False, 100, False
    return p.line == 0, p.percent if p.percent <= 100 else 100, p.saver == 1


class _Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]


def unseal(data: bytes) -> bytes:
    """What Windows sealed for this user (DPAPI), or b"" when it will not open it."""
    kept = ctypes.create_string_buffer(data, len(data))
    given, out = _Blob(len(data), ctypes.addressof(kept)), _Blob()
    crypt = ctypes.WinDLL("crypt32").CryptUnprotectData
    crypt.argtypes = [ctypes.c_void_p] * 5 + [ctypes.c_uint32, ctypes.c_void_p]
    if not crypt(ctypes.byref(given), None, None, None, None, 1, ctypes.byref(out)):  # no question to the user
        return b""
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        free = ctypes.WinDLL("kernel32").LocalFree
        free.argtypes = [ctypes.c_void_p]
        free(out.data)
