"""The optional sandboxes, followed as the Mac app follows them
(app/Sources/ColleoApp/RoomsPane.swift): `colleo rooms …`, one line at a time.
Nothing is downloaded, changed or deleted before the user presses a button."""

import json

from browser_plugin import Tool

NOTHING = {
    "why_not": "", "ready": False, "vms": False, "size_mb": 0, "cores": 8, "memory_mb": 4096, "sizes": {}, "rooms": [],
    "settings": {"level": "closed", "size": "small", "off": False, "idle_minutes": 10, "delete_after_days": 0},
}  # fmt: skip


class Sandboxes(Tool):
    command = "rooms"

    def view(self, w=str):
        """`w` puts the brain's sentences into the person's language."""
        s = {**NOTHING, **(self.status or {})}
        said = {"why_not": w(s["why_not"]), "problem": w(self.problem)}
        return {**s, **said, "known": self.status is not None, "work": self.work}

    def do(self, what, **more):
        if what == "step":
            self._go(["do", json.dumps(more["wish"], sort_keys=True)], "busy")
        else:
            {"refresh": self.refresh, "install": self.install, "remove": self.remove, "cancel": self.cancel}[what]()
        self.changed()

    def install(self):
        self._go(["install"], 0.0, lambda ok: ok and self.refresh())

    def take_json(self, said):
        if "settings" in said:
            self.status = said
