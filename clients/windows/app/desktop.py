"""What this desktop offers: its permissions, its own shortcuts, starting at
login. The Windows side of clients/linux/app/desktop.py."""

import os
import subprocess

import qr as qr_code

try:
    import winreg
except ImportError:  # tests on another system
    winreg = None

APP_ID = "ai.colleo.app"
STOP_KEYS = ()  # Esc twice always works here
RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
MICROPHONE = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"
THEME = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"


def wayland():
    """The questions a Wayland desktop puts to the user do not exist here."""
    return False


def shown(combo):
    """ctrl+alt+space as people read it: Ctrl + Alt + Space."""
    names = {
        "escape": "Esc",
        "pageup": "Page Up",
        "pagedown": "Page Down",
        "super": "Win",
        "delete": "Backspace",
        "forwarddelete": "Delete",
    }
    return " + ".join(names.get(k, k.capitalize()) for k in combo.split("+"))


def described(text):
    return text


# What nearly every app uses, and what Windows keeps for itself.
RESERVED = {
    "ctrl+c": "Copy", "ctrl+v": "Paste", "ctrl+x": "Cut", "ctrl+z": "Undo", "ctrl+y": "Redo", "ctrl+a": "Select All",
    "ctrl+s": "Save", "ctrl+p": "Print", "ctrl+n": "New", "ctrl+o": "Open", "ctrl+f": "Find", "ctrl+t": "New Tab",
    "ctrl+w": "Close Window", "alt+f4": "Close Window", "alt+tab": "the app switcher", "ctrl+alt+tab": "the app switcher",
    "alt+escape": "the app switcher", "alt+space": "the window menu", "ctrl+escape": "Start", "ctrl+shift+escape": "Task Manager",
    "ctrl+alt+forwarddelete": "Log Out", "super+l": "Lock Screen", "super+tab": "the app switcher", "super+d": "Show Desktop",
    "super+e": "File Explorer", "super+r": "Run", "super+i": "Settings", "super+s": "Search", "super+v": "Clipboard History",
    "super+shift+s": "Screenshot", "super+space": "Input Language", "super+ctrl+space": "Input Language",
    "super+shift+space": "Input Language", "super+h": "Voice Typing", "super+a": "Quick Settings", "super+n": "Notifications",
    "super+x": "Start", "super+p": "Displays", "super+k": "Cast", "super+g": "Game Bar", "super+c": "Copilot",
}  # fmt: skip


def _read(path, name):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            return winreg.QueryValueEx(key, name)[0]
    except (OSError, AttributeError):
        return None


def light_taskbar():
    """The taskbar has a colour of its own, apart from the apps'."""
    return _read(THEME, "SystemUsesLightTheme") == 1


class Autostart:
    """Colleo in the user's own list of programs that start with Windows; Task Manager shows it there."""

    def __init__(self, command):
        self.command = command

    def exists(self):
        return bool(_read(RUN, "Colleo"))

    def set(self, on):
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN) as key:
            if on:
                winreg.SetValueEx(key, "Colleo", 0, winreg.REG_SZ, f'"{self.command}" --background')
            elif self.exists():
                winreg.DeleteValue(key, "Colleo")


class Desktop:
    needs_stop_key = can_add_stop_key = forgets_shapes = False
    portal_shortcuts, stop_key, free_stop_key = True, "", ""

    def __init__(self, command):
        self.autostart = Autostart(command)

    def reserved(self):
        return dict(RESERVED)

    def install_stop_key(self, open_keys, own_keys): ...

    def allow_apps(self): ...

    def login(self, on):
        self.autostart.set(on)

    def microphone_allowed(self):
        """Settings > Privacy > Microphone, for all apps and for desktop apps."""
        return "Deny" not in (_read(MICROPHONE, "Value"), _read(MICROPHONE + r"\NonPackaged", "Value"))

    def permissions(self, microphones, words):
        w = words
        heard = bool(microphones) and self.microphone_allowed()
        return [
            {
                "id": "apps", "name": w("Press buttons and type"), "ok": True, "act": None,
                "why": w("Press buttons and type for you. Stops the moment you touch the mouse."),
            },
            {
                "id": "screen", "name": w("Screen Recording"), "ok": True, "act": None,
                "why": w("See your screen, so it knows where to click."),
            },
            {
                "id": "microphone", "name": w("Microphone"), "ok": heard, "act": "Open Settings",
                "why": w("Hear you while you hold the talk keys."),
            },
        ]  # fmt: skip

    def open_settings(self, page):
        os.startfile(f"ms-settings:{page}")


def qr(text):
    """The code as rows of "#" and " ", with a border of one square."""
    try:
        return qr_code.rows(text)
    except ValueError:
        return None


def open_link(uri):
    """In the user's browser. Only web pages: `startfile` would also run a program."""
    if uri and uri.startswith("https://"):
        os.startfile(uri)


def powershell(script, *more, window=False):
    """Windows' own PowerShell on a script file, with nothing of the user's profile."""
    root = os.environ.get("SystemRoot", r"C:\Windows")
    program = rf"{root}\System32\WindowsPowerShell\v1.0\powershell.exe"
    argv = [program, "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), *more]
    flags = subprocess.CREATE_NEW_CONSOLE if window else subprocess.CREATE_NO_WINDOW
    return subprocess.Popen(argv, creationflags=flags | subprocess.CREATE_NEW_PROCESS_GROUP, close_fds=True)
