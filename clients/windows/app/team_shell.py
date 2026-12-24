"""The team's windows (clients/linux/app/team_windows.py) with what they need of Windows."""

import os
import subprocess
from pathlib import Path

import computer
import desktop
import parts
import team_windows
import voices
import win32

PICTURES = [("Pictures", ["png", "jpg", "jpeg", "gif", "webp", "heic", "mp4", "mov", "pdf"])]
SOUNDS = {"finished": "Windows Notify System Generic.wav", "asks": "Windows Notify Messaging.wav"}
TEXT = {".patch", ".diff"}


class TeamShell(team_windows.TeamWindows):
    def __init__(self, ui):
        super().__init__(ui)
        self.hearing = voices.Hearing(parts.launcher)
        self.voices = parts.ColleagueVoices(ui.speech_out, lambda *said: ui.later(ui.app.on_speaking, *said))

    # ---- the displays

    def displays(self):
        out, seen = [], {}
        for i, d in enumerate(self.ui.all_displays):
            name = d.name or f"{i + 1}"
            seen[name] = seen.get(name, 0) + 1
            key = name if seen[name] == 1 else f"{name} {seen[name]}"
            b = d.bounds
            out.append({"key": key, "name": name, "primary": d.primary, "w": b.width, "h": b.height, "x": b.x, "y": b.y, "monitor": d})  # fmt: skip
        return out

    def monitor_at(self, x, y):
        return self.ui.display_of(x, y)

    def reserved(self):
        """The displays agents leave alone, as the client counts."""
        all_, _, _, keys = self.plan()
        return [list(d["monitor"].px) for d in all_ if d["key"] in keys]

    # ---- sound and rest

    def sound(self, name):
        try:
            import winsound

            file = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Media" / SOUNDS[name]
            winsound.PlaySound(str(file), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
        except (ImportError, RuntimeError):
            pass  # no sound is no harm

    def idle(self):
        return win32.idle()

    # ---- files

    @staticmethod
    def _pdf(*args):
        out = subprocess.run([computer.launcher(), "pdf", *args], capture_output=True, timeout=30)
        return out.stdout if out.returncode == 0 else b""

    def pdf_page(self, path, n):
        """One page as a PNG. Slow: call it on a thread."""
        key = (path, os.path.getmtime(path), n)
        if key not in self.pages:
            while len(self.pages) >= 40:
                self.pages.pop(next(iter(self.pages)))
            self.pages[key] = self._pdf(path, str(n))
        return self.pages[key]

    def pdf_length(self, path):
        said = self._pdf(path).strip()
        return int(said) if said.isdigit() else 1

    def choose_folder(self, view):
        title = self.ui.say("Choose the project's folder, or make a new one")

        def picked(path):
            path = path or ""
            history = bool(path) and any((p / ".git").exists() for p in [Path(path), *Path(path).parents])
            view.page.call("picked_folder", path, history)

        self.ui.shell.ask("pick", picked, id=view.id, folder=True, title=title)

    def choose_file(self, view, project):
        w, app = self.ui.say, self.ui.app
        kinds = [{"name": w(name), "extensions": list_} for name, list_ in PICTURES]

        def picked(path):
            if path:
                app.team_command("board.add", text="", file=path, **({"project": project} if project else {}))
                app.act_team_page(tab="Board")
                self.ui.changed()

        name = w("Put on the board")
        self.ui.shell.ask("pick", picked, id=view.id, folder=False, title=name, button=name, filters=kinds)

    def open_patch(self, path):
        """The changes of a finished project, in Notepad: `.patch` belongs to no program of Windows."""
        known = any(path == (p.get("changes") or {}).get("patch") for p in self.ui.app.projects_on)
        if known and Path(path).suffix in TEXT:
            root = os.environ.get("SystemRoot", r"C:\Windows")
            subprocess.Popen([rf"{root}\System32\notepad.exe", path])


assert desktop.APP_ID
