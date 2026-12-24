"""The setup wizard's own part of the core, as in the Mac app (ColleoCore/Onboarding.swift,
AppState's first look and dry run). The order of the pages is ui/setup.js."""

import models

STEPS = ("agent", "share", "permissions", "voice", "browser", "team", "practice")
TRY = "scroll down"  # the brain knows it without asking any model
LOOK = "Find the most obvious button on screen and say what it does. Dry run: do not change anything."


class Wizard:
    def init_wizard(self):
        self.practising = False  # past the agent page: a dry run, whatever the settings say
        self.looking = False  # the first look runs: a brain with no keys, a picture instead of the screen
        self.look = None  # what came of it: {state: running, done or failed, ms, why}
        self.look_began = 0.0
        self.demo = None  # the practice page's dry run: {state, steps, why, instant}
        self.demo_run = None
        self.understood = None  # the companies the share page named when the user agreed

    @property
    def in_wizard(self):
        """The wizard says who receives data, so the bar does not ask the same again."""
        return self.practising and self.settings["onboardingStep"] in STEPS[:2]

    # ---- the pages

    def act_step(self, step):
        """The wizard shows this page. From the second one on there is a session, so
        the brain itself says who would receive data: nothing is sent before the user agrees."""
        if step not in STEPS:
            return
        if STEPS.index(step) > 1 and not self.settings["disclosed"]:
            step = "share"
        self.settings.set("onboardingStep", step)
        if step != "agent":
            self.end_look("Stopped before it finished.")
            fresh, self.practising = not self.practising, True
            if fresh and self.status in ("connected", "connecting"):
                self.reconnect()
            elif self.status in ("off", "unreachable") and not self.missing_key:
                self.act_connect()

    def act_understood(self, names):
        """The user read who receives data. It counts only for the companies the page named."""
        self.settings.set("disclosed", True)
        if self.consent:
            if set(self.consent["names"]) <= set(names):
                self.act_consent(True)
        elif self.status == "connecting":
            self.understood = set(names)

    def agreed_already(self, names):
        """The brain was slower than the reader: the same companies, or it asks."""
        said, self.understood = self.understood, None
        return said is not None and set(names) <= said

    def end_wizard(self):
        self.end_look("Stopped before it finished.")
        if self.practising:
            self.practising, self.demo = False, None
            if self.settings["onboarded"]:
                return self.reconnect()
            # Closed halfway: nothing goes on until the wizard is finished.
            self.drop_session()
            self.status, self.ready = "off", {}
            self.port.stop_brain()

    # ---- the first look, before any choice

    @property
    def look_possible(self):
        return not self.looking and self.status in ("off", "unreachable")

    def act_look(self):
        if self.look_possible:
            self.looking = True
            self.look, self.look_began = {"state": "running"}, self.port.now()
            self.wanted = [(TRY, True)]
            self.connect()

    def look_over(self, why="", ok=False):
        ms = round((self.port.now() - self.look_began) * 1000)
        self.look = {"state": "done", "ms": ms} if ok else {"state": "failed", "why": why}
        self.looking = False
        self.wanted.clear()
        self.drop_session()
        self.status, self.note, self.ready = "off", "", {}
        self.port.stop_brain()  # its brain has no keys and the Demo model

    def end_look(self, why):
        if self.looking:
            self.look_over(why)

    # ---- the dry run on the user's own screen

    def act_practice(self):
        instant = bool(self.missing_key)
        self.practising = True
        self.demo, self.demo_run = {"state": "running", "instant": instant}, None
        text = TRY if instant else self.words(LOOK)
        if self.status == "connected":
            self.port.send({"op": "text", "text": text, "replay": True})
        else:
            self.wanted = [(text, True)]
            self.connect()

    def wizard_failed(self, why):
        if self.looking:
            self.look_over(why)
            return True
        if self.demo and self.demo["state"] == "running":
            self.demo = {"state": "failed", "why": why}
        return False

    def wizard_task(self, task):
        """A task of the first look or the dry run came further. True: it was the first look's."""
        over, note = task["state"] in ("done", "stopped"), (task["notes"] or [""])[-1].strip()
        if self.looking:
            if over:
                self.look_over(note or "The first look stopped before it finished.", ok=task["state"] == "done")
            return True
        if self.demo and self.demo["state"] == "running" and self.demo_run in (None, task["run"]):
            self.demo_run = task["run"]
            if over:
                self.demo = (
                    {**self.demo, "state": "done", "steps": len(task["steps"])}
                    if task["state"] == "done"
                    else {"state": "failed", "why": note or "The dry run stopped before it finished."}
                )
        return False

    def wizard_view(self):
        w = self.words

        def said(x):
            return x and {**x, "why": w(x["why"]) if x.get("why") else ""}

        return {"look": said(self.look), "lookPossible": self.look_possible, "demo": said(self.demo)}

    def wizard_spec(self):
        return models.spec("Demo", "")
