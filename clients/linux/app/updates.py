"""Updates (app/Sources/ColleoApp/UpdateController.swift, ColleoCore/UpdateCheck.swift).

The brain's own command asks GitHub, checks the signed manifest and fetches the file
(src/colleo/update.py). Nothing is asked until the user clicks, two questions come
before anything is installed, and nothing is installed during a task. The package is
put in place by /usr/lib/colleo/update, as administrator; the version before it stays
on this computer, and two failed starts of the brain in a row offer it again.
"""

import json
import re
import subprocess
from pathlib import Path

HELPER = "/usr/lib/colleo/update"
PREVIOUS = Path("/var/lib/colleo/previous.deb")
UNREADABLE = "Colleo could not read the update check's answer. Try again later."
STOP_FIRST = "Stop the current task first. Colleo restarts to install the update."
FAILURES = 2  # starts of the brain in a row before going back is offered
VERSION = re.compile(r"(0|[1-9]\d{0,5})\.(0|[1-9]\d{0,5})\.(0|[1-9]\d{0,5})")


def number(text):
    m = VERSION.fullmatch(text or "")
    return tuple(map(int, m.groups())) if m else None


def parse(out, current):
    """What the command said, as a dict with `status`; anything odd is a plain failure."""
    line = next((x for x in reversed(out.splitlines()) if x.startswith("{")), "")
    try:
        d = json.loads(line)
        status = d["status"]
    except (ValueError, KeyError, TypeError):
        return {"status": "error", "error": UNREADABLE}
    if status == "up_to_date":
        return {**d, "message": d.get("message") or "Colleo is up to date."}
    if status in ("no_key", "no_build"):
        return d if d.get("message") else {**d, "message": "This build cannot verify updates."}
    if status == "error":
        return {**d, "error": d.get("error") or UNREADABLE}
    asset, version = d.get("asset") or {}, d.get("version")
    good = status in ("available", "downloaded") and d.get("tag") == f"v{version}" and asset.get("size", 0) > 0
    if not good or len(asset.get("sha256") or "") != 64:
        return {"status": "error", "error": UNREADABLE, "releases_url": d.get("releases_url")}
    if not number(version) or number(version) <= (number(current) or (0, 0, 0)):
        why = f"The update would not be newer than {current}, so it was refused."
        return {"status": "error", "error": why, "releases_url": d.get("releases_url")}
    if status == "downloaded" and not Path(str(d.get("path") or "")).is_absolute():
        return {"status": "error", "error": UNREADABLE, "releases_url": d.get("releases_url")}
    return d


def size(n):
    return f"{n / 1e6:.1f} MB" if n < 1e8 else f"{n / 1e6:.0f} MB"


class Updates:
    """`port`: ask(title, text, buttons, safe) -> index or None, work(fn, done), busy(), leave(relaunch),
    changed(), open(url), words. `run`: the command that starts the brain's tools."""

    platform = "ubuntu-amd64"  # as the release's manifest calls it

    def __init__(self, run, port, current, folder, helper=HELPER, previous=PREVIOUS):
        self.run, self.port, self.current, self.folder = run, port, current, Path(folder)
        self.helper, self.previous = helper, previous
        self.phase, self.offer, self.percent = "idle", None, 0

    # ---- the button and the menu line

    @property
    def title(self):
        v = self.offer and self.offer["version"]
        return {
            "idle": "Check for Updates…", "checking": "Checking for Updates…", "available": f"Download Colleo {v}…",
            "downloading": f"Downloading Colleo {v}… {self.percent}%", "ready": f"Restart to Install Colleo {v}…",
            "installing": "Installing…",
        }[self.phase]  # fmt: skip

    def view(self):
        return {
            "title": self.port.words(self.title), "on": self.phase in ("idle", "available", "ready"),
            "ready": self.phase == "ready", "back": self.back_to,
        }  # fmt: skip

    def go(self, phase, offer=None):
        self.phase, self.offer = phase, offer or self.offer
        self.port.changed()

    def step(self):
        """What the button does now."""
        if self.phase == "idle":
            self.check()
        elif self.phase == "available":
            self.ask_download()
        elif self.phase == "ready":
            self.ask_restart()

    # ---- look, fetch, put in place

    def command(self, *argv):
        return [self.run(), "update", *argv, "--current", self.current, "--platform", self.platform]

    def check(self):
        self.go("checking")

        def look():
            try:
                r = subprocess.run(self.command("check", "--json"), capture_output=True, text=True, timeout=60)
                return parse(r.stdout, self.current)
            except (OSError, subprocess.TimeoutExpired):
                return {"status": "error", "error": "The update check did not finish. Try again later."}

        def done(d):
            self.go("idle")
            if d["status"] == "available":
                self.go("available", d)
                self.ask_download()
            else:
                self.tell(d)

        self.port.work(look, done)

    def ask_download(self):
        o = self.offer
        text = f"{size(o['asset']['size'])} from GitHub. Colleo checks its signature before anything is installed."
        title = f"Colleo {o['version']} is available (you have {self.current}). Download?"
        pick = self.port.ask(title, text, ["Download", "Later", "Release notes"], None)
        if pick == 0:
            self.download()
        elif pick == 2 and o.get("notes_url"):
            self.port.open(o["notes_url"])

    def download(self):
        self.percent = 0
        self.go("downloading")

        def fetch():
            argv = [*self.command("download", "--json", "--progress"), "--to", str(self.folder)]
            try:
                p = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            except OSError:
                return {"status": "error", "error": "The download did not finish. Try again later."}
            for line in p.stderr:
                try:
                    at = json.loads(line)
                    self.port.soon(self.got, int(at["progress"] * 100 / max(at["total"], 1)))
                except (ValueError, KeyError, TypeError):
                    continue
            out = p.stdout.read()
            p.wait()
            return parse(out, self.current)

        def done(d):
            if d["status"] == "downloaded":
                self.go("ready", d)
                return self.ask_restart()
            self.go("idle")
            return self.tell(d)

        self.port.work(fetch, done)

    def got(self, percent):
        if self.phase == "downloading" and percent != self.percent:
            self.percent = percent
            self.port.changed()

    def ask_restart(self):
        text = f"Colleo {self.offer['version']} is downloaded and verified. Colleo quits and opens again."
        if self.port.ask("Ready. Restart and install?", text, ["Restart", "Later"], 1) == 0:
            if self.port.busy():
                self.port.ask(STOP_FIRST, "", ["OK"], None)
            else:
                self.install()

    def install(self):
        o = self.offer
        self.go("installing")

        def put():
            return self.root("install", o["path"], o["asset"]["sha256"], o["version"])

        def done(why):
            if why is None:
                return self.go("ready")  # the password was not given: nothing happened
            Path(o["path"]).unlink(missing_ok=True)
            if why:
                self.go("idle")
                return self.fail(why, o.get("releases_url"))
            self.save({"from": self.current, "to": o["version"], "failed": 0, "well": False})
            return self.port.leave()

        self.port.work(put, done)

    def root(self, *argv):
        """Runs the helper as administrator. "" when it worked, None when the user said no, else why not."""
        try:
            r = subprocess.run(["pkexec", self.helper, *argv], capture_output=True, text=True)
        except OSError as e:
            return f"Could not replace Colleo ({e.strerror}). Nothing was changed."
        if r.returncode in (126, 127):  # dismissed, or not allowed
            return None
        return "" if r.returncode == 0 else (r.stderr.strip().splitlines() or ["apt"])[-1]

    # ---- the version before

    @property
    def state(self):
        return self.folder / "state.json"

    def load(self):
        try:
            return json.loads(self.state.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def save(self, d):
        self.folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.state.write_text(json.dumps(d), encoding="utf-8")

    @property
    def back_to(self):
        s = self.load()
        failed = s.get("to") == self.current and not s.get("well") and s.get("failed", 0) >= FAILURES
        return s["from"] if failed and self.previous.exists() else None

    def brain(self, well):
        """After an update: one good start of the brain confirms it, two failures in a row offer to go back."""
        s = self.load()
        if s.get("to") != self.current or s.get("well"):
            return
        self.save({**s, "well": well, "failed": 0 if well else s.get("failed", 0) + 1})
        if self.back_to:
            self.port.soon(self.ask_back)

    def ask_back(self):
        old = self.back_to
        if not old:
            return
        text = (
            f"Colleo {self.current}'s brain did not start twice in a row. Going back restores the version you had "
            "before the update."
        )
        if self.port.ask(f"Go back to Colleo {old}?", text, [f"Go back to {old}", f"Keep {self.current}"], 1) != 0:
            return
        if self.port.busy():
            self.port.ask(STOP_FIRST, "", ["OK"], None)
            return

        def done(why):
            if why:
                self.fail(why, None)
            elif why is not None:
                self.save({})
                self.port.leave()

        self.port.work(lambda: self.root("back"), done)

    # ---- words

    def tell(self, d):
        if d["status"] == "error":
            return self.fail(d["error"], d.get("releases_url"))
        page = d.get("releases_url") if d["status"] == "no_key" else None
        if self.port.ask(d["message"], "", ["OK", "View releases"] if page else ["OK"], None) == 1:
            self.port.open(page)
        return None

    def fail(self, why, page):
        if self.port.ask("Colleo could not update", why, ["OK", "View releases"] if page else ["OK"], None) == 1:
            self.port.open(page)
