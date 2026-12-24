"""The optional browser plugin, followed as the Mac app follows it
(app/Sources/ColleoApp/BrowserPlugin.swift): `colleo browser …`, one line at a
time. Nothing is downloaded, copied or removed before the user presses a button."""

import json
import subprocess
import threading

from computer import launcher

OWN, ARDIA, OFF = "own", "ardia", "off"
NOTHING = {
    "supported": True,
    "ready": False,
    "ardia": False,
    "update": False,
    "use": OFF,
    "window": False,
    "size_mb": 0,
}


class Tool:
    """One of the brain's commands with its state, for a page of the settings."""

    command = ""

    def __init__(self, changed, idle, run=launcher):
        self.changed, self.idle, self.run = changed, idle, run
        self.status = None
        self.work = None  # None, "busy", "removing", "changing" or how much of a download is here
        self.problem = ""
        self.process = None

    def refresh(self):
        self._go(["status"])

    def remove(self):
        self._go(["remove"], "removing", lambda ok: ok and self.refresh())

    def cancel(self):
        p, self.process, self.work = self.process, None, None
        if p and p is not True:
            p.terminate()

    def take(self, line):
        """One line of its output."""
        if line.startswith("progress "):
            try:
                self.work = float(line.split()[-1])
            except ValueError:
                pass
        elif line.startswith("error "):
            self.problem = line[6:]
        elif line.startswith("{"):
            try:
                said = json.loads(line)
            except ValueError:
                return
            self.take_json(said)

    def _go(self, action, work=None, then=lambda ok: None, given=None):
        if self.process:
            return
        try:
            p = subprocess.Popen(
                [self.run(), self.command, *action],
                stdin=subprocess.PIPE if given else subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
            )  # fmt: skip
        except OSError:
            return
        self.process, self.work = p, work
        if work is not None:
            self.problem = ""

        def on_main(fn, *args):
            """Nothing more is heard from one that was cancelled."""

            def go():
                if self.process is p:
                    fn(*args)
                    self.changed()

            self.idle(go)

        def over(ok):
            self.process = self.work = None
            then(ok)

        def read():
            try:
                if given:
                    p.stdin.write(given)
                    p.stdin.close()
                for line in p.stdout:
                    on_main(self.take, line.strip())
            except (OSError, ValueError):
                pass
            on_main(over, p.wait() == 0)

        threading.Thread(target=read, daemon=True).start()


class Plugin(Tool):
    command = "browser"

    def __init__(self, changed, idle, run=launcher):
        super().__init__(changed, idle, run)
        self.end_transfer()

    def view(self):
        s = {**NOTHING, **(self.status or {})}
        return {
            **s, "work": self.work, "problem": self.problem, "sources": self.sources, "source": self.source,
            "sites": self.sites, "copied": self.copied,
        }  # fmt: skip

    # ---- what the page asks for

    def do(self, what, **more):
        act = {
            "refresh": self.refresh, "install": self.install, "use": self.use, "core": self.core, "remove": self.remove,
            "transfer": self.start_transfer, "look": self.look, "copy": self.copy, "end": self.end_transfer,
            "cancel": self.cancel, "sign-in": lambda: self._go(["sign-in"], "busy"),
            "import": lambda: self._go(["import"], "busy"), "hide": lambda: self._go(["hide"], "busy"),
            "forget": lambda: self._go(["forget"], "busy"),
        }[what]  # fmt: skip
        act(**more)
        self.changed()

    def know(self):
        """Asks once, for those who never opened the settings."""
        if self.status is None:
            self.refresh()

    def install(self, kit_only=False):
        def then(ok):
            if not ok:
                return
            if kit_only:
                self._go(["use", ARDIA], "busy")
            elif (self.status or {}).get("core") == "webkit":
                self._go(["core", "chromium"], "changing")
            else:
                self.refresh()

        self._go(["install", *(["ardia"] if kit_only else [])], 0.0, then)

    def use(self, use):
        if use == ARDIA and not (self.status or {}).get("ardia"):
            return self.install(kit_only=True)
        self._go(["use", use], "busy")

    def core(self, core):
        """An engine, or "auto": the team picks one for each website."""
        if core != "webkit" and not (self.status or {}).get("chromium"):
            return self.install()
        self._go(["core", core], "changing")

    def show(self, address):
        self._go(["show", address], "busy")

    def start_transfer(self):
        self.end_transfer()
        self._go(["sources"], "busy")

    def look(self, id):  # noqa: A002 - the page's own name
        self.source = next((s for s in self.sources or () if s["id"] == id), None)
        if self.source:

            def then(ok):
                if not ok:
                    self.source = None

            self._go(["sites", id], "busy", then)

    def copy(self, sites):
        if self.source and sites:
            self._go(["copy", self.source["id"]], "busy", given=json.dumps(sorted(sites)))

    def end_transfer(self):
        self.sources, self.source, self.sites, self.copied = None, None, [], None

    def take_json(self, said):
        if any(k in said for k in ("sources", "sites", "copied")):
            self.sources = said.get("sources", self.sources)
            self.sites = [s["site"] for s in said["sites"]] if "sites" in said else self.sites
            self.copied = said.get("copied", self.copied)
        elif "use" in said:
            self.status = said
