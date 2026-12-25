"""What Windows says of a window, for shell/drawtest.js: how it is drawn, whether
it is kept out of captures, and which colours the screen has where it is. A
line of JSON in, a line out. Elsewhere it knows nothing."""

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


def look(asked):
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


if __name__ == "__main__":
    if sys.platform == "win32":
        ctypes.WinDLL("user32").SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    for line in sys.stdin:
        try:
            said = look(json.loads(line))
        except Exception as e:  # the report says it, and the next window is still looked at
            said = {"error": f"{type(e).__name__}: {e}"}
        print(json.dumps(said), flush=True)
