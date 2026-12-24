"""What this desktop offers: its permissions, its stop key, starting at login."""

import os
import re
import shutil
import subprocess
from pathlib import Path

APP_ID = "ai.colleo.app"
STOP_KEYS = ("ctrl+shift+escape", "shift+super+escape", "ctrl+super+escape")  # the first one that is free
MEDIA_KEYS = "org.gnome.settings-daemon.plugins.media-keys"
CUSTOM = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/"
SLOTS = {"stop": "colleo-stop", "open": "colleo-open", "own": "colleo-own-stop"}


def wayland(env=os.environ):
    return env.get("XDG_SESSION_TYPE") == "wayland" or bool(env.get("WAYLAND_DISPLAY"))


def gnome(env=os.environ):
    return "GNOME" in env.get("XDG_CURRENT_DESKTOP", "").upper().split(":")


# The names this app and its client use, where GNOME has others.
GNOME = {"delete": "BackSpace", "forwarddelete": "Delete", "pageup": "Page_Up", "pagedown": "Page_Down", ",": "comma",
         ".": "period", "/": "slash", ";": "semicolon", "'": "apostrophe", "[": "bracketleft", "]": "bracketright",
         "\\": "backslash", "-": "minus", "=": "equal", "`": "grave"}  # fmt: skip


def accelerator(keys):
    """ctrl+alt+space as GNOME writes it: <Control><Alt>space."""
    *mods, key = keys.split("+")
    names = {"ctrl": "<Control>", "alt": "<Alt>", "shift": "<Shift>", "super": "<Super>"}
    return "".join(names[m] for m in mods) + (
        GNOME.get(key) or (key if len(key) == 1 or key == "space" else key.capitalize())
    )


def keys(accel):
    """<Primary><Alt>t as this app writes it: ctrl+alt+t. "" when it is no key."""
    mods = {m.lower() for m in re.findall(r"<(\w+)>", accel)}
    key = re.sub(r"<\w+>", "", accel).lower()
    key = next((ours for ours, theirs in GNOME.items() if theirs.lower() == key), key)
    has = {"ctrl": mods & {"control", "primary", "ctrl"}, "alt": mods & {"alt", "mod1"},
           "shift": mods & {"shift"}, "super": mods & {"super", "mod4"}}  # fmt: skip
    return "+".join([*(m for m, on in has.items() if on), key]) if key and key != "disabled" else ""


def described(text):
    """The portal's words for a shortcut as people read them: "Press <Control><Alt>space" is Ctrl + Alt + Space."""
    accel = re.search(r"(<\w+>)+\S+", text)
    return shown(keys(accel[0])) if accel else text


def shown(combo):
    """ctrl+shift+escape as people read it: Ctrl + Shift + Esc."""
    names = {"escape": "Esc", "pageup": "Page Up", "pagedown": "Page Down"}
    return " + ".join(names.get(k, k.capitalize()) for k in combo.split("+"))


# What nearly every app uses: taking one of these would take it from all of them.
EVERYWHERE = {
    "ctrl+c": "Copy", "ctrl+v": "Paste", "ctrl+x": "Cut", "ctrl+z": "Undo", "ctrl+shift+z": "Redo", "ctrl+a": "Select All",
    "ctrl+s": "Save", "ctrl+p": "Print", "ctrl+n": "New", "ctrl+o": "Open", "ctrl+f": "Find", "ctrl+t": "New Tab",
    "ctrl+w": "Close Window", "ctrl+q": "Quit", "alt+f4": "Close Window", "alt+tab": "the app switcher",
    "super+l": "Lock Screen", "super+tab": "the app switcher", "ctrl+alt+forwarddelete": "Log Out",
}  # fmt: skip
BINDINGS = ("org.gnome.desktop.wm.keybindings", "org.gnome.shell.keybindings", "org.gnome.mutter.keybindings",
            "org.gnome.mutter.wayland.keybindings", MEDIA_KEYS)  # fmt: skip


class Desktop:
    def __init__(self, gio, command):
        self.gio, self.command = gio, command
        self.portal_shortcuts = self._portal_has("GlobalShortcuts") if wayland() else True
        self.forgets_shapes = wayland() and gnome() and 0 < self._shell_version() < 46

    def _shell_version(self):
        try:
            bus = self.gio.bus_get_sync(self.gio.BusType.SESSION, None)
            shell = self.gio.DBusProxy.new_sync(
                bus, 0, None, "org.gnome.Shell", "/org/gnome/Shell", "org.gnome.Shell", None
            )
            return int(shell.get_cached_property("ShellVersion").unpack().split(".")[0])
        except Exception:  # noqa: BLE001 - another desktop, or one that does not say
            return 0

    def _portal_has(self, name):
        try:
            bus = self.gio.bus_get_sync(self.gio.BusType.SESSION, None)
            proxy = self.gio.DBusProxy.new_sync(
                bus, 0, None, "org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop",
                "org.freedesktop.portal." + name, None,
            )  # fmt: skip
            return proxy.get_cached_property("version") is not None
        except Exception:  # noqa: BLE001 - no bus, no portal: not offered
            return False

    def reserved(self):
        """The keys this desktop uses already, with what for."""
        out = dict(EVERYWHERE)
        source = self.gio.SettingsSchemaSource.get_default()
        for name in BINDINGS if source else ():
            schema = source.lookup(name, True)
            if not schema:
                continue
            settings = self.gio.Settings.new(name)
            for key in schema.list_keys():
                kind = schema.get_key(key).get_value_type().dup_string()
                if key == "custom-keybindings" or kind not in ("as", "s"):
                    continue
                for accel in settings.get_strv(key) if kind == "as" else [settings.get_string(key)]:
                    if combo := keys(accel):
                        out[combo] = schema.get_key(key).get_summary() or key.replace("-", " ")
        return out

    # ---- the stop key, for a Wayland desktop that lets no app watch for Esc

    @property
    def needs_stop_key(self):
        return not self.portal_shortcuts

    def _schema(self):
        source = self.gio.SettingsSchemaSource.get_default()
        return gnome() and source and source.lookup(MEDIA_KEYS, True) is not None

    @property
    def stop_key(self):
        """The system shortcut that stops Colleo, as "ctrl+shift+escape"; "" when there is none that works."""
        if not self.needs_stop_key or not self._schema():
            return ""
        path = CUSTOM + SLOTS["stop"] + "/"
        if path not in self.gio.Settings.new(MEDIA_KEYS).get_strv("custom-keybindings"):
            return ""
        entry = self.gio.Settings.new_with_path(MEDIA_KEYS + ".custom-keybinding", path)
        bound = keys(entry.get_string("binding"))
        # The user can change it in the desktop's own settings. The desktop never
        # hands on keys that it uses itself, so those would stop nothing.
        return "" if bound in self.reserved() else bound

    @property
    def can_add_stop_key(self):
        return self.needs_stop_key and bool(self._schema()) and not self.stop_key

    @property
    def free_stop_key(self):
        taken = self.reserved()
        return next((k for k in STOP_KEYS if k not in taken), STOP_KEYS[0])

    def bind(self, slot, name, keys, option):
        """Add one of the user's own custom shortcuts, as Settings > Keyboard does. They can change or remove it there."""
        path = CUSTOM + SLOTS[slot] + "/"
        entry = self.gio.Settings.new_with_path(MEDIA_KEYS + ".custom-keybinding", path)
        entry.set_string("name", name)
        entry.set_string("command", f"{self.command} {option}")
        entry.set_string("binding", keys)
        root = self.gio.Settings.new(MEDIA_KEYS)
        paths = root.get_strv("custom-keybindings")
        if path not in paths:
            root.set_strv("custom-keybindings", [*paths, path])
        self.gio.Settings.sync()

    def unbind(self, slot):
        path, root = CUSTOM + SLOTS[slot] + "/", self.gio.Settings.new(MEDIA_KEYS)
        paths = root.get_strv("custom-keybindings")
        if path in paths:
            root.set_strv("custom-keybindings", [p for p in paths if p != path])
            self.gio.Settings.sync()

    def install_stop_key(self, open_keys, own_keys):
        if self._schema():
            self.bind("stop", "Stop Colleo", accelerator(self.stop_key or self.free_stop_key), "--stop")
            for slot, name, combo, option in (("open", "Open Colleo", open_keys, "--open"), ("own", "Stop Colleo, your own keys", own_keys, "--stop")):  # fmt: skip
                if combo:
                    self.bind(slot, name, accelerator(combo), option)
                else:
                    self.unbind(slot)

    # ---- what Colleo may do here

    def _apps_readable(self):
        source = self.gio.SettingsSchemaSource.get_default()
        name = "org.gnome.desktop.interface"
        if not source or source.lookup(name, True) is None:
            return True
        return self.gio.Settings.new(name).get_boolean("toolkit-accessibility")

    def allow_apps(self):
        self.gio.Settings.new("org.gnome.desktop.interface").set_boolean("toolkit-accessibility", True)

    def permissions(self, microphones, words):
        w = words
        rows = [
            {
                "id": "apps", "name": w("Press buttons and type"), "ok": self._apps_readable(),
                "act": None if self._apps_readable() else "Allow",
                "why": w("Press buttons and type for you." if wayland() else "Press buttons and type for you. Stops the moment you touch the mouse."),
            },
            {
                "id": "screen", "name": w("Screen Recording"), "ok": True, "act": None,
                "why": w("Ubuntu asks you what to share each time Colleo connects.")
                if wayland() else w("See your screen, so it knows where to click."),
            },
            {
                "id": "microphone", "name": w("Microphone"), "ok": bool(microphones), "act": "Open Settings",
                "why": w("Hear you while you hold the talk keys."),
            },
        ]  # fmt: skip
        if self.needs_stop_key:
            has = bool(self.stop_key)
            why = (
                "{0} stops everything. Colleo adds it to your keyboard shortcuts; without it, it only plans and points."
            )
            rows.append(
                {
                    "id": "stop",
                    "name": w("Stop shortcut"),
                    "ok": has,
                    "why": w(why, shown(self.stop_key or self.free_stop_key)),
                    "act": None if has else "Allow",
                }
            )
        return rows

    # ---- start at login

    @property
    def autostart(self):
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
        return base / "autostart" / f"{APP_ID}.desktop"

    def login(self, on):
        if not on:
            return self.autostart.unlink(missing_ok=True)
        self.autostart.parent.mkdir(parents=True, exist_ok=True)
        self.autostart.write_text(
            "[Desktop Entry]\nType=Application\nName=Colleo\n"
            f"Exec={self.command} --background\nIcon={APP_ID}\nX-GNOME-Autostart-enabled=true\n",
            encoding="utf-8",
        )


def qr(text):
    """The code as rows of "#" and " ", or None without the `qrencode` tool."""
    if not shutil.which("qrencode"):
        return None
    done = subprocess.run(
        ["qrencode", "-t", "ASCII", "-m", "1", "-o", "-", text], capture_output=True, text=True, timeout=5
    )
    # Two characters wide and one high for each square.
    return [row[::2] for row in done.stdout.splitlines()] or None
