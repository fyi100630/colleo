"""What the app keeps: settings, task history and task memory.

Settings are one JSON file in the user's config folder, history one in the data
folder. The memory file is the Mac app's (`~/.colleo/memory.json`), with its
rules for what is never kept. Keys are not here: they stay in the login keyring.
"""

import json
import os
import re
import stat
from datetime import datetime, timezone
from pathlib import Path

from ink import brain_module

DEFAULTS = {
    "mode": "background",
    "provider": "",
    "model": "",
    "pickedForMe": False,  # what works with what is on this computer, not the user's own choice
    "before": [],  # the provider and model before a plan was turned on
    "agyAsMainModel": False,
    "riskyConnections": [],
    "colleoAI": False,  # the signed-in account has the included AI
    "driveConsent": False,
    "phoneControl": False,  # paired phones may use the mouse and keyboard (the brain keeps the real answer)
    "confirmRisky": False,  # Auto mode, as on the Mac
    "smartSafety": True,  # a model on this computer names what a step does (judge.py)
    "countdown": 120,
    "dismissOnSubmit": True,
    "speed": 0.5,
    "drawingOn": True,
    "onboarded": False,
    "onboardingStep": "",
    "disclosed": False,  # the wizard's page about what is sent was agreed to
    "captureMode": "screen",
    "backgroundOn": "own",  # Colleo's own screen, or "app": the app the user is in
    "ownKeyring": False,  # apps on Colleo's own screen may use the user's keyring
    "privateApp": "",
    "speechModel": "",
    "voiceSource": "computer",
    "voiceLanguage": "",
    "voiceLocal": False,
    "voiceOn": False,
    "voiceEngine": "system",
    "microphone": "",
    "liveProvider": "",
    "showPreview": True,
    "pipOrigin": None,
    "planAutoAccept": False,
    "planAutoSeconds": 10,
    "showPlanNote": True,
    "memory": True,
    "seeColleo": False,
    "language": "",
    "talk": "ctrl+space",
    "open": "ctrl+alt+space",  # GNOME keeps Super+Shift+Space for the keyboard layout
    "call": "",
    "walkie": "",
    "stop": "",  # the user's own, next to Esc twice
    "choreOrder": ["main"],
    "choreModels": {},  # the model each helper uses for chores, by its id
    "paidFallback": False,
    "orbX": None,
    "dialogue": None,
    "showIsland": True,
    "dashboardMotion": "showy",
    "dashboardSounds": False,
    "screenAlways": [],  # colleagues who may always use the front screen, by their id
    "teamDrafts": [],  # colleagues set up before the brain was there
    "boardOrder": {},  # project -> its pins as the user arranged them
    "screenRoles": {},  # display -> none, mine, dashboard, wall, control
}
CHOICES = {
    "dashboardMotion": ("calm", "lively", "showy"),
    "mode": ("dry-run", "guide", "background", "drive"),
    "captureMode": ("screen", "app"),
    "backgroundOn": ("own", "app"),
    "voiceSource": ("computer", "provider"),
    "voiceEngine": ("system", "openai"),
}
LIMITS = {"countdown": (30, 120), "planAutoSeconds": (3, 120), "speed": (0, 1)}
MAX_HISTORY = 200


def config_dir(env=os.environ):
    if os.name == "nt":  # with the user's profile when it moves between computers
        return Path(env.get("APPDATA") or Path.home() / "AppData/Roaming") / "Colleo"
    return Path(env.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "colleo"


def data_dir(env=os.environ):
    if os.name == "nt":
        return Path(env.get("LOCALAPPDATA") or Path.home() / "AppData/Local") / "Colleo"
    return Path(env.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "colleo"


def write_private(path, value):
    """JSON only its owner can read, whole or not at all."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(value, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def read_json(path, default):
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default
    return value if isinstance(value, type(default)) else default


def valid(key, value):
    """`value` when the setting can take it, else None."""
    if key not in DEFAULTS:
        return None
    if key in CHOICES:
        return value if value in CHOICES[key] else None
    if key in LIMITS:
        low, high = LIMITS[key]
        ok = isinstance(value, (int, float)) and not isinstance(value, bool)
        return min(high, max(low, value)) if ok else None
    default = DEFAULTS[key]
    if default is None:
        return value
    return value if isinstance(value, type(default)) else None


class Settings:
    def __init__(self, path=None):
        self.path = path or config_dir() / "app.json"
        saved = read_json(self.path, {})
        self.values = {k: v if (v := valid(k, saved.get(k))) is not None else d for k, d in DEFAULTS.items()}

    def __getitem__(self, key):
        return self.values[key]

    def set(self, key, value):
        """True when it changed something."""
        value = valid(key, value) if value is not None or DEFAULTS.get(key, 0) is not None else None
        if key not in DEFAULTS or (value is None and DEFAULTS[key] is not None) or self.values[key] == value:
            return False
        self.values[key] = value
        try:
            write_private(self.path, self.values)
        except OSError:
            pass  # kept for this run
        return True


class History:
    def __init__(self, path=None):
        self.path = path or data_dir() / "history.json"
        self.tasks = [t for t in read_json(self.path, []) if isinstance(t, dict) and t.get("run")]
        for t in self.tasks:
            if t.get("state") in ("active", "queued"):
                t["state"] = "stopped"  # the app ended before the task did

    def save(self):
        del self.tasks[MAX_HISTORY:]
        try:
            write_private(self.path, self.tasks)
        except OSError:
            pass


# ---- memory (app/Sources/ColleoCore/Memory.swift)

MAX_ENTRIES = 12
MAX_ENTRY = 200
MAX_CONTEXT = 1500
_REMEMBER = ("remember that ", "remember: ", "remember ")
_PREFER = ("i prefer ", "i always ", "i never ", "i like ", "i use ", "call me ", "always ", "never ", "my name is ")


def stated_preference(text):
    t = text.strip()
    low = t.lower()
    for p in _REMEMBER:
        if low.startswith(p):
            return t[len(p) :]
    return t if low.startswith(_PREFER) else None


def looks_secret(word):
    core = word.strip("!\"#%&'()*,-./:;?@[\\]_{}")
    return (
        len(core) >= 20
        and re.fullmatch(r"[\w\-./+=]+", core) is not None
        and any(c.isdigit() for c in core)
        and any(c.isalpha() for c in core)
    )


def clean(text):
    if any(w in text.lower() for w in ("password", "passcode", "api key", "secret", "token")):
        return None
    return " ".join(w for w in text.split() if not looks_secret(w))[:MAX_ENTRY] or None


class Memory:
    def __init__(self, folder=None):
        self.path = (folder or Path.home() / ".colleo") / "memory.json"
        saved = read_json(self.path, {})
        self.tasks, self.preferences = (
            [e for e in saved.get(k, []) if isinstance(e, dict) and isinstance(e.get("text"), str)]
            for k in ("tasks", "preferences")
        )

    def record(self, task, now=None):
        at = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")
        for kind, text in (("tasks", task), ("preferences", stated_preference(task) or "")):
            text = clean(text)
            if not text or (kind == "preferences" and not clean(task)):
                continue
            rest = [e for e in getattr(self, kind) if e["text"].lower() != text.lower()]
            setattr(self, kind, [{"text": text, "at": at}, *rest][:MAX_ENTRIES])
        self.save()

    def save(self):
        folder = self.path.parent
        try:
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            info = folder.stat()
            # Windows keeps the profile to its user without such bits.
            if os.name != "nt":
                if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o002:
                    return  # someone else could change it
                if stat.S_IMODE(info.st_mode) & 0o020 and not brain_module("datadir").own_group(info.st_gid):
                    return
            write_private(self.path, {"version": 1, "tasks": self.tasks, "preferences": self.preferences})
        except OSError:
            pass

    def clear(self):
        self.tasks, self.preferences = [], []
        self.path.unlink(missing_ok=True)

    def context(self):
        """What goes with each request."""
        lines = []
        if self.preferences:
            lines.append("Stated preferences: " + " | ".join(e["text"] for e in self.preferences))
        if self.tasks:
            lines.append("Recent tasks (newest first): " + " | ".join(e["text"] for e in self.tasks))
        return "\n".join(lines)[:MAX_CONTEXT]
