"""The few questions the app asks Windows itself: the pointer, the window in
front, the windows of other programs, the last touch, saved keys. Plain user32
and advapi32 calls with ctypes; elsewhere (tests) nothing is there."""

import ctypes
import os
import sys
from ctypes import wintypes
from pathlib import Path

HERE = sys.platform == "win32"
SHELL_CLASSES = ("Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "NotifyIconOverflowWindow",
                 "TopLevelWindowForOverflowXamlIsland", "XamlExplorerHostIslandWindow")  # fmt: skip
VK_LBUTTON, VK_RBUTTON = 1, 2
SM_SWAPBUTTON = 23
GWL_EXSTYLE, WS_EX_TOOLWINDOW, WS_EX_APPWINDOW, WS_EX_TRANSPARENT = -20, 0x80, 0x40000, 0x20
DWMWA_EXTENDED_FRAME_BOUNDS, DWMWA_CLOAKED = 9, 14
SW_RESTORE = 9

if HERE:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    dwmapi = ctypes.WinDLL("dwmapi")
    ENUM = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    for fn, args, back in (
        (user32.EnumWindows, [ENUM, wintypes.LPARAM], wintypes.BOOL),
        (user32.GetForegroundWindow, [], wintypes.HWND),
        (user32.GetWindowThreadProcessId, [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)], wintypes.DWORD),
        (user32.GetClassNameW, [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int], ctypes.c_int),
        (user32.GetWindowLongW, [wintypes.HWND, ctypes.c_int], wintypes.LONG),
        (user32.GetWindowRect, [wintypes.HWND, ctypes.POINTER(wintypes.RECT)], wintypes.BOOL),
        (user32.IsWindow, [wintypes.HWND], wintypes.BOOL),
        (user32.IsWindowVisible, [wintypes.HWND], wintypes.BOOL),
        (user32.IsIconic, [wintypes.HWND], wintypes.BOOL),
        (user32.ShowWindow, [wintypes.HWND, ctypes.c_int], wintypes.BOOL),
        (user32.SetForegroundWindow, [wintypes.HWND], wintypes.BOOL),
        (user32.BringWindowToTop, [wintypes.HWND], wintypes.BOOL),
        (user32.AttachThreadInput, [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL], wintypes.BOOL),
        (user32.GetAsyncKeyState, [ctypes.c_int], ctypes.c_short),
        (user32.GetCursorPos, [ctypes.POINTER(wintypes.POINT)], wintypes.BOOL),
        (kernel32.GetCurrentThreadId, [], wintypes.DWORD),
        (kernel32.GetTickCount, [], wintypes.DWORD),
        (dwmapi.DwmGetWindowAttribute, [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD], ctypes.c_long),
    ):
        fn.argtypes, fn.restype = args, back


def real_pixels():
    """Places in real pixels on every display, as the client counts them. First thing in the process."""
    if HERE:
        user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # per monitor, version 2


def pointer():
    p = wintypes.POINT()
    if HERE:
        user32.GetCursorPos(ctypes.byref(p))
    return p.x, p.y


def button_down():
    """The main button, also for those who swapped them."""
    if not HERE:
        return False
    key = VK_RBUTTON if user32.GetSystemMetrics(SM_SWAPBUTTON) else VK_LBUTTON
    return user32.GetAsyncKeyState(key) < 0


def pid_of(window):
    pid = wintypes.DWORD()
    if HERE and window:
        user32.GetWindowThreadProcessId(window, ctypes.byref(pid))
    return pid.value


def class_of(window):
    text = ctypes.create_unicode_buffer(128)
    if HERE and window:
        user32.GetClassNameW(window, text, 128)
    return text.value


def front():
    """The window in front, or 0."""
    return (user32.GetForegroundWindow() or 0) if HERE else 0


def is_window(window):
    return bool(HERE and window and user32.IsWindow(window))


def windows(own_pid):
    """The windows of other programs in view, the front one first: (id, [x, y, w, h]) in pixels."""
    if not HERE:
        return []
    out = []

    def one(window, _):
        if not user32.IsWindowVisible(window) or user32.IsIconic(window) or pid_of(window) == own_pid:
            return True
        style, cloaked, r = user32.GetWindowLongW(window, GWL_EXSTYLE), wintypes.DWORD(), wintypes.RECT()
        dwmapi.DwmGetWindowAttribute(window, DWMWA_CLOAKED, ctypes.byref(cloaked), 4)
        tool = style & WS_EX_TOOLWINDOW and not style & WS_EX_APPWINDOW
        if cloaked.value or tool or style & WS_EX_TRANSPARENT or class_of(window) in SHELL_CLASSES:
            return True
        bad = dwmapi.DwmGetWindowAttribute(window, DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(r), ctypes.sizeof(r))
        if bad:
            user32.GetWindowRect(window, ctypes.byref(r))
        if r.right > r.left and r.bottom > r.top:
            out.append((window, [r.left, r.top, r.right - r.left, r.bottom - r.top]))
        return True

    user32.EnumWindows(ENUM(one), 0)
    return out


def bring_forward(window):
    """The keyboard goes to that window. Windows lets only the program in front give it away, so for a
    moment this thread shares the input of the one that is."""
    if not is_window(window):
        return False
    if user32.IsIconic(window):
        user32.ShowWindow(window, SW_RESTORE)
    me = kernel32.GetCurrentThreadId()
    other = user32.GetWindowThreadProcessId(front(), None) if front() else 0
    shared = bool(other and other != me and user32.AttachThreadInput(me, other, True))
    try:
        user32.BringWindowToTop(window)
        return bool(user32.SetForegroundWindow(window))
    finally:
        if shared:
            user32.AttachThreadInput(me, other, False)


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("size", wintypes.UINT), ("time", wintypes.DWORD)]


def idle():
    """Seconds since the user's last touch."""
    if not HERE:
        return 0
    info = LASTINPUTINFO(ctypes.sizeof(LASTINPUTINFO))
    if not user32.GetLastInputInfo(ctypes.byref(info)):
        return 0
    return ((kernel32.GetTickCount() - info.time) & 0xFFFFFFFF) / 1000


class MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", wintypes.DWORD),
        ("dwMemoryLoad", wintypes.DWORD),
        *((n, ctypes.c_uint64) for n in "abcdefg"),
    ]


def memory():
    """Bytes this computer has."""
    m = MEMORYSTATUSEX(dwLength=ctypes.sizeof(MEMORYSTATUSEX))
    if not HERE or not kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
        return 16 << 30
    return m.a


# ---- keys in Windows' Credential Manager, encrypted for this user

CRED_TYPE_GENERIC, CRED_PERSIST_LOCAL_MACHINE = 1, 2


class CREDENTIALW(ctypes.Structure):
    _fields_ = [
        ("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR), ("Comment", wintypes.LPWSTR),
        ("LastWritten", wintypes.FILETIME), ("CredentialBlobSize", wintypes.DWORD),
        ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)), ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD),
        ("Attributes", ctypes.c_void_p), ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR),
    ]  # fmt: skip


# Any program of the user's can ask the Credential Manager, a colleague inside its
# lock perhaps too. So what lies there is sealed once more, with a file no
# colleague can read (src/colleo/team/lock_windows.py, SECRET).
SEALED = b"ff1:"


def seal_file():
    return Path(os.environ.get("APPDATA") or Path.home() / "AppData/Roaming") / "Colleo" / "seal"


def _seal(make=False):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    file = seal_file()
    if make and not file.is_file():
        file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with open(os.open(file, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600), "wb") as f:
            f.write(AESGCM.generate_key(256))
    return AESGCM(file.read_bytes())


def seal(name, key):
    nonce = os.urandom(12)
    return SEALED + nonce + _seal(make=True).encrypt(nonce, key.encode(), name.encode())


def unseal(name, data):
    """The key, or None when it is another computer's or somebody changed it."""
    if not data.startswith(SEALED):
        return data.decode("utf-8", "replace") or None  # as another program put it there
    data = data[len(SEALED) :]
    try:
        return _seal().decrypt(data[:12], data[12:], name.encode()).decode()
    except Exception:  # noqa: BLE001 - the library's own for a wrong seal, or no file
        return None


def read_key(name):
    """The saved key, or None."""
    if not HERE:
        return None
    found = ctypes.POINTER(CREDENTIALW)()
    if not advapi32.CredReadW(ctypes.c_wchar_p(f"Colleo/{name}"), CRED_TYPE_GENERIC, 0, ctypes.byref(found)):
        return None
    try:
        c = found.contents
        return unseal(name, ctypes.string_at(c.CredentialBlob, c.CredentialBlobSize))
    finally:
        advapi32.CredFree(found)


def save_key(name, key):
    """Raises OSError when Windows does not keep it."""
    data = seal(name, key)
    blob = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    c = CREDENTIALW(
        Type=CRED_TYPE_GENERIC, TargetName=f"Colleo/{name}", CredentialBlobSize=len(data), CredentialBlob=blob,
        Persist=CRED_PERSIST_LOCAL_MACHINE, UserName=os.environ.get("USERNAME") or "Colleo",
    )  # fmt: skip
    if not advapi32.CredWriteW(ctypes.byref(c), 0):
        raise ctypes.WinError(ctypes.get_last_error())


def drop_key(name):
    if not advapi32.CredDeleteW(ctypes.c_wchar_p(f"Colleo/{name}"), CRED_TYPE_GENERIC, 0):
        code = ctypes.get_last_error()
        if code != 1168:  # there was none
            raise ctypes.WinError(code)
