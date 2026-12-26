"""What Windows says of a window, for shell/drawtest.js: how it is drawn, whether
it is kept out of captures, and which colours the screen has where it is. A
line of JSON in, a line out. Elsewhere it knows nothing.

`python drawtest.py --running` says of each window of the Colleo that runs
whether captures leave it out."""

import ctypes
import json
import sys

STYLES = {0x8: "TOPMOST", 0x20: "TRANSPARENT", 0x80: "TOOLWINDOW", 0x80000: "LAYERED", 0x200000: "NOREDIRECTIONBITMAP",
          0x8000000: "NOACTIVATE"}  # fmt: skip
AFFINITY = {0: "none", 1: "WDA_MONITOR", 0x11: "WDA_EXCLUDEFROMCAPTURE"}


def styles(value):
    return [name for bit, name in STYLES.items() if value & bit]


def colour(value):
    """COLORREF: red is the lowest byte."""
    return None if value == 0xFFFFFFFF else [value & 255, value >> 8 & 255, value >> 16 & 255]


def tries():
    """Windows' own answer, with windows of this program: SetWindowDisplayAffinity hides why it refuses from
    whoever does not own the window, and Electron does not say it."""
    if sys.platform != "win32":
        return {}
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.CreateWindowExW.argtypes = [
        wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, *[ctypes.c_int] * 4, wintypes.HWND,
        wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
    ]  # fmt: skip
    user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
    user32.GetWindowDisplayAffinity.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.LONG]
    user32.DestroyWindow.argtypes = [wintypes.HWND]
    layered, tool = 0x80000, 0x80

    def one(name, style, *steps):
        window = user32.CreateWindowExW(style | tool, "Static", "", 0x80000000, 0, 0, 40, 40, None, None, None, None)
        said = []
        for step in steps:
            if step == "ask":
                ctypes.set_last_error(0)
                done = user32.SetWindowDisplayAffinity(window, 0x11)
                said.append("taken" if done else f"refused, error {ctypes.get_last_error()}")
            else:
                user32.SetWindowLongW(window, -20, step | tool)
        now = wintypes.DWORD()
        user32.GetWindowDisplayAffinity(window, ctypes.byref(now))
        user32.DestroyWindow(window)
        return f"{name}: {', '.join(said)}; now {AFFINITY.get(now.value, now.value)}"

    return {
        "remote": bool(user32.GetSystemMetrics(0x1000)),
        "tries": [
            one("an ordinary window", 0, "ask"), one("a layered window", layered, "ask"),
            one("asked, then layered", 0, "ask", layered), one("layered, plain, asked, layered", layered, 0, "ask", layered),
        ],
    }  # fmt: skip


def look(asked):
    if asked.get("try"):
        return tries()
    if sys.platform != "win32":
        return {}
    from ctypes import wintypes

    user32, gdi32 = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("gdi32")
    dwmapi = ctypes.WinDLL("dwmapi")
    user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetWindowDisplayAffinity.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetLayeredWindowAttributes.argtypes = [
        wintypes.HWND, ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(ctypes.c_ubyte), ctypes.POINTER(wintypes.DWORD),
    ]  # fmt: skip
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.GetDC.argtypes, user32.GetDC.restype = [wintypes.HWND], wintypes.HDC
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    gdi32.GetPixel.argtypes, gdi32.GetPixel.restype = [wintypes.HDC, ctypes.c_int, ctypes.c_int], wintypes.DWORD
    dwmapi.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    window = int(asked["window"])
    out = {"visible": bool(user32.IsWindowVisible(window)), "style": styles(user32.GetWindowLongW(window, -20))}
    affinity, cloaked = wintypes.DWORD(), wintypes.DWORD()
    if user32.GetWindowDisplayAffinity(window, ctypes.byref(affinity)):
        out["affinity"] = AFFINITY.get(affinity.value, affinity.value)
    if not dwmapi.DwmGetWindowAttribute(window, 14, ctypes.byref(cloaked), 4):
        out["cloaked"] = cloaked.value
    key, alpha, flags = wintypes.DWORD(), ctypes.c_ubyte(), wintypes.DWORD()
    # It fails for a window that is drawn with UpdateLayeredWindow, and says the opacity after setOpacity.
    done = user32.GetLayeredWindowAttributes(window, ctypes.byref(key), ctypes.byref(alpha), ctypes.byref(flags))
    out["attributes"] = {"alpha": alpha.value, "flags": flags.value} if done else None
    screen = user32.GetDC(None)
    for name in ("middle", "corner"):
        out[name] = colour(gdi32.GetPixel(screen, int(asked[name]["x"]), int(asked[name]["y"])))
    user32.ReleaseDC(None, screen)
    return out


def running():
    """One line for each window in view of the Colleo that runs."""
    from ctypes import wintypes

    import win32

    user32 = win32.user32
    user32.GetWindowDisplayAffinity.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    kernel32 = win32.kernel32
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
    ]  # fmt: skip
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    out = []

    def program(pid):
        path, size = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
        process = kernel32.OpenProcess(0x1000, False, pid)  # only to ask its name
        if not process:
            return ""
        kernel32.QueryFullProcessImageNameW(process, 0, path, ctypes.byref(size))
        kernel32.CloseHandle(process)
        return path.value.rpartition("\\")[2]

    def one(window, _):
        if program(win32.pid_of(window)).lower() != "colleo.exe" or not user32.IsWindowVisible(window):
            return True
        title, now = ctypes.create_unicode_buffer(200), wintypes.DWORD()
        user32.GetWindowTextW(window, title, 200)
        known = user32.GetWindowDisplayAffinity(window, ctypes.byref(now))
        style = " ".join(styles(user32.GetWindowLongW(window, -20)))
        how = "KEPT OUT   " if known and now.value == 0x11 else "IN CAPTURES"
        out.append(f"{how} {title.value!r} ({win32.class_of(window)}) {style}")
        return True

    user32.EnumWindows(win32.ENUM(one), 0)
    return out or ["no window of Colleo is in view"]


if __name__ == "__main__":
    if "--running" in sys.argv:
        sys.path.insert(0, __file__.rpartition("\\")[0])  # -I leaves it out
        print("\n".join(running() if sys.platform == "win32" else ["only on Windows"]))
        sys.exit()
    if sys.platform == "win32":
        ctypes.WinDLL("user32").SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    for line in sys.stdin:
        try:
            said = look(json.loads(line))
        except Exception as e:  # the report says it, and the next window is still looked at
            said = {"error": f"{type(e).__name__}: {e}"}
        print(json.dumps(said), flush=True)
