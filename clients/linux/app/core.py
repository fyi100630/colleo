"""What the app knows and decides, without a window: the Linux AppState.

The client (`colleo-linux app`) says what happens in JSON events; the pages say
what the user did. This turns both into one `view()` for the pages and into
operations for the client. Everything that touches the computer comes in as a
`Port`, so all of this is tested without a display.

Behaviour follows app/Sources/ColleoApp/AppState.swift and BuddyModel.swift.
"""

import base64
import re
import sys
import time

import judge
import models
import notices
import store as stores
from choosing import Choosing
from ink import OWN_SCREEN
from team import DESK_ASKS_ONE, DESK_BEHIND, Teaming
from wizard import Wizard

CAPABILITIES = ["draw", "draw.visible", "task.pause", "task.steer", "plan", "team", "team.desk", "live", "voice.out"]
# An approval in the first half second was already on its way (BuddyModel.approveSettle).
KEPT = "own-screen:kept"  # the question about an app left there
SETTLE = 0.5
RETRIES = (0.5, 1, 2, 4, 8)
SILENT, SILENT_STOP = 2, 12  # seconds without sound: a warning, and the microphone closes
STAY = 4  # seconds a result stays on the orb
CAPTURE_WAIT = 1.5  # seconds the screen may be away before it is said
STATES = {
    "Listening": "idle", "Thinking": "thinking", "Working": "working", "Waiting": "waiting",
    "Paused": "paused", "Done": "done", "Stopped": "idle", "Error": "error",
}  # fmt: skip
WORDS = {
    "idle": "Ready", "listening": "Listening…", "thinking": "Thinking…", "working": "Working…",
    "waiting": "Waiting for you", "paused": "Paused", "done": "Done", "error": "Something went wrong",
}  # fmt: skip
SAID = {
    "type": 'Typed "{0}"', "open": "Opened {0}", "point": 'Pointed at "{0}"', "say": 'Said "{0}"', "done": "{0}",
}  # fmt: skip
DONE = {
    "click": "Clicked", "double": "Double-clicked", "scroll": "Scrolled", "drag": "Dragged", "move": "Moved",
    "inspect": "Looked closer", "focus": "Focused", "box": "Highlighted", "highlight": "Highlighted",
    "circle": "Circled", "ellipse": "Circled", "line": "Drew a line", "arrow": "Drew an arrow", "stroke": "Drew",
    "react": "Played by itself for up to {0} s", "pen": "Drew", "marker": "Marked", "step": "Showed a step", "label": "Labelled", "text": "Labelled",
    "card": "Showed a note", "erase": "Erased a drawing", "answer": "Answered", "clear": "Cleared the drawings",
}  # fmt: skip


DRAWN = ("box", "highlight", "circle", "ellipse", "line", "arrow", "stroke", "pen", "marker", "step", "label", "text")


DESK_ASKS = "Your desktop asks first: choose what to share, leave “Remember This Selection” on so it does not ask again, and press Share. If it asks about shortcuts, press Add."
DESK_ASKS_HANDS = "Your desktop asks first: turn on “Allow Remote Interaction”, leave “Remember This Selection” on so it does not ask again, then press Share. If it asks about shortcuts, press Add."

# Background may borrow the mouse when the user lets it, for one task.
DESK_ASKS_LENT = (
    "Your desktop asks first: choose the window of {0}, leave “Remember This Selection” on so it does not ask again, "
    "and press Share. To let Colleo borrow your mouse when you agree to it, turn on “Allow Remote Interaction” there "
    "too. If it asks about shortcuts, press Add."
)

NO_APP = "Background works in one app. Open the app first, or pick it in Settings."
# Chrome and apps made with it look once, at their start, whether anyone listens.
UNSEEN = "Colleo cannot see into the app you are in. If it was open before Colleo, close it and open it again."


class Port:
    """What the app needs from the computer. The window layer fills it in."""

    def send(self, op): ...
    def start_brain(self, spec, options, done, keys=True): ...
    def stop_brain(self): ...
    def later(self, seconds, fn): ...  # -> something with cancel()
    def changed(self): ...
    def bring_forward(self, pid): ...  # the window of that program
    def front_app(self): ...  # -> the app the user is in, as (name, pid), or None
    def front_unseen(self): ...  # they are in one that says nothing about itself
    def front_later(self, then): ...  # -> whether that is still being asked; then() after the answer
    def draw(self, event): ...  # a line, its end, {"clear": True}, {"pause": on} or where followed elements are now
    def fly(self, x, y): ...
    def notify(self, title, text, sound=False): ...
    def focus_back(self): ...
    def asks_for_pointer(self):  # the desktop puts it to the user when a session starts
        return False

    def can_add_stop_key(self):  # this desktop takes one from Colleo, and has none yet
        return False

    def stop_keys(self):  # what to press where no app may watch for Esc, else None
        return None

    def typing(self): ...  # -> whether the bar has the keyboard
    def speak(self, text): ...
    def voice(self, pcm): ...
    def quiet(self): ...
    def microphone(self, on, why): ...
    def page(self, message): ...
    def browsed(self, view): ...  # a page a helper has open, or None when all are gone
    def desk(self, opened): ...  # a session with the app a colleague works in, or its end
    def desk_send(self, who, kind, data): ...
    def colleague_voice(self, text, who, voice, seat): ...  # after the others; on_speaking says who is heard
    def colleagues_quiet(self): ...
    def colleagues_busy(self):
        return False

    def hear(self, pcm, done): ...  # speech to text on this computer: done(text or "")
    def sound(self, name): ...  # "finished" or "asks"
    def idle(self):  # seconds since the user's last touch
        return 0

    def open_window(self, name): ...
    def close_window(self, name): ...
    def keys(self): ...  # -> names of the saved keys
    def key(self, name): ...  # -> the key itself, to ask its own service with
    def work(self, fn, done): ...  # fn() on a thread, then done(what it said)
    def sign_in(self, cli, started, page, done): ...  # plans.SignIn, its words back on the main loop
    def folder(self): ...  # -> where the app keeps its files
    def come_forward(self): ...  # the app's own window
    def copy(self, text): ...
    def copy_picture(self, png): ...  # -> whether the clipboard has it
    def setting(self, key, value): ...
    def now(self):
        return time.monotonic()


def step_words(line):
    """Plain words for a command, as (sentence, what goes in its {0}): "click 712 116" is "Clicked"."""
    verb, _, rest = line.strip().partition(" ")
    verb = verb.lower().rstrip(":")
    quoted = re.search(r'"((?:[^"\\]|\\.)*)"', rest)
    text = re.sub(r"\\(.)", r"\1", quoted[1]) if quoted else ""
    if verb == "press":
        return ("Pressed", "") if rest.startswith("#") else ("Pressed {0}", rest)
    if verb == "wait":
        return "Waited {0} ms", rest
    if verb == "react":
        return DONE["react"], rest.partition("s ")[0]
    if verb == "drag" and len(re.match(r"[-\d.\s,]*", rest)[0].split()) > 4:
        return "Drew a stroke", ""
    if verb == "step" and not text:
        return "Showed step {0}", rest.partition(" ")[0]
    if verb in DRAWN and text:
        return DONE[verb] + ' "{0}"', text[:40]
    if verb in SAID:
        said = text or ("" if verb == "point" else rest)
        plain = {"done": "Done", "point": "Pointed"}.get(verb, SAID[verb])
        return (SAID[verb], said) if said else (plain, "")
    return DONE.get(verb, line), ""


class App(Choosing, Teaming, Wizard):
    def __init__(self, port, settings, history, memory, words):
        self.port, self.settings, self.history, self.memory, self.words = port, settings, history, memory, words
        self.status = "off"  # off, connecting, connected, unreachable
        self.note = ""
        self.bound_keys = {}
        self.desk_waits = False  # the desktop's own dialog is up
        self.desk_card = None  # what it waits for, for as long as it is behind the user's app
        self.ready = {}
        self.consent = None  # who would receive data, waiting for the user's word
        self.hello = None
        self.front = None
        self.attempt = 0
        self.retry = None
        self.wanted = []  # requests waiting for a session
        self.companion = "idle"
        self.label = ""
        self.reset = None
        self.answer = ""
        self.problem = False
        self.prompt = None  # the question on screen: confirm, decision, clarify, takeover
        self.prompts = []
        self.keys_since = None
        self.highlight = None
        self.run_state = {"paused": False, "takeover": False, "reason": None}
        self.takeover_wanted = False
        self.hands_on = False  # the user has the agent's window; it waits for Hand back
        self.preview_dismissed = False
        self.plan = None
        self.plan_open = False
        self.plan_next = False
        self.plan_deadline = None
        self.plan_held = None
        self.plan_timer = None
        self.expanded = False
        self.dialogue = False
        self.listening = None  # None or "ask"
        self.live = False
        self.call = False
        self.muted = False
        self.live_wanted = None  # "live" or "call": begins when the session is there
        self.live_named = False  # the live voice's company is among those the user is asked about
        self.heard = ""
        self.remembered = set()
        self.stopped_by_user = set()
        self.phone = None
        self.hands = None  # the phone that has the mouse and keyboard
        self.team_memory = []
        self.speech = {}  # model id -> missing, ready, failed or 0..1
        self.speech_working = None
        self.capture_problem = self.capture_wait = self.capture_said = None
        self.focus = 0  # goes up when the bar should take the keyboard
        self.judge = judge.Judge()
        self.init_wizard()
        self.confirm_waits = {}
        self.init_choosing()
        self.init_team()

    # ---- the session

    @property
    def mode(self):
        """The mode a session really gets: a script never acts, Drive needs the user's yes."""
        mode = "dry-run" if self.practising or self.looking else self.settings["mode"]
        if models.scripted(self.settings["provider"]):
            return "guide" if mode == "guide" else "dry-run"
        return "background" if mode == "drive" and not self.settings["driveConsent"] else mode

    @property
    def own_screen(self):
        """Background looks at the user's screen and works on one of its own, where it has a
        real pointer and keyboard and the user's go on undisturbed (own.rs, both.rs)."""
        s = self.settings
        return self.mode == "background" and s["captureMode"] == "screen" and s["backgroundOn"] == "own"

    @property
    def bound(self):
        """The one app this session sees: the user's choice, or the app they are in for Background."""
        if self.settings["captureMode"] == "app":
            return self.settings["privateApp"] or None
        return self.front[0] if self.front and self.mode == "background" and not self.own_screen else None

    @property
    def private(self):
        """The same for the client: by process, as two copies of an app share a name."""
        in_it = self.bound and self.front and self.front[0] == self.bound  # of two copies, the one the user is in
        return f"pid:{self.front[1]}" if in_it else self.bound

    @property
    def bound_pid(self):
        """The process the session is bound to."""
        return self.ready.get("target_pid") if self.status == "connected" else None

    def greeting(self):
        s = self.settings
        if self.looking:
            return {"op": "hello", "mode": "dry-run", "look": True, "capabilities": ["draw", "draw.visible"]}
        can = [c for c in CAPABILITIES if c != "draw.visible" or not self.bound]
        if s["smartSafety"] and s["confirmRisky"] and not self.judge.missing:
            can.append("judge")
            self.port.work(self.judge.warm, lambda _: self.port.changed())
        return {
            "op": "hello", "mode": self.mode, "private": self.private, "private_name": self.bound,
            "drive_consent": s["driveConsent"],
            "own_screen": self.own_screen, "own_keyring": self.own_screen and s["ownKeyring"] is True,
            "takeover": self.mode == "background" and s["driveConsent"] and not self.own_screen, "confirmations": s["confirmRisky"],
            "app_notes": True, "also": self.also(), "hands": s["phoneControl"],
            "capabilities": can,
        }  # fmt: skip

    def also(self):
        """Who else hears or sees something by these settings: the brain does not report them."""
        # An agent's own program answers under its maker's name.
        makers = {"agent:agy": "antigravity:agy", "agent:claude": "anthropic:claude"}
        specs = [makers.get(e["id"], e["spec"]) for e in self.chores()[0] if e["id"] != "main"]
        live = self.live_provider
        return specs + ([live] if self.live_named and not live.startswith("voice:") else [])

    @property
    def missing_key(self):
        """What the chosen model lacks, as the user reads it; "" when nothing."""
        name, _, key, _, _ = models.provider(self.settings["provider"])
        if key and key not in (self.port.keys() or ()):
            return self.words("{0} needs a key. Paste it in Settings > Models.", name)
        if models.spec(name, self.settings["model"]).endswith(":"):  # only the user chooses a model
            return self.words("Choose a model for {0} in Settings > Models.", name)
        return ""

    def brain_options(self):
        s = self.settings
        options = []
        if s["voiceSource"] == "computer" and s["speechModel"]:
            options += ["--stt", s["speechModel"]]
        elif s["voiceLocal"]:
            options += ["--stt", "whisper-local"]
        if s["voiceLanguage"] in [c for c, _ in models.SPOKEN[1:]]:
            options += ["--stt-language", s["voiceLanguage"]]
        env = models.chore_env(self.chores()[0], s["paidFallback"], s["agyAsMainModel"])
        return options, env

    def connect(self):
        """Start the brain when it is not running, then ask for a session."""
        if self.status == "connecting":
            return
        if self.mode == "background" and not self.bound and not self.own_screen:
            self.front = self.port.front_app()
            if not self.bound and self.port.front_later(self.connect):
                return  # the desktop has not said yet which app that is
            if not self.bound:
                self.wanted.clear()
                return self.show_problem(UNSEEN if self.port.front_unseen() else NO_APP)
        if self.agreeing and self.settings["captureMode"] == "app" and not self.settings["privateApp"]:
            return  # its app is being picked
        if self.missing_key and not self.looking and not (self.demo or {}).get("instant"):
            self.wanted.clear()
            return self.show_problem(self.missing_key)
        self.status, self.note, self.desk_waits = "connecting", "Starting Colleo on this Mac", False
        self.hellos += 1
        self.hello = {**self.greeting(), "n": self.hellos}
        self.port.changed()
        hello = self.hello

        def started(url, why):
            if hello is not self.hello:
                return  # another setting came in between
            if why:
                return self.lost(why, again=False)
            self.port.send({**hello, "brain": url})
            if self.port.asks_for_pointer():  # a Wayland desktop puts its own questions first
                self.port.later(1.5, lambda: self.desk_asks(hello))

        if self.looking:
            return self.port.start_brain(self.wizard_spec(), ([], {}), started, keys=False)
        self.port.start_brain(
            models.spec(self.settings["provider"], self.settings["model"]), self.brain_options(), started
        )

    @property
    def desk_open(self):
        """The desktop's own dialog waits for the user: for this session, or for a colleague's app."""
        mine = self.desk_waits and self.status == "connecting" and not self.consent
        return mine or any(d["waits"] for d in self.desks.values())

    def desk_asks(self, hello):
        """Say what the desktop's own dialogs wait for; nothing goes on until they are answered."""
        if hello is self.hello and self.status == "connecting" and not self.consent:
            if self.mode == "drive":
                self.note = self.words(DESK_ASKS_HANDS)
            elif self.bound:
                self.note = self.words(DESK_ASKS_LENT if hello.get("takeover") else DESK_ASKS_ONE, self.bound)
            else:
                self.note = self.words(DESK_ASKS)
            self.note = self.desk_card = f"{self.note} {self.words(DESK_BEHIND)}"
            self.desk_waits = True
            if self.problem:  # from the try before
                self.answer, self.problem, self.dialogue = "", False, False
            self.port.changed()

    def reconnect(self):
        """A setting that a session is made with has changed."""
        if self.retry:
            self.retry.cancel()
            self.retry = None
        was = self.status in ("connected", "connecting") or self.agreeing
        self.end_live()
        self.drop_session()
        self.status = "off"
        if was:
            self.connect()
        self.port.changed()

    def drop_session(self):
        for t in self.history.tasks:
            if t["state"] in ("active", "queued"):  # nothing runs without its session
                t["state"], t["ended"] = "stopped", time.time()
        self.team_lost()
        self.port.browsed(None)
        self.told = ("idle", "")
        self.prompts.clear()
        self.set_prompt(None)
        self.run_state = {"paused": False, "takeover": False, "reason": None}
        self.drop_plan()
        self.consent = self.understood = self.hands = None

    def lost(self, why, again):
        if self.wizard_failed(why):
            return
        was_up = self.status == "connected" or self.attempt > 0
        plain = None if was_up else notices.start(why, self.bound or "", self.port.can_add_stop_key())
        if plain:
            print(f"colleo: {why}", file=sys.stderr)
            why = self.words(*plain)
        in_call = self.call
        self.end_live()
        self.drop_session()
        self.status, self.note = "unreachable", why
        self.wanted.clear()
        if again and was_up and self.attempt < len(RETRIES):
            delay = RETRIES[self.attempt]
            self.attempt += 1
            self.live_wanted = "call" if in_call else None
            self.retry = self.port.later(delay, self.connect_again)
            self.notify(notices.reconnecting(why, self.attempt, len(RETRIES)))
        elif self.attempt:
            self.attempt = 0
            self.notify(notices.gave_up(why, len(RETRIES)))
        else:
            self.show_problem(why)
            if in_call or self.live_wanted:
                self.live_wanted = None
                self.set_state("error", "No brain to talk to: Live is off")

    def connect_again(self):
        self.retry = None
        if self.status == "unreachable":
            self.connect()

    # ---- events from the client

    def handle(self, e):
        kind = e.get("event")
        fn = getattr(self, "on_" + str(kind), None)
        if fn:
            fn(e)
            self.port.changed()

    def on_consent(self, e):
        added = re.search(r"since you last accepted: (.+?) is new\.", e["question"])
        if self.agreed_already(e["recipients"]):
            return self.port.send({"op": "consent", "ok": True})
        self.consent = {
            "recipients": ", ".join(e["recipients"]), "names": e["recipients"], "added": added[1] if added else "",
        }  # fmt: skip
        self.status = "connecting"
        self.note = ""
        if not self.in_wizard:
            self.agreeing = True
            self.port.open_window("disclosure")

    def on_ready(self, e):
        self.status, self.note, self.ready, self.consent = "connected", "", e, None
        self.agreed()
        self.remembered.clear()
        self.send("memory.set", text=self.memory.context() if self.settings["memory"] else "")
        self.send_settings()
        if self.takeover_wanted:
            self.send("takeover.set", on=True)
        self.say_front(always=True)
        if self.plan_next:
            self.send("plan.set", on=True)
        self.team_command("memory", ok=self.settings["memory"])
        if self.attempt:
            self.attempt = 0
            self.notify(notices.BACK, "done")
        wanted, self.wanted = self.wanted, []
        for text, replay in wanted:
            self.port.send({"op": "text", "text": text, "replay": replay})
        self.port.page(None)  # the team page starts over with this session
        if self.live_wanted:
            wanted, self.live_wanted = self.live_wanted, None
            self.start_live(call=wanted == "call")

    hellos = 0  # sessions asked for so far

    def on_closed(self, e):
        if e.get("n", self.hellos) != self.hellos:
            return  # the one before: its brain ended for another model
        why = e.get("error") or "The session ended."
        if self.consent or "did not accept" in why:  # core/src/consent.rs
            self.agreed()
            self.drop_session()
            self.status, self.note = "off", ""
            self.wanted.clear()
            self.live_wanted, self.live_named = None, False
            return
        # A session refused before it opened would only fail again.
        self.lost(why, again=self.status == "connected")

    def on_capture(self, e):
        """Why no picture can be sent now. Said once it has lasted: a window that opens or moves is no problem."""
        self.capture_problem = why = e.get("problem")
        if self.capture_wait:
            self.capture_wait.cancel()
            self.capture_wait = None
        if not why:
            self.capture_said = None
            return

        def tell():
            self.capture_wait = None
            if self.own_screen and self.current:
                return  # it goes on with its own
            text = notices.capture(
                why, self.settings["captureMode"] == "app" or self.mode == "background" and not self.own_screen
            )
            if text != self.capture_said:
                self.capture_said = text
                self.set_state("error", notices.fit(self.words(text)))
                self.port.changed()

        self.capture_wait = self.port.later(CAPTURE_WAIT, tell)

    def on_user(self, e):
        if e["what"] != "interrupt":  # Esc, once or twice
            self.port.quiet()
            self.port.draw({"clear": True})
        if e["what"] == "stop":
            self.stopped()

    def on_hands(self, e):
        self.hands = e["name"]

    def act_hands_stop(self):
        self.port.send({"op": "stop_hands"})

    def on_voice(self, e):
        self.port.voice(e["pcm"])

    def on_line(self, e):
        task = self.current
        if task is not None:
            text, detail = step_words(e["line"])
            step = {"id": e["cmd_id"], "line": e["line"], "text": text, "detail": detail, "state": "active"}
            task.setdefault("steps", []).append(step)
        self.port.draw(e)

    def on_done(self, e):
        self.port.draw(e)
        step = self.step(e["cmd_id"])
        if step:
            step["state"] = "done" if e["ok"] else "failed"
            step["error"] = e.get("error")
            if str(e.get("error")).startswith("off_target_window: blocked"):
                self.set_state("error", "Blocked by another window")
            if (since := self.confirm_waits.pop(e["cmd_id"], None)) is not None:
                step["waited"] = round((self.port.now() - since) * 1000)

    def on_copy(self, e):
        ok = self.port.copy_picture(base64.b64decode(e["png"]))
        self.port.send({"op": "drawn", "cmd_id": e["cmd_id"], "error": None if ok else "copy_failed"})

    def on_followed(self, e):
        self.port.draw(e)

    def on_shortcut(self, e):
        name, down = e["id"], e["down"]
        if name == "colleo-alt-stop":
            # The client has stopped by itself when a session runs, and says so.
            if down and self.status != "connected":
                self.act_stop()
        elif name == "colleo-talk":
            self.talk(down)
        elif name == "colleo-walkie":
            self.talk(down, "walkie")
        elif down and name == "colleo-open":
            self.act_open()
        elif down and name == "colleo-call":
            self.act_call()

    def on_shortcuts(self, e):
        """The keys the desktop really bound: the user may have changed them in its dialog."""
        self.bound_keys = e["keys"]

    def on_shortcut_problem(self, e):
        trigger, _, why = e["text"].partition(": ")
        combo = trigger.lower().replace("logo", "super")
        if "another program" not in why:
            self.shortcut_note = e["text"]
        elif combo == "ctrl+space" == self.settings["talk"]:
            # An input method often has these keys. The Mac app falls back the same way.
            self.change("talk", "ctrl+shift+space")
            self.shortcut_note = self.words(
                "Your talk shortcut is now {0}. This computer uses {1} already. Change it in Settings > Shortcuts.",
                "Ctrl + Shift + Space", "Ctrl + Space",
            )  # fmt: skip
        else:
            name = " + ".join(p.capitalize() for p in combo.split("+"))
            self.shortcut_note = self.words("{0} is already used by another app. Pick another shortcut.", name)

    shortcut_note = ""

    def on_brain(self, e):
        fn = getattr(self, "brain_" + e["type"].replace(".", "_"), None)
        if fn:
            fn(e["data"])

    # ---- events from the brain

    told = ("idle", "")  # what the brain last said it is doing: a notice shown meanwhile goes back to this

    def brain_computer_label_updated(self, d):
        state = STATES.get(d["label"], "working")
        self.told = (state, (d.get("detail") or d["label"])[:28] if state == "working" else "")
        if self.prompt:
            return
        if state == "idle" and self.companion in ("error", "done") and self.reset:
            return  # not before the user could read it
        self.set_state(*self.told)

    def brain_say(self, d):
        text = self.known(d["text"])
        self.show_answer(text)
        # A Live model has its own voice; without one a call is still spoken.
        if self.settings["voiceOn"] and not self.live or self.live and self.live_provider.startswith("voice:"):
            self.port.speak(text)

    def brain_error(self, d):
        if d.get("code") == "team":
            self.port.page({"t": "problem", "text": d["message"]})
        self.notify(notices.error(d.get("code"), self.plain(d["message"])))

    def known(self, text):
        """What a model says is shown as it is; the brain's own fixed sentences are translated."""
        return self.words.known(text) if hasattr(self.words, "known") else text

    def plain(self, text):
        """The brain's reason, or what this computer knows better: why it got no picture."""
        if "no frames captured" not in text:
            return text
        one = self.settings["captureMode"] == "app" or self.mode == "background" and not self.own_screen
        return notices.capture(self.capture_problem, one) if self.capture_problem else notices.NO_PICTURE

    def brain_run_state(self, d):
        if d["paused"] and not self.run_state["paused"]:
            self.dialogue = False  # out of the way, see `shows_dialogue`
        self.run_state = {"reason": None, **d}
        if not d["takeover"]:
            self.takeover_wanted = False
        if not d["paused"]:
            self.hands_on = False

    def brain_task_updated(self, d):
        run = f"{self.ready.get('session')}#{d['task_id']}"
        task = next((t for t in self.history.tasks if t["run"] == run), None)
        before = task["state"] if task else None
        if task is None:
            task = {"run": run, "started": time.time(), "ended": None, "mode": self.mode, "steps": [], "notes": []}
            self.history.tasks.insert(0, task)
        task["title"], task["state"] = d["title"], d["state"]
        if d.get("notes"):
            task["notes"] = d["notes"]
        over = d["state"] in ("done", "stopped")
        if over:
            task["ended"] = task["ended"] or time.time()
        if d["state"] == "active" and before != "active":
            self.plan_next = False  # the switch covers one request
            self.hands_on = self.preview_dismissed = False
            self.answer, self.problem = "", False
            self.port.draw({"result": ""})
            self.withdraw(KEPT)
        if self.wizard_task(task):
            self.history.tasks.remove(task)  # a first look is no work of theirs
            return
        mine = d.get("origin", "user") == "user" and d["state"] == "active" and not self.practising
        if self.settings["memory"] and mine and run not in self.remembered:
            self.remembered.add(run)
            self.memory.record(d["title"])
            self.send("memory.set", text=self.memory.context())
        self.history.save()
        if before == d["state"] or not over:
            return
        self.ask_kept()
        note = (task["notes"] or [""])[-1].strip()
        if d["state"] == "done":
            self.set_state("done")
            if note:
                self.show_answer(self.known(note))
                # The orb says it for a moment only. An `answer` of the task has a card already.
                drawn = any(s["line"].startswith("answer ") and s["state"] == "done" for s in task["steps"])
                if not drawn and not self.live:
                    self.port.draw({"result": self.answer})
        elif run in self.stopped_by_user:
            self.stopped_by_user.discard(run)
        else:
            self.show_problem(self.plain(note) or "The task stopped before it could finish.")

    def brain_clock_report(self, d):
        if step := self.step(d["cmd_id"]):
            names = {"see": "obs", "send": "net", "think": "inf", "act": "disp", "app": "app", "check": "fb"}
            step["clock"] = {k: d.get(v) or 0 for k, v in names.items()}
            self.history.save()

    def brain_confirm_request(self, d):
        if d.get("cmd_id"):
            self.confirm_waits[d["cmd_id"]] = self.port.now()
        self.ask_user("confirm", d["confirm_id"], d["summary"], d["countdown_s"])

    def brain_decision_request(self, d):
        self.ask_user("decision", d["decision_id"], d["prompt"], d["countdown_s"], options=d["options"][:4])

    def brain_clarify_request(self, d):
        self.ask_user("clarify", d["clarify_id"], d["prompt"], d["countdown_s"], folder=bool(d.get("folder")))

    def brain_takeover_request(self, d):
        self.ask_user("takeover", d["takeover_id"], d["reason"], d["countdown_s"])

    def brain_request_closed(self, d):
        self.withdraw(d["id"])

    def brain_computer_safety_started(self, d):
        if (at := d.get("global")) and at[0] < OWN_SCREEN:
            self.port.fly(*at)
        self.blocked(d)

    def brain_computer_safety_finished(self, d):
        self.blocked(d)

    def blocked(self, d):
        if d.get("outcome") == "block":
            self.set_state("error", notices.fit(self.words(d.get("reason") or "Blocked for safety")))

    def brain_plan_updated(self, d):
        before, self.plan = self.plan, d
        if not before or before["plan_id"] != d["plan_id"]:
            self.plan_open = False
        if d["state"] == "review":
            self.keys_since = self.port.now()
            same = before and before["plan_id"] == d["plan_id"]
            if same and before["steps"] and before["rev"] != d["rev"]:
                self.hold_plan()  # the user changed it, so they are reading it
            auto = self.settings["planAutoAccept"] or self.call
            if auto and self.plan_held != d["plan_id"] and self.plan_deadline is None:
                wait = self.settings["planAutoSeconds"]
                self.plan_deadline = self.port.now() + wait
                self.plan_timer = self.port.later(wait, self.start_plan)
        else:
            self.stop_countdown()
        if d["state"] in ("done", "stopped"):
            self.plan_open = False
            stay = 0 if not d["steps"] else 8 if d["state"] == "done" else 3
            ident = d["plan_id"]

            def leave():
                if self.plan and self.plan["plan_id"] == ident:
                    self.plan = None
                    self.port.changed()

            self.plan_timer = self.port.later(stay, leave)

    def brain_live_state(self, d):
        if d["on"]:
            self.live = True
            return
        if self.live:
            self.end_live(tell=False)
            if d.get("error"):
                self.show_problem(d["error"])

    def brain_live_transcript(self, d):
        self.heard = d["text"]
        if d["role"] == "agent" and d.get("final", True):
            self.show_answer(d["text"])

    def brain_live_activity(self, d):
        if d.get("interrupted"):
            self.port.quiet()

    def brain_browser_view(self, d):
        self.port.browsed(d)

    def brain_team_memory(self, d):
        self.team_memory = d["facts"]

    def brain_team_phone(self, d):
        self.phone = d
        self.included_ai()
        if d.get("state") == "on":
            control = bool(d.get("screen") and d.get("control"))
            if (
                self.settings.set("phoneControl", control)
                and control
                and self.port.asks_for_pointer()
                and not self.current
            ):
                self.reconnect()  # the desktop asks now, while the user is here

    def brain_phone_local(self, d):
        self.port.page(d["message"])

    def brain_judge_request(self, d):
        def said(kind):
            self.send("judge.reply", judge_id=d["judge_id"], kind=kind)

        self.port.work(lambda: self.judge.judge(d["step"], d["task"]), said)

    def brain_settings_set(self, d):
        """A paired phone changed one of the settings it was offered."""
        item = next((i for i in self.phone_settings() if i["key"] == d["key"]), None)
        if not item:
            return
        value = d["value"]
        if item["kind"] == "pick":
            if value not in [o["value"] for o in item["options"]]:
                return
            if d["key"] == "mode" and value not in ("background", "guide"):
                return
            default = stores.DEFAULTS.get(d["key"])
            value = type(default)(float(value)) if isinstance(default, (int, float)) else value
        self.change(d["key"], value)

    # ---- questions

    def ask_user(self, kind, ident, text, seconds, **more):
        # The wait is the user's setting, but never longer than the brain waits.
        limit = min(seconds, self.settings["countdown"]) if kind == "confirm" else seconds
        q = {"kind": kind, "id": ident, "text": text, "total": limit, "left": limit, **more}
        # Colleo's own questions go before the team's.
        at = next((i for i, x in enumerate(self.prompts) if "answer" in x and "answer" not in q), len(self.prompts))
        self.prompts.insert(at, q)
        if self.prompt is None:
            self.next_prompt()
        if not more.get("hushed"):  # else what the task ended with is still being read out
            self.port.quiet()

    # An app that runs only once is not the user's to open while it is on Colleo's
    # own screen. It is closed there only when they say so: no answer leaves it.
    kept_next = False

    def ask_kept(self):
        if self.own_screen and self.status == "connected":
            self.port.send({"op": "kept"})

    def on_kept(self, e):
        asked = any(q and q["id"] == KEPT for q in (self.prompt, *self.prompts))
        if asked or not e["apps"] or any(t["state"] in ("active", "queued") for t in self.history.tasks):
            return
        w, pids = self.words, [a["pid"] for a in e["apps"]]
        leave, close = w("Leave it open on Colleo's own screen"), w("Close it; what is not saved is gone")

        def answer(label):
            if label == close:
                self.port.send({"op": "kept", "close": pids})

        names = ", ".join(a["name"] for a in e["apps"])
        text = w("Close {0} so that you can use it?", names)  # fmt: skip
        # To leave it is what Enter does: a key meant for something else closes nothing.
        self.ask_user("decision", KEPT, text, self.settings["countdown"], options=[leave, close], answer=answer, hushed=True)  # fmt: skip

    def on_gave_back(self, e):
        for names, text, state in (
            (e["closed"], "{0} is closed. You can open it yourself now.", "done"),
            (e["left"], "{0} did not close. Quit Colleo to use it yourself.", "error"),
        ):
            if names:
                self.show_problem(self.words(text, ", ".join(names)), None, state)

    def withdraw(self, ident):
        """It was answered elsewhere, or is no longer needed."""
        self.prompts = [p for p in self.prompts if p["id"] != ident]
        if self.prompt and self.prompt["id"] == ident:
            self.next_prompt()

    def next_prompt(self):
        self.set_prompt(self.prompts.pop(0) if self.prompts else None)

    def set_prompt(self, q):
        if self.prompt and (t := self.prompt.get("timer")):
            t.cancel()
        had, self.prompt = self.prompt, q
        self.keys_since = None
        self.highlight = None
        if q:
            q["since"] = q["since0"] = self.port.now()
            q["timer"] = self.port.later(q["left"], lambda: self.reply(q["id"], None))
            self.highlight = 1
            self.keys_since = self.port.now()
            self.focus += 1
            self.set_state("waiting")
            if self.settings["voiceOn"] and not q.get("hushed"):
                self.port.speak(q["text"])
        elif had:
            self.keys_since = None
            self.set_state("working" if self.current else "idle")
            self.port.focus_back()

    def hover(self, on):
        """The time stands still while the pointer is on the question."""
        q = self.prompt
        if not q or on == bool(q.get("held")):
            return
        if on:
            q["left"] = max(0, q["left"] - (self.port.now() - q["since"]))
            q["held"] = True
            q["timer"].cancel()
        else:
            q["held"] = False
            q["since"] = self.port.now()
            q["timer"] = self.port.later(q["left"], lambda: self.reply(q["id"], None))

    def reply(self, ident, value, key=False):
        """`value`: a yes or no, an option's number, words; None when there was no answer."""
        q = self.prompt
        if not q or q["id"] != ident:
            return
        yes = value not in (None, False, "")
        if yes and self.port.now() - q["since0"] < SETTLE:
            return  # it was on its way before the question could be read
        kind = q["kind"]
        if kind == "confirm":
            self.send("confirm.reply", confirm_id=ident, approved=value is True)
        elif kind == "takeover":
            self.send("takeover.reply", takeover_id=ident, approved=value is True)
        elif kind == "decision":
            if value is not None and not (type(value) is int and 1 <= value <= len(q["options"])):
                return
            label = q["options"][value - 1] if value else None
            if answer := q.get("answer"):
                answer(label)
            else:
                self.send("decision.reply", decision_id=ident, choice=value, label=label)
        else:
            text = value.strip() if isinstance(value, str) else None
            if answer := q.get("answer"):
                answer(text or None)
            else:
                self.send("clarify.reply", clarify_id=ident, text=text or None)
        self.next_prompt()
        self.port.changed()

    # ---- what the user does

    def do(self, action):
        fn = getattr(self, "act_" + str(action.get("a")), None)
        if fn:
            fn(**{k: v for k, v in action.items() if k != "a"})
            self.port.changed()

    def act_ask(self, text, replay=False):
        text = text.strip()
        if not text:
            return
        self.answer, self.problem = "", False
        self.expanded = False
        if self.plan and self.plan["state"] == "review" and not replay:
            self.act_plan_revise(text)
            return
        if self.settings["dismissOnSubmit"]:
            self.port.focus_back()
        if self.mode == "background" and self.settings["captureMode"] == "screen" and not self.own_screen:
            front = self.port.front_app()
            if not front and self.port.front_unseen():
                return self.show_problem(UNSEEN)  # never in the app from before instead
            if front and front != self.front:
                self.front = front
                if self.status == "connected" and not self.current:
                    self.drop_session()
                    self.status = "off"  # the next session is in that app
        if self.status == "connected":
            self.port.send({"op": "text", "text": text, "replay": bool(replay)})
            self.set_state("thinking")
        else:
            self.wanted.append((text, bool(replay)))
            self.connect()

    def act_replay(self, run):
        """Again, but only looking. Never remembered: the title may be the model's words."""
        task = next((t for t in self.history.tasks if t["run"] == run), None)
        if task:
            self.change("mode", "dry-run")
            self.act_ask(task["title"], replay=True)

    agreeing = False  # the window that says who gets what is open

    def act_agree(self, ok):
        """I understand, or its window was closed."""
        self.act_consent(ok)
        self.agreed()

    def agreed(self):
        if self.agreeing:
            self.agreeing = False
            self.port.close_window("disclosure")

    def act_consent(self, ok):
        if self.consent:
            self.consent = None
            self.port.send({"op": "consent", "ok": bool(ok)})
            if not ok:
                self.wanted.clear()
                self.status = "off"

    def act_begin(self):
        """The app's own start: first which model works here, then the session."""
        begin = lambda _=None: self.pick_first_model(lambda: self.act_connect(quiet=True))  # noqa: E731
        self.port.work(self.judge.look, begin)

    def act_connect(self, quiet=False):
        """`quiet`: at the app's own start, where having no app to work in yet is no problem."""
        no_app = self.mode == "background" and not self.bound and not self.own_screen
        if quiet and no_app and not self.port.front_app():
            return
        self.attempt = 0
        self.connect()

    def act_open(self):
        if self.expanded and self.port.typing():
            return self.act_collapse()
        follows = self.mode == "background" and self.settings["captureMode"] == "screen" and not self.own_screen
        if follows and not self.current:
            self.front = self.port.front_app() or self.front  # before the bar takes the keyboard
        self.expanded, self.dialogue = True, False
        self.focus += 1

    def act_collapse(self):
        if self.listening:
            self.talk(False)
        self.expanded = self.dialogue = False
        self.port.focus_back()

    def act_orb(self):
        self.dialogue = not self.dialogue

    def act_dismiss(self):
        if self.desk_open and self.desk_card:
            self.desk_card = None
            return
        self.answer, self.problem = "", False
        self.dialogue = False
        self.set_state("idle")

    def act_reply(self, id, value, key=False):  # noqa: A002 - the page's own name
        self.reply(id, value, key)

    def act_hover(self, on):
        self.hover(bool(on))

    def act_highlight(self, value):
        self.highlight = value

    def act_stop(self):
        self.port.send({"op": "stop"})
        self.port.quiet()
        self.port.draw({"clear": True})
        self.stopped()

    def stopped(self):
        """Everything ends, as after Esc twice."""
        self.wanted.clear()
        self.end_look("Stopped before it finished.")
        for t in self.history.tasks:
            if t["state"] in ("active", "queued"):
                self.kept_next = True
                self.stopped_by_user.add(t["run"])
                t["state"], t["ended"] = "stopped", time.time()
        self.end_live()
        if self.listening:
            self.listening = None
            self.port.microphone(False, "")
        if self.recording is not None:
            self.recording = self.walkie = None
            self.port.microphone(False, "walkie")
        self.team_muted = self.meeting_mic
        self.port.colleagues_quiet()
        self.prompts.clear()
        if self.prompt:
            self.reply(self.prompt["id"], None)
        self.told = ("idle", "")  # no job to go back to after a notice
        self.set_state("idle")
        self.answer, self.problem = "Stopped", False
        if self.kept_next:
            self.kept_next = False
            self.ask_kept()

    def act_pause(self):
        self.send("task.pause")

    def act_resume(self):
        self.send("task.resume")

    def act_preview_take(self):
        """The preview's Take over: the agent waits, its window comes forward. Again: Hand back."""
        self.hands_on = not self.hands_on
        self.send("task.pause" if self.hands_on else "task.resume")
        if self.hands_on and self.bound_pid:
            self.port.bring_forward(self.bound_pid)

    def act_preview_hide(self):
        self.preview_dismissed = True

    def act_takeover(self):
        """Colleo works with the real mouse and keyboard, where the user can watch."""
        on = not self.run_state["takeover"] and not self.takeover_wanted
        if on and self.mode != "background":
            why = "Drive mode uses your mouse already."
            if self.mode != "drive":
                why = "Switch to Background mode first: this mode never acts."
            return self.show_problem(why, "Takeover works in Background mode")
        if on and not self.settings["driveConsent"]:
            return self.show_problem(
                "Turn on “Allow Drive mode” in Settings, Safety & Privacy, to let Colleo use your mouse."
            )
        if on and self.status == "connected" and not self.ready.get("takeover"):
            return self.show_problem(
                "Your desktop was not asked to lend the mouse, or said no. Connect again and turn on “Allow Remote Interaction” in its dialog."
            )
        self.takeover_wanted = on
        self.send("takeover.set", on=on)

    # ---- the plan

    @property
    def plan_card(self):
        p = self.plan
        if not p or not p["steps"] or p["state"] in ("done", "stopped") or self.prompt:
            return False
        return self.plan_open or p["state"] in ("review", "drafting")

    def act_plan_next(self):
        self.plan_next = not self.plan_next
        self.send("plan.set", on=self.plan_next)

    def act_plan_open(self, on):
        self.plan_open = bool(on)

    def hold_plan(self):
        """The user touched the proposal: it waits for them from now on."""
        if self.plan and self.plan["state"] == "review":
            self.plan_held = self.plan["plan_id"]
            self.stop_countdown()

    act_plan_hold = hold_plan

    def stop_countdown(self):
        if self.plan_deadline is not None:
            self.plan_deadline = None
            self.plan_timer.cancel()

    def start_plan(self, steps=None):
        p = self.plan
        if not p or p["state"] != "review":
            return
        self.stop_countdown()
        more = {"steps": steps} if steps is not None else {}
        self.send("plan.reply", plan_id=p["plan_id"], action="start", rev=p["rev"], **more)
        self.port.focus_back()
        self.port.changed()

    def act_plan_start(self, steps=None):
        self.start_plan(steps)

    def act_plan_cancel(self):
        if not self.plan:
            return
        self.stop_countdown()
        if self.plan["state"] != "review":
            return self.act_stop()
        self.stopped_by_user.add(f"{self.ready.get('session')}#{self.plan['task_id']}")
        self.send("plan.reply", plan_id=self.plan["plan_id"], action="cancel")
        self.port.focus_back()

    def act_plan_edit(self, steps, rev):
        if self.plan:
            self.hold_plan()
            self.send("plan.reply", plan_id=self.plan["plan_id"], action="edit", rev=rev, steps=steps)

    def act_plan_revise(self, text):
        if self.plan and text.strip():
            self.hold_plan()
            self.send("plan.reply", plan_id=self.plan["plan_id"], action="revise", text=text.strip())

    def drop_plan(self):
        self.stop_countdown()
        self.plan, self.plan_open = None, False

    # ---- voice

    def talk(self, down, why="ask"):
        """Hold to talk."""
        if why == "walkie":
            return self.start_walkie() if down else self.stop_walkie()
        if down:
            if self.listening or self.live or self.recording is not None or self.meeting_mic:
                return
            if self.status != "connected":
                self.connect()
                return self.set_state("error", "Colleo is starting. Try again in a moment.")
            if self.ready.get("stt") in (None, "none", "off"):
                return self.show_problem("Pick a speech model in Settings, Voice, to talk to Colleo.")
            self.port.quiet()
            self.listening = why
            self.port.microphone(True, why)
            if not self.prompt:
                self.set_state("listening")
        elif self.listening:
            why, self.listening = self.listening, None
            self.port.microphone(False, why)
            self.send("input.audio.end")
            if not self.prompt:
                self.set_state("thinking")

    def act_talk(self, on, why="ask"):
        self.talk(bool(on), why)

    def act_voice(self):
        """The icon in the bar: from typing to talking any time, also while it works, and back."""
        if self.listening:
            self.talk(False)
        elif self.live:
            self.end_live()
        else:
            self.start_live(call=False)
        self.expanded = True

    @property
    def live_provider(self):
        """A real voice model when its key is saved, else the model's company hears the recording."""
        if self.settings["voiceSource"] == "computer":
            return "voice:mac"  # the protocol's name for: on this computer
        spec = self.settings["liveProvider"] or "gemini-live:gemini-live-1"
        key = "GEMINI_API_KEY" if spec.startswith("gemini") else "OPENAI_API_KEY"
        return spec if key in (self.port.keys() or ()) else "voice:provider"

    @property
    def voice_stays(self):
        """The voice becomes text on this computer, so nobody else hears it."""
        s = self.settings
        return s["voiceLocal"] or (s["voiceSource"] == "computer" and bool(s["speechModel"]))

    def start_live(self, call):
        spec = self.live_provider
        if self.settings["voiceSource"] == "provider" and self.settings["voiceLocal"]:
            return self.notify(notices.live_refused("", True))
        if self.status != "connected":
            self.live_wanted = "call" if call else "live"
            self.live_named = not spec.startswith("voice:")
            return self.connect()
        if not spec.startswith("voice:") and spec not in self.hello["also"]:
            self.live_named = True  # another company hears the user: the session begins again and says so
            self.reconnect()
            self.live_wanted = "call" if call else "live"
            return None
        self.live, self.call, self.muted = True, call, False
        self.send("live.start", provider=spec, speak=True, call=call)
        self.port.send({"op": "watch", "on": True})
        self.port.microphone(True, "live")
        self.set_state("listening")

    def silent(self, seconds):
        """An open microphone that has given nothing for that long. In a call it is opened again."""
        if self.call and seconds >= SILENT and self.mic_restarts < 5:
            self.mic_restarts += 1
            return self.port.microphone(True, "live")
        if seconds >= SILENT_STOP:
            if self.live:
                self.end_live()
                self.set_state("error", "Microphone stopped: Live is off")
            elif self.listening:
                self.talk(False)
                self.set_state("error", "Microphone stopped: no sound")
        elif seconds >= SILENT and not self.prompt and self.label != "No microphone audio":
            self.set_state("error", "No microphone audio")
        self.port.changed()
        return None

    mic_restarts = 0

    def start_call(self):
        self.mic_restarts = 0
        self.start_live(call=True)

    def act_call(self):
        if self.call:
            self.end_live()
        else:
            if self.live:
                self.end_live()
            self.start_call()

    def act_mute(self):
        self.muted = not self.muted

    def end_live(self, tell=True):
        if not self.live:
            return
        self.live = self.call = self.muted = False
        self.port.microphone(False, "live")
        self.port.quiet()
        if tell:
            self.send("live.stop")
        self.port.send({"op": "watch", "on": False})
        self.set_state("idle")

    # ---- settings

    # A session is made with these; the others count at once.
    SESSION = {
        "mode",
        "driveConsent",
        "confirmRisky",
        "smartSafety",
        "captureMode",
        "privateApp",
        "backgroundOn",
        "ownKeyring",
    }
    BRAIN = {"provider", "model", "speechModel", "voiceSource", "voiceLanguage", "voiceLocal", "paidFallback"}
    # A paired phone may see and change these (PhoneSettings.swift): never
    # what gives away the real pointer, a key, or "do not ask me" (confirmRisky only decides what is listed).
    ON_PHONE = {"mode", "provider", "speed", "countdown", "planAutoAccept", "planAutoSeconds", "showPlanNote",
                "showPreview", "drawingOn", "voiceOn", "memory", "confirmRisky", "smartSafety", "showIsland",
                "dashboardMotion", "dashboardSounds"}  # fmt: skip

    def act_set(self, key, value):
        self.change(key, value)

    def change(self, key, value):
        if key == "provider":
            return self.act_provider(value) if value != self.settings["provider"] else None
        if key == "model":
            self.settings.set("pickedForMe", False)
        if key == "mode" and value == "drive":
            self.settings.set("driveConsent", True)  # choosing it is the yes
        if not self.settings.set(key, value):
            return
        if key == "driveConsent" and not value and self.settings["mode"] == "drive":
            self.settings.set("mode", "background")
        if key == "memory":
            self.send("memory.set", text=self.memory.context() if value else "")
            self.team_command("memory", ok=value)
        if key == "planAutoAccept" and not value:
            self.hold_plan()
        if key == "drawingOn":
            self.port.draw({"pause": not value})
        if key in self.BRAIN:
            self.port.stop_brain()
        if key == "mode":
            self.end_look("Stopped: the mode changed.")
        if key in self.BRAIN or key in self.SESSION:
            self.reconnect()
        self.port.setting(key, value)
        if key in self.ON_PHONE:
            self.send_settings()

    def act_forget(self, what="tasks"):
        self.memory.clear()
        self.send("memory.set", text="")

    def phone_settings(self):
        s = self.settings

        def pick(key, group, title, options, restarts=False):
            value = s[key]
            value = str(value) if not isinstance(value, float) else {0.0: "0", 1.0: "1"}.get(value, "0.5")
            return {
                "key": key, "group": group, "title": title, "kind": "pick", "value": value, "restarts": restarts,
                "options": [{"value": v, "title": t} for v, t in options],
            }  # fmt: skip

        def switch(key, group, title, note="", restarts=False):
            return {
                "key": key,
                "group": group,
                "title": title,
                "note": note,
                "kind": "switch",
                "value": s[key],
                "restarts": restarts,
            }

        modes = [("background", "Background"), ("guide", "Guide only")]
        modes += [("drive", "Your mouse")] if s["mode"] == "drive" else []
        modes += [("dry-run", "Dry run")] if s["mode"] == "dry-run" else []
        keys = self.port.keys() or ()
        ready = [
            p[0]
            for p in models.PROVIDERS
            if p[0] == s["provider"] or p[2] and p[2] in keys or p[0] == models.HOSTED and s["colleoAI"]
        ]
        out = [
            pick("mode", "How it works", "Input mode", modes, True),
            pick("provider", "How it works", "Model", [(p, p) for p in ready], True),
            pick("speed", "How it works", "Speed", [("0", "Careful"), ("0.5", "Normal"), ("1", "Fast")]),
            pick("countdown", "Safety", "Wait for my answer",
                 [("30", "30 seconds"), ("60", "1 minute"), ("90", "90 seconds"), ("120", "2 minutes")]),
        ]  # fmt: skip
        if s["confirmRisky"] and not self.judge.missing:
            note = "Off: simple word rules decide what needs your OK."
            out.append(switch("smartSafety", "Safety", "Smart safety check", note, True))
        out.append(switch("planAutoAccept", "Work plans", "Start plans by themselves", "Risky steps ask either way."))
        if s["planAutoAccept"]:
            known = sorted({5, 10, 30, 60, 120, s["planAutoSeconds"]})
            out.append(
                pick("planAutoSeconds", "Work plans", "Time to review", [(str(n), f"{n} seconds") for n in known])
            )
        return [
            *out,
            switch("showPlanNote", "On the computer's screen", "Progress note"),
            switch("showIsland", "On the computer's screen", "Island at the top"),
            switch("showPreview", "On the computer's screen", "Live preview"),
            pick("dashboardMotion", "On the computer's screen", "Dashboard animations",
                 [(m, m.capitalize()) for m in stores.CHOICES["dashboardMotion"]]),
            switch("dashboardSounds", "On the computer's screen", "Sound for big moments",
                   "When a project is finished or needs you."),
            switch("drawingOn", "On the computer's screen", "Draw guidance"),
            switch("voiceOn", "Voice and memory", "Speak answers aloud on the computer"),
            switch("memory", "Voice and memory", "Remember what matters to you"),
        ]  # fmt: skip

    def send_settings(self):
        self.send("settings.state", items=self.phone_settings())

    # ---- small helpers

    def send(self, kind, /, go=False, **data):
        """`go`: the user wants something to happen, also after an earlier Stop."""
        if self.status == "connected":
            self.port.send({"op": "send", "kind": kind, "data": data, **({"go": True} if go else {})})

    @property
    def current(self):
        """The task that runs now, in this session."""
        run = f"{self.ready.get('session')}#"
        return next((t for t in self.history.tasks if t["state"] == "active" and t["run"].startswith(run)), None)

    def step(self, cmd_id):
        run = f"{self.ready.get('session')}#"
        for t in self.history.tasks[:20]:
            if t["run"].startswith(run):
                for s in t.get("steps", []):
                    if s["id"] == cmd_id:
                        return s
        return None

    def set_state(self, state, text=""):
        if self.reset:
            self.reset.cancel()
            self.reset = None
        self.companion, self.label = state, text
        # The brain says "Paused" for a stop too. A real pause has its own word
        # (the run state), which keeps it; a stop is over after a moment.
        if state in ("done", "error", "paused"):

            def rest():
                self.reset = None
                if self.companion in ("done", "error", "paused"):
                    self.companion, self.label = self.told if self.told[0] in ("thinking", "working") else ("idle", "")
                    self.port.changed()

            self.reset = self.port.later(STAY, rest)

    def show_answer(self, text):
        if text.strip():
            self.answer, self.problem = text.strip(), False

    def notify(self, notice, state="error"):
        """What went wrong, or is well again, as (the label, the card)."""
        self.show_problem(notice[1], notice[0], state)

    def show_problem(self, text, short=None, state="error"):
        self.problem = state == "error"
        self.answer = text = self.words(text.strip())
        self.dialogue = True
        self.set_state(state, notices.fit(self.words(short) if short else text))
        self.port.changed()

    # ---- what the pages show

    @property
    def orb(self):
        if self.listening or self.live:
            return "listening"
        if self.prompt or self.consent:
            return "waiting"
        if self.status == "unreachable":
            return "error"
        if self.status == "connecting":
            return "connecting"
        if self.run_state["paused"]:
            return "paused"
        if self.companion != "idle":
            return self.companion
        return "error" if self.problem else "idle"

    @property
    def shows_dialogue(self):
        """Whether the words under the orb show (`dialogueWanted` in AppState.swift). Not for a pause:
        the orb's pause sign says it, and a click on the orb opens Stop and Resume."""
        if self.prompt and self.prompt["kind"] != "clarify":
            return False  # the bar at the top has it
        if (
            self.dialogue
            or self.plan_card
            or self.prompt
            or self.listening
            or self.live
            or self.problem
            and self.answer
        ):
            return True
        if self.companion in ("listening", "thinking", "working", "waiting"):
            return not self.run_state["paused"]
        return self.companion == "error"

    @property
    def wrong(self):
        """What went wrong now. The last answer of an earlier task is not it."""
        if self.problem and self.answer:
            return self.words(self.answer)
        return (self.words(self.label) or (self.note and self.words(self.note))) if self.companion == "error" else ""

    @property
    def doing(self):
        """What the agent does right now, never what the user typed."""
        w, r = self.words, self.run_state
        if self.companion == "error" and self.label:
            return w(self.label)  # also over an open microphone: it may give no sound
        if self.listening:
            return w("Listening…")
        if r["paused"]:
            if self.hands_on:
                return w("Your turn. Hand back when you are done")
            return w("Paused: you moved the mouse" if r.get("reason") == "input" else "Paused")
        work = self.work
        if r["takeover"]:
            return w("Using your mouse · ") + work
        if self.live and not self.current:
            return w("Listening, talk any time")
        return work

    @property
    def work(self):
        w = self.words
        steps = (self.current or {}).get("steps") or []
        if steps:
            s = steps[-1]
            text = w(s["text"], s["detail"]) if s.get("detail") else w(s["text"])
            if s["state"] == "failed":
                why = (s.get("error") or "").split(":")[0]
                return w("Failed: {0}", text) + (f" ({why})" if why else "")
            return text
        if self.companion != "idle":
            return w(self.label) if self.label else w(WORDS[self.companion])
        if self.status == "connecting":
            if not self.desk_waits:
                return w("Connecting…")
            if self.mode == "drive":
                return w("Allow interaction, then Share")
            return w("Choose {0}, then Share", self.bound) if self.bound else w("Choose Share in the dialog")
        if self.answer and not self.problem:
            return re.sub(r"\*\*(.+?)\*\*", r"\1", self.answer)  # one plain line
        return w("Ready")

    def view(self):
        w, q, now = self.words, self.prompt, self.port.now()
        shown = None
        if q:
            left = q["left"] if q.get("held") else max(0, q["left"] - (now - q["since"]))
            shown = {k: q[k] for k in ("kind", "id", "text", "total")}
            shown.update(
                left=left, held=bool(q.get("held")), options=q.get("options", []), folder=q.get("folder", False)
            )
            if q["kind"] == "takeover":
                shown["text"] = w("Use your mouse and keyboard for this task. {0}", q["text"])
        task = self.current
        seen, recent = set(), []
        for t in self.history.tasks:
            if t["title"] not in seen and len(recent) < 25:
                seen.add(t["title"])
                recent.append(t["title"])
        return {
            "status": self.status, "stopKey": self.port.stop_keys(), "note": w(self.note) if self.note else "", "orb": self.orb,
            "prompt": shown, "highlight": self.highlight, "focus": self.focus,
            "bar": bool(self.expanded or self.listening or self.call or q),
            "voice": bool(self.listening or self.live), "listening": bool(self.listening), "live": self.live,
            "call": self.call, "muted": self.muted, "dialogue": self.shows_dialogue,
            "doing": self.doing, "busy": bool(self.listening or self.live or task or self.companion in ("thinking", "working")),
            "answer": w(self.answer) if self.problem else self.answer, "problem": self.problem, "wrong": self.wrong,
            "run": self.run_state, "handsOn": self.hands_on, "takeover": self.run_state["takeover"] or self.takeover_wanted,
            "planNext": self.plan_next, "planPossible": self.mode != "guide",
            "people": [{k: c.get(k) or "" for k in ("id", "name", "role", "color", "engine", "model")} for c in self.colleagues],
            "team": {k: (self.team or {}).get(k) for k in ("engines", "models")},
            "plan": self.plan, "planCard": self.plan_card,
            "planLeft": None if self.plan_deadline is None else max(0, self.plan_deadline - now),
            "task": task and {"title": task["title"], "for": time.time() - task["started"]},
            "recent": recent, "bound": self.bound, "mode": self.mode, "capture": self.capture_problem,
        }  # fmt: skip

    def settings_view(self):
        s = self.settings
        keys = sorted(self.port.keys() or ())
        return {
            **self.choosing_view(), **self.wizard_view(), "values": dict(s.values), "keys": keys, "speech": [{"id": i, "name": n, "size": z, "what": t, "state": self.speech.get(i, "missing"), "builtin": z == "Built in"} for i, n, z, t in models.SPEECH],
            "speechTip": models.suggested_speech(), "ready": self.ready_engines, "speechWorking": self.speech_working, "spoken": models.SPOKEN, "status": self.status, "mode": self.mode,
            "memory": {"tasks": self.memory.tasks, "preferences": self.memory.preferences},
            "facts": self.team_memory, "phone": self.phone, "team": self.team, "shortcutNote": self.shortcut_note,
            "judge": self.judge.missing and self.words(*self.judge.missing), "judgeModel": self.judge.model,
            "consent": self.consent, "note": self.note and self.words(self.note), "recipients": ", ".join(self.ready.get("recipients") or []), "bound": self.bound,
        }  # fmt: skip
