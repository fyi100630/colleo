"""The Ubuntu app (clients/linux/app) without a display: what it may start and
send, how questions are answered, what is kept, where drawings go. A recorder
stands in for the client, the brain and the windows."""

import base64
import importlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from colleo.config import DEFAULT_KEY_ENVS

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="the Ubuntu app runs on Linux")

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "clients/linux/app"
NAMES = (
    "judge",
    "models",
    "store",
    "core",
    "words",
    "ink",
    "computer",
    "desktop",
    "preview",
    "browser_stage",
    "plans",
    "choosing",
    "team",
    "screens",
    "voices",
    "wizard",
    "notices",
    "disclosure",
    "report",
    "updates",
)


def load():
    # Short names: scripts/ has a words.py too, so they do not stay in sys.modules.
    kept = {n: sys.modules.pop(n, None) for n in NAMES}
    sys.path.insert(0, str(APP))
    try:
        return SimpleNamespace(**{n: importlib.import_module(n) for n in NAMES})
    finally:
        sys.path.remove(str(APP))
        for name, module in kept.items():
            sys.modules.pop(name, None)
            if module:
                sys.modules[name] = module


app = load()


class Port(app.core.Port):
    def __init__(self, keys=("OPENAI_API_KEY",), front=("gedit", 7)):
        self.saved, self.front, self.time = keys, front, 100.0
        self.ops, self.timers, self.brains, self.stops, self.spoken, self.mic = [], [], [], 0, [], []
        self.has_keyboard = True
        self.found, self.tools, self.forward = [], ("codex", "antigravity"), False  # what the threads say
        self.opened, self.shut = [], []  # windows

    def send(self, op):
        self.ops.append(op)

    def start_brain(self, spec, options, done, keys=True):
        self.brains.append((spec, options))
        self.given_keys = keys
        done("ws://127.0.0.1:1/v1/session", "")

    def stop_brain(self):
        self.stops += 1

    def later(self, seconds, fn):
        timer = SimpleNamespace(seconds=seconds, fn=fn, on=True)
        timer.cancel = lambda: setattr(timer, "on", False)
        self.timers.append(timer)
        return timer

    def front_app(self):
        return self.front

    asking = None

    def front_later(self, then):
        if self.asking is not None:
            self.asking.append(then)
        return self.asking is not None

    unseen = False

    def front_unseen(self):
        return self.unseen

    def keys(self):
        return self.saved

    def key(self, name):
        return "sk-" + name

    def work(self, fn, done):
        done(self.found.pop(0) if self.found else None)

    def sign_in(self, cli, started, page, done):
        self.login = SimpleNamespace(cli=cli, page=page, done=done, cancelled=False)
        self.login.cancel = lambda: setattr(self.login, "cancelled", True)
        started(self.login if cli in self.tools else None)

    def copy_picture(self, png):
        return png.startswith(b"\x89PNG")

    def folder(self):
        return "/nowhere"

    def come_forward(self):
        self.forward = True

    def open_window(self, name):
        self.opened.append(name)

    def close_window(self, name):
        self.shut.append(name)

    def typing(self):
        return self.has_keyboard

    def speak(self, text):
        self.spoken.append(text)

    def microphone(self, on, why):
        self.mic.append((on, why))

    def now(self):
        return self.time

    def sent(self, kind):
        return [o["data"] for o in self.ops if o.get("op") == "send" and o["kind"] == kind]

    def hello(self):
        return [o for o in self.ops if o.get("op") == "hello"][-1]


def make(tmp_path, port=None, **settings):
    port = port or Port()
    s = app.store.Settings(tmp_path / "app.json")
    for k, v in settings.items():
        s.set(k, v)
    memory = app.store.Memory(tmp_path / "memory")
    return app.core.App(port, s, app.store.History(tmp_path / "history.json"), memory, app.words.Words()), port


def connected(tmp_path, **settings):
    a, port = make(tmp_path, **settings)
    a.connect()
    a.handle({"event": "ready", "session": "s1", "stt": "whisper:turbo", "takeover": True})
    return a, port


def brain(a, kind, **data):
    a.handle({"event": "brain", "type": kind, "data": data})


# ---- what a session may do


def test_a_script_never_acts_and_drive_needs_the_users_yes(tmp_path):
    a, port = make(tmp_path, provider="Demo", mode="drive", driveConsent=True)
    a.connect()
    assert port.hello()["mode"] == "dry-run"
    b, _ = make(tmp_path / "b", provider="OpenAI", mode="drive")
    assert b.mode == "background"
    b.settings.set("driveConsent", True)
    assert b.mode == "drive"
    b.practising = True
    assert b.mode == "dry-run", "the wizard's try-out touches nothing"


def test_background_names_one_app_or_does_not_start(tmp_path):
    a, port = make(tmp_path, provider="OpenAI", backgroundOn="app")
    a.act_ask("write it down")
    assert port.hello()["own_screen"] is False
    assert port.hello()["private"] == "pid:7" and a.view()["bound"] == "gedit" and port.hello()["takeover"] is False
    b, nothing = make(tmp_path / "b", Port(front=None), provider="OpenAI", backgroundOn="app")
    b.act_ask("write it down")
    assert not nothing.brains and not nothing.ops and b.problem and not b.wanted


def test_background_has_a_screen_of_its_own_and_needs_no_app(tmp_path):
    a, port = make(tmp_path, Port(front=None), provider="OpenAI", driveConsent=True)
    port.unseen = True  # what is in front says nothing about itself
    a.act_ask("write it down")
    hello = port.hello()
    assert hello["own_screen"] is True and hello["private"] is None and hello["takeover"] is False and not a.problem
    a.act_set("privateApp", "gedit")
    a.act_set("captureMode", "app")  # Private mode: that app and nothing else
    assert port.hello()["own_screen"] is False and port.hello()["private"] == "gedit"
    a.act_set("captureMode", "screen")
    a.act_set("mode", "guide")
    assert port.hello()["own_screen"] is False


def test_no_key_no_brain(tmp_path):
    a, port = make(tmp_path, Port(keys=()), provider="Anthropic")
    a.act_ask("hello")
    assert not port.brains and "needs a key" in a.answer


def test_consent_names_who_and_a_no_forgets_the_request(tmp_path):
    a, port = make(tmp_path, provider="OpenAI")
    a.act_ask("hello")
    a.handle({"event": "consent", "recipients": ["OpenAI (api.openai.com)"], "question": "Send?"})
    assert a.settings_view()["consent"]["recipients"] == "OpenAI (api.openai.com)"
    assert port.opened == ["disclosure"]
    assert not [o for o in port.ops if o.get("op") in ("consent", "text")], "nothing goes before the answer"
    a.do({"a": "agree", "ok": False})
    assert port.ops[-1] == {"op": "consent", "ok": False} and port.shut == ["disclosure"]
    a.handle({"event": "closed", "error": "you did not accept"})
    assert a.status == "off" and not a.wanted and not a.problem


# ---- the setup wizard


def test_the_first_look_has_no_key_no_app_and_leaves_nothing_behind(tmp_path):
    a, port = make(tmp_path, Port(keys=("OPENAI_API_KEY",)), provider="OpenAI", mode="background")
    a.act_step("agent")
    assert not port.brains, "nothing starts by itself"
    a.act_look()
    hello = port.hello()
    assert hello["look"] and hello["mode"] == "dry-run" and "private" not in hello and port.given_keys is False
    assert port.brains[0][0][0] == app.models.spec("Demo", "")[0]
    a.handle({"event": "ready", "session": "s1", "recipients": []})
    port.time += 0.25
    brain(a, "task.updated", task_id="1", title="scroll down", state="done")
    assert a.look == {"state": "done", "ms": 250} and a.status == "off" and port.stops
    assert a.look_possible and not a.looking and a.settings["provider"] == "OpenAI"


def test_a_first_look_that_fails_says_why_and_esc_ends_it(tmp_path):
    a, port = make(tmp_path, provider="OpenAI")
    a.act_look()
    a.handle({"event": "closed", "error": "it broke"})
    assert a.look["state"] == "failed" and a.look["why"] and a.status == "off"
    a.act_look()
    a.stopped()
    assert a.look["state"] == "failed" and not a.looking


def test_nothing_is_sent_before_the_share_page_is_agreed_to(tmp_path):
    a, port = make(tmp_path, provider="OpenAI")
    a.act_step("voice")
    assert a.settings["onboardingStep"] == "share", "what is sent comes first"
    assert port.hello()["mode"] == "dry-run"
    a.handle({"event": "consent", "recipients": ["OpenAI"], "added": ["OpenAI"], "question": "Send?"})
    assert not port.opened, "the page asks, no other window"
    assert not [o for o in port.ops if o.get("op") == "consent"]
    a.act_understood(["Someone else"])
    assert not [o for o in port.ops if o.get("op") == "consent"], "only for the companies the page named"
    a.act_understood(["OpenAI"])
    assert port.ops[-1] == {"op": "consent", "ok": True}
    a.act_step("voice")
    assert a.settings["onboardingStep"] == "voice"


def test_a_reader_faster_than_the_brain_is_not_asked_twice_but_new_names_are(tmp_path):
    for names, answered in ((["OpenAI"], True), (["OpenAI", "Google"], False)):
        a, port = make(tmp_path / str(answered), provider="OpenAI")
        a.act_step("share")
        a.act_understood(["OpenAI"])
        a.handle({"event": "consent", "recipients": names, "added": names, "question": "Send?"})
        assert ({"op": "consent", "ok": True} in port.ops) is answered


def test_a_wizard_closed_halfway_leaves_nothing_running(tmp_path):
    a, port = make(tmp_path, provider="OpenAI")
    a.act_step("share")
    a.end_wizard()
    assert a.status == "off" and port.stops and not a.practising


def test_the_practice_run_is_dry_and_counts_its_steps(tmp_path):
    a, port = connected(tmp_path, provider="OpenAI", disclosed=True)
    a.act_step("practice")
    a.handle({"event": "ready", "session": "s2"})
    a.act_practice()
    assert port.hello()["mode"] == "dry-run"
    brain(a, "task.updated", task_id="1", title="look", state="active")
    a.handle({"event": "line", "cmd_id": "1", "line": "click 5 5"})
    brain(a, "task.updated", task_id="1", title="look", state="done")
    assert a.demo["state"] == "done" and a.demo["steps"] == 1


def test_the_app_never_accepts_for_the_user():
    for f in APP.rglob("*.py"):
        assert "--yes" not in f.read_text(encoding="utf-8"), f.name


def test_a_request_waits_for_its_session(tmp_path):
    a, port = make(tmp_path, provider="OpenAI")
    a.act_ask("hello")
    assert not [o for o in port.ops if o["op"] == "text"]
    a.handle({"event": "ready", "session": "s1"})
    assert {"op": "text", "text": "hello", "replay": False} in port.ops


def test_the_open_shortcut_closes_only_a_bar_that_has_the_keyboard(tmp_path):
    a, port = connected(tmp_path)
    a.do({"a": "open"})
    port.has_keyboard, before = False, a.focus
    a.do({"a": "open"})
    assert a.expanded and a.focus == before + 1, "it takes the keyboard"
    port.has_keyboard = True
    a.do({"a": "open"})
    assert not a.expanded


def test_starting_without_an_app_open_is_no_problem(tmp_path):
    a, port = make(tmp_path, Port(front=None), provider="OpenAI", backgroundOn="app")
    a.do({"a": "connect", "quiet": True})
    assert not a.problem and not port.brains


def test_a_start_waits_for_the_desktop_to_say_which_app_is_in_front(tmp_path):
    a, port = make(tmp_path, Port(front=None), provider="OpenAI", backgroundOn="app")
    port.asking = []
    a.do({"a": "connect"})
    assert not a.problem and not port.brains
    [go], port.asking, port.front = port.asking, None, ("gedit", 7)
    go()
    assert not a.problem and port.brains


# ---- questions


def ask(a, kind="confirm", **more):
    data = {"summary": "press return (send)", "prompt": "Which?", "options": ["A", "B"], "countdown_s": 60, **more}
    brain(a, f"{kind}.request", **{f"{kind}_id": "q1"}, **data)


def test_an_approval_typed_before_the_question_could_be_read_does_not_count(tmp_path):
    a, port = connected(tmp_path)
    ask(a)
    a.do({"a": "reply", "id": "q1", "value": True})
    assert not port.sent("confirm.reply")
    port.time += 1
    a.do({"a": "reply", "id": "other", "value": True})
    assert not port.sent("confirm.reply")
    a.do({"a": "reply", "id": "q1", "value": True})
    assert port.sent("confirm.reply") == [{"confirm_id": "q1", "approved": True}]


def test_a_no_counts_at_once_and_so_does_running_out_of_time(tmp_path):
    a, port = connected(tmp_path)
    ask(a)
    a.do({"a": "reply", "id": "q1", "value": False})
    ask(a)
    waits = [t for t in port.timers if t.on]
    assert waits[-1].seconds == 60
    waits[-1].fn()
    assert [r["approved"] for r in port.sent("confirm.reply")] == [False, False]


@pytest.mark.parametrize("value", [0, 3, True, "1", 1.0])
def test_only_an_option_on_the_list_answers(tmp_path, value):
    a, port = connected(tmp_path)
    ask(a, "decision")
    port.time += 1
    a.do({"a": "reply", "id": "q1", "value": value})
    assert not port.sent("decision.reply") and a.prompt


def test_an_option_goes_with_its_words(tmp_path):
    a, port = connected(tmp_path)
    ask(a, "decision")
    port.time += 1
    a.do({"a": "reply", "id": "q1", "value": 2})
    assert port.sent("decision.reply") == [{"decision_id": "q1", "choice": 2, "label": "B"}]


def test_stop_ends_the_question_the_call_and_the_waiting_requests(tmp_path):
    a, port = connected(tmp_path, voiceSource="computer")
    a.do({"a": "call"})
    assert a.live and port.mic == [(True, "live")]
    ask(a)
    a.do({"a": "stop"})
    assert {"op": "stop"} in port.ops and port.sent("live.stop") and port.mic[-1] == (False, "live")
    assert port.sent("confirm.reply") == [{"confirm_id": "q1", "approved": False}]
    assert not a.live and a.prompt is None and a.answer == "Stopped"


def test_the_real_mouse_is_lent_only_with_the_drive_switch(tmp_path):
    a, port = connected(tmp_path)
    a.do({"a": "takeover"})
    assert not port.sent("takeover.set") and a.problem
    a.settings.set("driveConsent", True)
    a.do({"a": "takeover"})
    assert port.sent("takeover.set") == [{"on": True}]


def test_an_app_that_says_nothing_about_itself_is_not_taken_for_the_one_before(tmp_path):
    """Chrome that was open before Colleo: the work must not go to the app the user left."""
    a, port = connected(tmp_path, mode="background", backgroundOn="app")
    port.front, port.unseen = None, True
    sent = len(port.ops)
    a.do({"a": "ask", "text": "press save"})
    assert not [op for op in port.ops[sent:] if op["op"] == "text"]
    assert "close it and open it again" in a.answer and a.problem


def test_a_desktop_that_did_not_lend_the_mouse_is_said_with_the_way_to(tmp_path):
    a, port = connected(tmp_path, driveConsent=True)
    a.ready["takeover"] = False
    a.do({"a": "takeover"})
    assert not port.sent("takeover.set") and "Allow Remote Interaction" in a.answer


# ---- plans


def plan(a, state="review", rev=1):
    step = {"id": "s1", "title": "Open it", "status": "pending", "origin": "plan", "details": []}
    brain(
        a,
        "plan.updated",
        plan_id="p1",
        task_id="1",
        rev=rev,
        state=state,
        title="T",
        summary="",
        assumptions=[],
        steps=[step],
    )


def test_a_plan_waits_unless_the_user_let_plans_start(tmp_path):
    a, port = connected(tmp_path)
    plan(a)
    assert a.plan_deadline is None and not port.sent("plan.reply")
    a.do({"a": "plan_start"})
    assert port.sent("plan.reply") == [{"plan_id": "p1", "action": "start", "rev": 1}]


def test_touching_a_plan_that_starts_by_itself_holds_it(tmp_path):
    a, port = connected(tmp_path, planAutoAccept=True)
    plan(a)
    timer = port.timers[-1]
    assert timer.on and timer.seconds == 10
    a.do({"a": "plan_hold"})
    assert not timer.on
    plan(a, rev=2)
    assert a.plan_deadline is None, "it stays held"


# ---- a paired phone


def test_a_phone_cannot_change_what_only_the_user_here_may(tmp_path):
    a, _ = connected(tmp_path)
    before = dict(a.settings.values)
    for key, value in [
        ("driveConsent", True),
        ("confirmRisky", True),
        ("captureMode", "app"),
        ("mode", "drive"),
        ("speed", "9"),
    ]:
        brain(a, "settings.set", key=key, value=value)
    assert a.settings.values == before
    brain(a, "settings.set", key="speed", value="1")
    assert a.settings["speed"] == 1.0


# ---- the words


@pytest.mark.parametrize(
    "line, said",
    [
        ("click 712 116", ("Clicked", "")),
        ("press ctrl+s", ("Pressed {0}", "ctrl+s")),
        ("press #3", ("Pressed", "")),
        (r'type "say \"hi\""', ('Typed "{0}"', 'say "hi"')),
        ('point 3 4 "Search"', ('Pointed at "{0}"', "Search")),
        ("point 3 4", ("Pointed", "")),
        ("done", ("Done", "")),
    ],
)
def test_steps_are_told_in_plain_words(line, said):
    assert app.core.step_words(line) == said


def test_only_the_brains_own_sentences_are_translated_in_an_answer(tmp_path):
    a, port = connected(tmp_path)
    a.words = app.words.Words("zh-Hant", (ROOT / "src/colleo/lang", APP / "ui/lang"))
    brain(a, "say", text="The team works on it.")
    assert a.answer == "團隊正在處理。"
    brain(a, "say", text="Stopped after 3 of 5 steps. On this Mac")
    assert a.answer == "Stopped after 3 of 5 steps. On this Mac"


def test_the_words_say_computer_and_every_own_sentence_is_whole():
    lang = ROOT / "src/colleo/lang"
    w = app.words.Words("zh-Hant", (lang, APP / "ui/lang"))
    assert not [v for v in w.table().values() if "Mac" in v and "macOS" not in v]
    own = json.loads((APP / "ui/lang/zh-Hant.json").read_text(encoding="utf-8"))
    for english, chinese in own.items():
        assert sorted(re.findall(r"\{\d\}", english)) == sorted(re.findall(r"\{\d\}", chinese)), english
    assert app.words.Words("en")("On this Mac") == "On this computer"


def test_every_sentence_of_the_pages_has_its_chinese():
    """A page looks its words up when it shows them, so a missing one is English among Chinese."""
    table = app.words.Words("zh-Hant", (ROOT / "src/colleo/lang", APP / "ui/lang")).table()
    word = r'"((?:[^"\\]|\\.)*)"'
    shows = re.compile(rf"\b(?:T|btn|line|sect|note|flip|text_|quit)\(\s*{word}(?:\s*,\s*{word})?")
    found = [m for page in (APP / "ui").glob("*.js") for m in shows.findall(page.read_text(encoding="utf-8"))]
    said = {json.loads(f'"{s}"') for pair in found for s in pair if re.search("[A-Z][a-z]", s)}
    put_together = {"fix", "added", "Zoom", "coral", "blue", "green", "violet", "amber", "teal", "pink", "slate"}
    assert len(said) > 300 and not sorted((said | put_together) - set(table))


def test_the_language_is_the_users_then_the_systems():
    have = {"zh-Hant", "zh-Hans", "fr", "pt-BR"}
    assert app.words.pick("", ["zh_TW.UTF-8"], have) == "zh-Hant"
    assert app.words.pick("", ["zh_CN"], have) == "zh-Hans"
    assert app.words.pick("fr", ["zh_TW"], have) == "fr"
    assert app.words.pick("", ["xx_YY", "pt_PT"], have) == "pt-BR"
    assert app.words.pick("", [], have) == "en"


def test_the_team_page_script_still_has_what_is_replaced():
    script = (ROOT / "src/colleo/phone/worker/app.js.txt").read_text(encoding="utf-8")
    assert "function trMac(text) {" in app.words.for_team_page(script, "zh-Hant")


def test_the_models_and_the_key_names_are_the_brains():
    for _, vendor, key, *_ in app.models.PROVIDERS:
        if key:
            assert key == DEFAULT_KEY_ENVS[vendor][0]


# ---- what is kept


def test_settings_take_only_what_they_can_be(tmp_path):
    path = tmp_path / "app.json"
    path.write_text(
        json.dumps({"mode": "anything", "countdown": 9999, "driveConsent": "yes", "speed": True, "extra": 1})
    )
    s = app.store.Settings(path)
    assert (s["mode"], s["countdown"], s["driveConsent"], s["speed"]) == ("background", 120, False, 0.5)
    assert not s.set("nothing", 1) and s.set("speed", 1)
    assert path.stat().st_mode & 0o777 == 0o600
    path.write_text("{")
    assert app.store.Settings(path).values == app.store.DEFAULTS


def test_memory_keeps_no_secret_and_can_be_cleared(tmp_path):
    m = app.store.Memory(tmp_path / "m")
    m.record("My password is hunter2")
    m.record("Remember that I prefer short answers")
    m.record("send it with sk1234567890abcdefghijkl please")
    text = m.path.read_text()
    assert "hunter2" not in text and "sk1234567890" not in text
    assert "short answers" in m.context()
    m.clear()
    assert not m.path.exists() and m.context() == ""


def test_a_memory_folder_others_can_change_is_not_written(tmp_path):
    (tmp_path / "m").mkdir()
    (tmp_path / "m").chmod(0o777)
    m = app.store.Memory(tmp_path / "m")
    m.record("hello")
    assert not m.path.exists()


def test_a_task_the_app_did_not_see_end_is_stopped(tmp_path):
    path = tmp_path / "h.json"
    path.write_text(json.dumps([{"run": "s#1", "state": "active"}, "junk", {}]))
    assert [t["state"] for t in app.store.History(path).tasks] == ["stopped"]


# ---- the screen that cannot be sent


def test_a_screen_that_cannot_be_sent_is_said_once_it_lasts(tmp_path):
    a, port = connected(tmp_path, captureMode="app", privateApp="gedit")
    a.handle({"event": "capture", "problem": "no frame: NoTargetWindow"})
    first = port.timers[-1]
    a.handle({"event": "capture", "problem": None})
    assert not first.on and a.label == ""  # the window was only moving
    a.handle({"event": "capture", "problem": "no frame: NoTargetWindow"})
    port.timers[-1].fn()
    assert a.companion == "error" and a.label == "Show the shared app's window"
    a.handle({"event": "capture", "problem": "Screen paused: a password field is focused"})
    port.timers[-1].fn()
    assert a.label.startswith("Screen paused: a password field")
    a.handle({"event": "capture", "problem": "X11 error BadMatch"})
    port.timers[-1].fn()
    assert a.label == "Screen capture failed. Try reconnecting."  # never the system's own words


# ---- drawings and pictures


def test_a_copied_picture_reaches_the_clipboard_or_the_brain_hears_why(tmp_path):
    a, port = connected(tmp_path)
    for png, error in (b"\x89PNG\r\n\x1a\n", None), (b"GIF89a", "copy_failed"):
        a.handle({"event": "copy", "cmd_id": "c1", "png": base64.b64encode(png).decode()})
        assert port.ops[-1] == {"op": "drawn", "cmd_id": "c1", "error": error}


def test_a_drawing_lands_where_its_frame_was():
    board = app.ink.Board()
    event = {"region": [100, 50, 800, 400], "frame": [400, 200], "element": None}

    def screen(x, y):
        return [0, 0, 1600, 900]

    assert board.line({**event, "line": "box 10 20 30 40"}, screen, 0) is None
    assert board.items[0]["rect"] == [120, 90, 60, 80]
    x, y, label = board.line({**event, "line": 'point 10 20 "Here"'}, screen, 0)
    assert (x, y, label) == (120, 90, "Here")
    assert board.line({**event, "line": "not a line"}, screen, 0) is None
    assert board.expire(0) and not board.expire(1000) and not board.items


def drawn(*lines, board=None, **event):
    """A board after those lines, and what the brain heard from it."""
    heard = []
    board = board or app.ink.Board(lambda *said: heard.append(said))
    event = {"region": [0, 0, 1600, 900], "frame": [1600, 900], "element": None, "cmd_id": "c1", **event}
    for text in lines:
        board.line({**event, "line": text}, lambda x, y: [0, 0, 1600, 900], 0, lambda x, y: (7, 100, 100))
    return board, heard


def test_ink_goes_where_its_moves_say():
    board, _ = drawn("pen 700 600 50 60 70 -40 80 80")
    assert board.items[0]["points"] == [[700.5, 600.5], [750.5, 660.5], [820.5, 620.5], [900.5, 700.5]]


def test_what_the_user_kept_is_never_pushed_out():
    board, _ = drawn(*(f"box {n}0 10 20 20 @k{n} keep" for n in range(1, 9)))
    with pytest.raises(app.ink.Refused, match="draw_limit: at most 8 kept"):
        drawn("box 500 10 20 20 keep", board=board)
    for n in range(30):
        drawn(f"box {n}1 200 20 20", board=board)
    assert len(board.items) == 24 and sum(i["keep"] for i in board.items) == 8
    drawn("box 900 10 20 20 @k1 keep", board=board)  # the same name: in its place
    assert board.items[0]["rect"][0] == 900 and len(board.items) == 24


def test_nothing_is_drawn_over_a_password_or_while_drawing_is_off():
    with pytest.raises(app.ink.Refused, match="draw_secure_field"):
        drawn("box 100 100 200 40", covered=[[0.1, 0.12, 0.05, 0.03]])
    board, _ = drawn("box 600 600 200 40", covered=[[0.1, 0.12, 0.05, 0.03]])
    assert len(board.items) == 1
    heard = []
    board.tell = lambda *said: heard.append(said)
    board.pause(True)
    with pytest.raises(app.ink.Refused, match="draw_paused"):
        drawn("box 600 600 200 40", board=board)
    board.pause(False)
    assert not board.items and heard == [("paused", [], "user"), ("resumed", [], "user")]


def test_the_keyring_is_shared_only_when_the_user_says_so(tmp_path):
    a, port = connected(tmp_path, mode="background")
    assert port.hello()["own_screen"] is True and port.hello()["own_keyring"] is False, "off at first"
    a.act_set("ownKeyring", True)
    a.connect()
    assert port.hello()["own_keyring"] is True
    a.act_set("backgroundOn", "app")
    a.connect()
    assert port.hello()["own_keyring"] is False, "nothing to share it with"
    assert "ownKeyring" not in a.ON_PHONE


def test_nothing_of_its_own_screen_is_drawn_on_the_users():
    own = {"region": [app.ink.OWN_SCREEN, 0, 1440, 900], "frame": [1440, 900]}
    board = app.ink.Board()
    with pytest.raises(app.ink.Refused, match="draw_own_screen"):
        drawn('box 1038 664 110 45 "Save"', board=board, **own)
    drawn('point 700 400 "Here"', board=board, **own)
    assert not board.items


def test_what_a_task_ended_with_stays_until_the_next_one(tmp_path):
    a, port = connected(tmp_path)
    board, port.draw = app.ink.Board(), lambda e: board.result(e["result"], 0) if "result" in e else None
    texts = lambda: [i["text"] for i in board.items]  # noqa: E731
    brain(a, "task.updated", task_id="1", title="one", state="active")
    brain(a, "task.updated", task_id="1", title="one", state="done", notes=["Saved it.", "Quit Discord first."])
    board.expire(10_000)
    assert texts() == ["Quit Discord first."], "all of it, and it does not fade"
    brain(a, "task.updated", task_id="2", title="two", state="active")
    assert not texts()
    a.handle({"event": "line", "line": 'answer "It is 4."', "cmd_id": "c1"})
    a.handle({"event": "done", "cmd_id": "c1", "ok": True})
    brain(a, "task.updated", task_id="2", title="two", state="done", notes=["Answered."])
    assert not texts(), "the answer has its own card"


def test_an_app_left_on_its_own_screen_is_closed_only_when_the_user_says_so(tmp_path):
    a, port = connected(tmp_path, mode="background")
    asked = lambda: [o for o in port.ops if o["op"] == "kept"]  # noqa: E731
    chat = {"event": "kept", "apps": [{"name": "Discord", "pid": 7}]}

    def run(n, end="done"):
        brain(a, "task.updated", task_id=n, title=n, state="active")
        assert a.prompt is None, "the next task goes on with it"
        if end == "esc":
            a.stopped()
        brain(a, "task.updated", task_id=n, title=n, state="done" if end == "done" else "stopped", notes=["Read."])
        assert asked()[-1] == {"op": "kept"}

    run("1")
    a.handle({"event": "kept", "apps": []})
    assert a.prompt is None, "nothing there, no question"
    a.handle(chat)
    a.handle(chat)
    assert (
        "Discord" in a.prompt["text"]
        and a.prompt["options"][a.highlight - 1] == "Leave it open on Colleo's own screen"
        and not a.prompts
    )
    a.reply(a.prompt["id"], None)  # Esc, or the time is over
    a.handle(chat)
    port.time += 5
    a.reply(a.prompt["id"], 1)
    assert not any(o.get("close") for o in port.ops)
    a.handle(chat)
    run("2", "esc")
    assert len(asked()) == 2, "once for each task"
    a.handle(chat)
    port.time += 5
    a.reply(a.prompt["id"], 2)
    assert asked()[-1] == {"op": "kept", "close": [7]}
    a.handle({"event": "gave_back", "closed": ["Discord"], "left": []})
    assert a.answer == "Discord is closed. You can open it yourself now." and not a.problem
    a.handle({"event": "gave_back", "closed": [], "left": ["Discord"]})
    assert a.problem
    brain(a, "task.updated", task_id="3", title="3", state="active")
    a.handle(chat)
    assert a.prompt is None, "a task that runs is not disturbed"
    b, other = connected(tmp_path / "b", mode="background", backgroundOn="app")
    brain(b, "task.updated", task_id="1", title="1", state="active")
    brain(b, "task.updated", task_id="1", title="1", state="done")
    assert not [o for o in other.ops if o["op"] == "kept"], "there is no such screen"


def test_drawings_move_with_their_window_and_go_with_it():
    def screen(x, y):
        return [0, 0, 1600, 900]

    board, heard = drawn("box 200 200 50 50 @a", "arrow 300 300 400 400 @b", 'label 600 600 "Here"')
    board.follow({7: (130, 90)}, {}, screen, 1)
    board.follow({7: (130, 90)}, {}, screen, 1.2)
    assert board.items[0]["rect"][:2] == [230, 190] and board.items[1]["points"][0] == [330.5, 290.5]
    board.settle(1.4)
    assert heard == []  # one word, once they stand still
    board.settle(1.6)
    assert heard == [("moved", ["a", "b"], "client"), ("moved", [], "client")]
    board.follow({7: None}, {}, screen, 2)
    assert not board.items and heard[-1] == ("dismissed", ["a", "b"], "client")


def test_a_drawing_on_an_element_follows_that_instead():
    def screen(x, y):
        return [0, 0, 1600, 900]

    board, heard = drawn("box #3 @a", element=[100, 100, 40, 20])
    assert board.items[0]["rect"] == [96, 96, 48, 28] and board.windows == {7}
    board.follow({}, {"c1": [100, 150, 40, 20]}, screen, 1)
    assert board.items[0]["rect"] == [96, 146, 48, 28] and not board.windows
    board.follow({}, {"c1": None}, screen, 2)
    assert not board.items and heard == [("dismissed", ["a"], "client")]


def test_a_pointed_out_element_gets_a_box_and_its_words_under_it():
    board, _ = drawn('point #3 "Press"', element=[100, 100, 40, 20])
    box, label = board.items
    assert (box["shape"], box["rect"]) == ("box", [96, 96, 48, 28])
    assert (label["text"], label["anchor"]) == ("Press", [120, 144])


# ---- the programs behind it


def test_the_brain_gets_the_saved_keys_and_none_of_the_shells():
    env = app.computer.child_env(
        {"PATH": "/bin", "OPENAI_API_KEY": "shell", "COLLEO_OWNER_BRAIN": "x"},
        {"GEMINI_API_KEY": "own", "XAI_API_KEY": ""},
        "tok",
    )
    assert "OPENAI_API_KEY" not in env and "COLLEO_OWNER_BRAIN" not in env and "XAI_API_KEY" not in env
    assert (env["GEMINI_API_KEY"], env["COLLEO_APP_KEYS"], env["COLLEO_OWNER_TOKEN"]) == (
        "own",
        "GEMINI_API_KEY",
        "tok",
    )
    assert env["COLLEO_EXIT_WITH_APP"] == "1"


def gone(pid):
    try:
        return Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[0] == "Z"
    except OSError:
        return True


@pytest.mark.skipif(sys.platform != "linux", reason="reads /proc")
def test_an_app_that_dies_takes_the_brain_and_the_client_with_it(tmp_path):
    # A crash runs no cleanup code: the closed pipes have to do it.
    stand_in = tmp_path / "AppRun"
    stand_in.write_text(
        textwrap.dedent(f"""\
        #!{sys.executable}
        import os, socket, sys
        if sys.argv[1] == "brain":
            s = socket.create_server(("127.0.0.1", int(sys.argv[3])))
        open(r"{tmp_path}/" + sys.argv[1], "w").write(str(os.getpid()))
        sys.stdin.read()
        """)
    )
    stand_in.chmod(0o755)
    host = tmp_path / "host.py"
    host.write_text(
        textwrap.dedent(f"""\
        import sys, time
        sys.path.insert(0, {str(APP)!r})
        import computer
        b = computer.Brain()
        assert b.ensure("fake:demo", [], {{}}, {{}}) == ""
        c = computer.Client(b, [("talk", "ctrl+space")], print, print)
        time.sleep(60)
        """)
    )
    env = {**os.environ, "COLLEO_APPRUN": str(stand_in), "XDG_STATE_HOME": str(tmp_path)}
    process = subprocess.Popen([sys.executable, str(host)], env=env)
    try:
        files = [tmp_path / "brain", tmp_path / "client"]
        end = time.monotonic() + 15
        while time.monotonic() < end and not all(f.exists() and f.read_text() for f in files):
            time.sleep(0.05)
        pids = [int(f.read_text()) for f in files]
        assert not any(map(gone, pids))
        process.kill()
        process.wait(10)
        while time.monotonic() < end and not all(map(gone, pids)):
            time.sleep(0.05)
        assert all(map(gone, pids))
    finally:
        process.kill()
        process.wait(10)


def test_a_brain_that_does_not_start_says_why_without_a_key(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    stand_in = tmp_path / "AppRun"
    stand_in.write_text('#!/bin/sh\necho "error: bad key $OPENAI_API_KEY" >&2\nexit 1\n')
    stand_in.chmod(0o755)
    b = app.computer.Brain(lambda: str(stand_in))
    why = b.ensure("openai:x", [], {}, {"OPENAI_API_KEY": "sk-very-private"})
    assert "error: bad key" in why and "sk-very-private" not in why


def test_stopping_a_brain_leaves_the_one_that_replaces_it(tmp_path, monkeypatch):
    """A setting stops the brain and starts another at once; whoever is first, the new one stays."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    stand_in = tmp_path / "AppRun"
    stand_in.write_text(
        "#!/usr/bin/env python3\nimport socket, sys\ns = socket.create_server(('127.0.0.1', int(sys.argv[3])))\n"
        "sys.stdin.read()\n"
    )
    stand_in.chmod(0o755)
    b = app.computer.Brain(lambda: str(stand_in))
    assert b.ensure("a", [], {}, {}) == ""
    old, ends = b.process, []
    monkeypatch.setattr(
        app.computer.threading, "Thread", lambda target, daemon: SimpleNamespace(start=lambda: ends.append(target))
    )
    b.stop_soon()
    assert b.ensure("a", [], {}, {}) == "" and b.process is not old and old.poll() is not None
    ends.pop()()  # the stop gets its turn only now
    assert b.process.poll() is None
    b.stop_soon()
    ends.pop()()
    assert b.process is None


# ---- the desktop


def test_the_stop_key_for_gnome():
    d = app.desktop
    assert d.accelerator("ctrl+alt+space") == "<Control><Alt>space"
    assert d.accelerator("ctrl+shift+escape") == "<Control><Shift>Escape"
    for combo in ("ctrl+pageup", "alt+,", "ctrl+shift+delete", "super+forwarddelete", "f9"):
        assert d.keys(d.accelerator(combo)) == combo
    assert d.keys("<Primary><Alt>t") == "ctrl+alt+t" and d.keys("disabled") == d.keys("") == ""
    assert d.shown("ctrl+shift+escape") == "Ctrl + Shift + Escape".replace("Escape", "Esc")
    assert d.gnome({"XDG_CURRENT_DESKTOP": "ubuntu:GNOME"}) and not d.gnome({"XDG_CURRENT_DESKTOP": "KDE"})
    assert d.wayland({"XDG_SESSION_TYPE": "wayland"}) and not d.wayland({"XDG_SESSION_TYPE": "x11"})


def test_keys_the_desktop_uses_itself_are_no_stop_key(monkeypatch):
    """GNOME keeps Ctrl+Alt+Esc for switching panels, and hands it to nobody else."""
    d = app.desktop.Desktop.__new__(app.desktop.Desktop)
    d.portal_shortcuts, bound = False, {"binding": "<Control><Shift>Escape"}
    path = app.desktop.CUSTOM + "colleo-stop/"
    get = SimpleNamespace(get_strv=lambda key: [path], get_string=lambda key: bound[key])
    d.gio = SimpleNamespace(Settings=SimpleNamespace(new=lambda s: get, new_with_path=lambda s, p: get))
    monkeypatch.setattr(d, "_schema", lambda: True, raising=False)
    monkeypatch.setattr(d, "reserved", lambda: {"ctrl+alt+escape": "Switch system controls directly"}, raising=False)
    assert d.stop_key == "ctrl+shift+escape"
    bound["binding"] = "<Control><Alt>Escape"
    assert not d.stop_key and d.free_stop_key == "ctrl+shift+escape"


def test_only_an_old_gnome_on_wayland_forgets_the_shape_of_a_window(monkeypatch):
    said = SimpleNamespace(unpack=lambda: said.version)
    proxy = SimpleNamespace(get_cached_property=lambda name: said)
    gio = SimpleNamespace(
        BusType=SimpleNamespace(SESSION=2), bus_get_sync=lambda *_: None, DBusProxy=SimpleNamespace(new_sync=lambda *_: proxy)
    )  # fmt: skip
    for version, desk, wayland, forgets in (
        ("42.9", "ubuntu:GNOME", True, True),
        ("46.2", "ubuntu:GNOME", True, False),
        ("50.1", "ubuntu:GNOME", True, False),
        ("42.9", "ubuntu:GNOME", False, False),
        ("42.9", "KDE", True, False),
    ):
        said.version = version
        monkeypatch.setenv("XDG_CURRENT_DESKTOP", desk)
        monkeypatch.setattr(app.desktop, "wayland", lambda on=wayland: on)
        assert app.desktop.Desktop(gio, "colleo-app").forgets_shapes is forgets, (version, desk, wayland)


def test_no_app_is_asked_for_all_its_actions_at_once():
    """That ends a GTK 3 app on Ubuntu 22.04: at-spi2-atk 2.38 writes a reply that D-Bus aborts on."""
    code = (Path(__file__).parents[1] / "clients/linux/src/atspi_dbus.rs").read_text(encoding="utf-8")
    assert '"NActions"' in code and '"GetActions"' not in code


def test_the_end_of_the_session_before_is_not_the_end_of_this_one(tmp_path):
    """Another model starts another brain, and the client says that the first one is gone."""
    a, _ = connected(tmp_path, provider="OpenAI")
    before = a.hello["n"]
    a.reconnect()
    assert a.status == "connecting" and a.hello["n"] == before + 1
    a.handle({"event": "closed", "error": "WebSocket protocol error", "n": before})
    assert a.status == "connecting" and not a.problem
    a.handle({"event": "closed", "error": "no brain", "n": before + 1})
    assert a.status == "unreachable" and a.problem


def test_a_task_ends_with_its_session(tmp_path):
    a, _ = connected(tmp_path, provider="OpenAI")
    a.handle({"event": "brain", "type": "task.updated", "data": {"task_id": "t1", "title": "wait", "state": "active"}})
    assert a.current
    a.lost("Colleo's client ended.", again=False)
    assert not a.current and a.history.tasks[0]["state"] == "stopped" and a.history.tasks[0]["ended"]


def test_the_users_own_stop_keys(tmp_path):
    a, port = connected(tmp_path, provider="OpenAI")
    a.handle({"event": "shortcut", "id": "colleo-alt-stop", "down": True})
    assert not [o for o in port.ops if o.get("op") == "stop"], "the client stops by itself while a session runs"
    a.status = "idle"
    a.handle({"event": "shortcut", "id": "colleo-alt-stop", "down": True})
    assert [o for o in port.ops if o.get("op") == "stop"]


def test_taken_talk_keys_move_and_say_so(tmp_path):
    a, _ = make(tmp_path)
    a.handle({"event": "shortcut_problem", "text": "CTRL+space: another program uses this shortcut"})
    assert a.settings["talk"] == "ctrl+shift+space" and "Ctrl + Shift + Space" in a.shortcut_note
    a.handle({"event": "shortcut_problem", "text": "SHIFT+LOGO+space: another program uses this shortcut"})
    assert a.shortcut_note == "Shift + Super + Space is already used by another app. Pick another shortcut."


def test_start_at_login_is_one_file(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    d = app.desktop.Desktop.__new__(app.desktop.Desktop)
    d.command = "/usr/bin/colleo-app"
    d.login(True)
    assert "Exec=/usr/bin/colleo-app --background\n" in d.autostart.read_text()
    d.login(False)
    d.login(False)
    assert not d.autostart.exists()


def test_the_pages_load_nothing_from_outside():
    for f in (APP / "ui").glob("*.js"):
        text = f.read_text(encoding="utf-8")
        assert not re.search(r"""(import|fetch|src\s*=)\s*\(?\s*["'`]https?:""", text), f.name
        for markup in re.findall(r"innerHTML = (.*)", text):
            assert "${" not in markup, "only fixed markup: text goes in as text"


# ---- the live preview


def test_the_preview_shows_a_window_the_user_does_not_see():
    want = app.preview.wanted
    assert want(True, "background", True, False, False, 7, 9)
    assert not want(True, "background", True, False, False, 7, 7), "it is in front already"
    assert want(True, "background", True, True, False, 7, 7), "Hand back stays in reach"
    for off in ((False, "background", True), (True, "drive", True), (True, "background", False)):
        assert not want(*off, False, False, 7, 9)
    assert not want(True, "background", True, False, True, 7, 9), "hidden for this task"
    area = SimpleNamespace(width=1600, height=1000)
    assert app.preview.size(False, 0.5, area) == (300, 220)
    assert app.preview.size(True, 0.5, area) == (992, 540)
    assert app.preview.size(True, 2, area) == (480, 720)


def test_take_over_pauses_and_hand_back_goes_on(tmp_path):
    a, port = connected(tmp_path, provider="OpenAI")
    a.ready["target_pid"] = 7
    raised = []
    port.bring_forward = raised.append
    a.do({"a": "preview_take"})
    assert a.hands_on and raised == [7] and port.sent("task.pause")
    brain(a, "run.state", paused=True, takeover=False)
    assert a.hands_on
    a.do({"a": "preview_take"})
    assert not a.hands_on and port.sent("task.resume") and raised == [7]
    a.do({"a": "preview_hide"})
    assert a.preview_dismissed
    brain(a, "task.updated", task_id="2", title="next", state="active")
    assert not a.preview_dismissed, "the next task shows it again"


# ---- models, plans and accounts

IN, OUT, NONE = "signed-in", "signed-out", "missing"


def test_what_works_already_is_picked_in_the_brains_own_order():
    first = app.models.first_working
    assert first(()) == ("Demo", "demo")
    assert first((), ollama=("llama3", "llava:7b")) == ("Local", "llava:7b")
    assert first((), hosted=True)[0] == "Colleo AI"
    assert first((), chatgpt=True, hosted=True) == ("ChatGPT plan", "default")
    assert first(("GEMINI_API_KEY",)) == ("Demo", "demo")  # its default failed a safety check in the benchmark
    assert first(("DEEPSEEK_API_KEY", "GEMINI_API_KEY"))[0] == "DeepSeek"
    assert first(("OPENROUTER_API_KEY", "OPENAI_API_KEY"), chatgpt=True)[0] == "OpenAI"  # the cheaper safe one


def test_a_first_pick_waits_for_the_sign_ins_and_a_choice_of_the_user_stays(tmp_path):
    a, port = make(tmp_path, Port(keys=()))
    assert a.settings["provider"] == "Demo" and a.settings["pickedForMe"]
    port.found = [None, ({"codex": IN, "claude": OUT, "antigravity": NONE}, [])]
    a.do({"a": "begin"})
    assert a.settings["provider"] == "ChatGPT plan" and port.brains[-1][0] == "chatgpt:default"
    a.do({"a": "set", "key": "provider", "value": "Demo"})
    port.found = [None, ({"codex": IN}, [])]
    a.do({"a": "begin"})
    assert a.settings["provider"] == "Demo"


def test_a_plan_goes_back_to_the_model_from_before_and_never_to_the_demo(tmp_path):
    a, _ = make(tmp_path, provider="OpenAI", model="gpt-6-sol")
    a.do({"a": "plan_use", "cli": "codex", "on": True})
    assert (a.settings["provider"], a.settings["model"]) == ("ChatGPT plan", "default")
    a.do({"a": "plan_use", "cli": "codex", "on": False})
    assert (a.settings["provider"], a.settings["model"]) == ("OpenAI", "gpt-6-sol")
    a.settings.set("provider", "Demo")
    a.do({"a": "plan_use", "cli": "codex", "on": True})
    a.do({"a": "plan_use", "cli": "codex", "on": False})
    assert a.settings["provider"] == "OpenRouter"


def test_an_antigravity_plan_needs_the_risky_switch(tmp_path):
    a, _ = make(tmp_path, provider="OpenAI", model="gpt-6-luna")
    names = lambda: [p["name"] for p in a.settings_view()["providers"]]  # noqa: E731
    a.do({"a": "plan_use", "cli": "antigravity", "on": True})
    assert a.settings["provider"] == "OpenAI" and "Antigravity plan" not in names()
    assert "COLLEO_RISKY_AGY" not in a.brain_options()[1]
    a.do({"a": "agy_main", "on": True})
    assert a.settings["provider"] == "Antigravity plan" and "Antigravity plan" in names()
    assert a.brain_options()[1]["COLLEO_RISKY_AGY"] == "1"
    a.do({"a": "main_model", "source": "Antigravity plan", "model": "gemini-helium-low"})
    assert a.settings["model"] == "gemini-helium-low"
    a.do({"a": "agy_main", "on": False})
    assert (a.settings["provider"], a.settings["model"]) == ("OpenAI", "gpt-6-luna")
    assert "COLLEO_RISKY_AGY" not in a.brain_options()[1]


def test_a_key_saved_on_the_demo_turns_its_provider_on(tmp_path):
    port = Port(keys=())
    a, _ = make(tmp_path, port)
    port.saved = ("OPENAI_API_KEY",)
    port.found = [{"data": [{"id": "gpt-6-luna"}, {"id": "text-embedding-3"}, {"id": "old-chat"}]}]
    a.key_changed("OPENAI_API_KEY")
    assert (a.settings["provider"], a.settings["model"]) == ("OpenAI", "gpt-6-luna")
    assert [m["id"] for m in a.settings_view()["lists"]["OpenAI"]] == ["gpt-6-luna", "old-chat"]
    port.saved = ("OPENAI_API_KEY", "GROQ_API_KEY")
    a.key_changed("GROQ_API_KEY")
    assert a.settings["provider"] == "OpenAI"


def test_whoever_takes_over_a_chore_is_named_to_the_user(tmp_path):
    a, port = make(tmp_path, provider="OpenAI", model="gpt-6-luna")
    a.accounts = {"codex": IN, "claude": IN, "antigravity": OUT}
    assert [e["id"] for e in a.chores()[1]] == ["agent:claude", "ChatGPT plan"]
    a.do({"a": "chores", "ids": ["agent:claude", "main", "ChatGPT plan"]})
    env = a.brain_options()[1]
    assert env["COLLEO_CHORE_ORDER"] == "agent:claude:haiku,openai:gpt-6-luna,chatgpt:default"
    assert env["COLLEO_CLAUDE_CHORES"] == "1" and "COLLEO_RISKY_CLAUDE" not in env
    a.connect()
    assert port.hello()["also"] == ["anthropic:claude", "chatgpt:default"]
    a.do({"a": "risky", "id": "agent:claude", "on": True})
    env = a.brain_options()[1]
    assert env["COLLEO_RISKY_CLAUDE"] == "1" and env["COLLEO_CHORE_ORDER"].startswith("claude-plan:haiku,")
    a.do({"a": "chores", "ids": ["main"]})
    assert a.settings["riskyConnections"] == [] and "COLLEO_CHORE_ORDER" not in a.brain_options()[1]


def test_a_live_voice_of_another_company_begins_only_after_the_user_was_asked(tmp_path):
    port = Port(keys=("OPENAI_API_KEY", "GEMINI_API_KEY"))
    a, _ = make(tmp_path, port, provider="OpenAI", voiceSource="provider")
    a.connect()
    ready = {"event": "ready", "session": "s1", "stt": "openai:x"}
    a.handle(ready)
    a.do({"a": "voice"})
    assert not port.sent("live.start") and not port.mic
    assert port.hello()["also"] == ["gemini-live:gemini-live-1"]
    a.handle(ready)
    assert port.sent("live.start")[0]["provider"] == "gemini-live:gemini-live-1" and port.mic


def test_a_sign_in_that_works_turns_the_plan_on_and_one_that_does_not_says_why(tmp_path):
    a, port = make(tmp_path, provider="OpenAI")
    a.do({"a": "sign_in", "cli": "codex"})
    port.login.page("https://auth.openai.com/x")
    assert a.signing["codex"] == {"page": "https://auth.openai.com/x"}
    port.found = [{"codex": OUT}]
    port.login.done(1, False)
    assert a.signing["codex"] == {"failed": "Codex could not finish signing in (exit 1). Try again."}
    a.do({"a": "sign_in", "cli": "codex"})
    a.do({"a": "sign_in_cancel", "cli": "codex"})
    port.found = [{"codex": OUT}]
    port.login.done(143, False)
    assert a.signing["codex"] == {"failed": "Sign-in cancelled."}
    a.do({"a": "sign_in", "cli": "codex"})
    port.found = [{"codex": IN}]
    port.login.done(0, False)
    assert a.settings["provider"] == "ChatGPT plan" and not a.signing
    port.tools = ()
    a.do({"a": "sign_in", "cli": "antigravity"})
    assert "not installed" in a.signing["antigravity"]["failed"]


def test_a_tool_that_is_set_up_is_watched_until_it_is_signed_in(tmp_path):
    a, port = make(tmp_path, provider="OpenAI")
    port.found = [""]
    a.do({"a": "tool", "cli": "claude"})
    assert a.setting_up == "claude"
    port.found = [{"claude": OUT}]
    port.timers.pop().fn()
    assert a.setting_up == "claude" and not port.forward
    port.found = [{"claude": IN}]
    port.timers.pop().fn()
    assert a.setting_up is None and port.forward
    port.found = ["Terminal did not open. Open it once yourself, then try again."]
    a.do({"a": "tool", "cli": "claude"})
    assert a.setting_up is None and a.setup_problem.startswith("Terminal did not open")


@pytest.mark.parametrize("cli", ["claude", "codex", "antigravity"])
def test_a_set_up_that_ended_without_a_sign_in_is_no_longer_waited_for(tmp_path, cli):
    a, port = make(tmp_path, provider="OpenAI")
    port.folder = lambda: str(tmp_path)
    port.found = [""]
    a.do({"a": "tool", "cli": cli})
    port.found = [{cli: OUT}]
    port.timers.pop().fn()
    assert a.setting_up == cli
    (tmp_path / f"set-up-{app.plans.BINARY[cli]}.sh.ended").write_text("0")
    for answer in ("timed-out", OUT):
        port.found = [{cli: answer}]
        port.timers.pop().fn()
        assert a.setting_up == cli
    port.found = [{cli: OUT}]
    port.timers.pop().fn()
    assert a.setting_up is None and "signed in" in a.setup_problem and app.plans.TOOLS[cli] in a.setup_problem


def test_the_terminal_says_when_it_is_through_also_when_it_is_closed(tmp_path):
    p, bin_ = app.plans, tmp_path / ".local/bin"
    bin_.mkdir(parents=True)
    path = p._setup_file("antigravity", tmp_path)
    path.write_text(p.setup_script("antigravity"))
    env = {"HOME": str(tmp_path), "PATH": "/usr/bin:/bin", "TERM": "dumb"}
    for body, says in (("exit 0\n", "0"), ("exit 3\n", "1")):
        tool(bin_, "agy", body)
        Path(f"{path}.ended").unlink(missing_ok=True)
        subprocess.run(["bash", str(path)], env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=20)
        assert p.set_up_ended("antigravity", tmp_path) and Path(f"{path}.ended").read_text() == says
    Path(f"{path}.ended").unlink()
    here = tmp_path / "signing in"
    tool(bin_, "agy", f"touch '{here}'; exec sleep 30\n")
    run = subprocess.Popen(["bash", str(path)], env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, start_new_session=True,
        preexec_fn=lambda: signal.signal(signal.SIGHUP, signal.SIG_DFL),  # under nohup it is ignored
    )  # fmt: skip
    for _ in range(500):
        if here.exists():
            break
        time.sleep(0.02)
    assert not p.set_up_ended("antigravity", tmp_path)
    os.killpg(run.pid, signal.SIGHUP)  # the window is closed
    run.wait(20)
    assert Path(f"{path}.ended").read_text() == "1"


def tool(folder, name, body):
    path = folder / name
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(0o755)
    return str(path)


def test_a_sign_in_shows_only_the_makers_own_page(tmp_path):
    p = app.plans
    exe = tool(tmp_path, "codex", "echo https://evil.example/login; printf 'Go to https://auth.openai.com/oau'; sleep .1; echo 'th?x=1.'; exit 3\n")  # fmt: skip
    pages, ended, over = [], [], threading.Event()
    p.SignIn("codex", pages.append, lambda *how: (ended.append(how), over.set()), launch=(exe, {"PATH": "/bin:/usr/bin"}))  # fmt: skip
    assert over.wait(10)
    assert pages == ["https://auth.openai.com/oauth?x=1"] and ended == [(3, False)]
    for bad in ("http://auth.openai.com/", "https://auth.openai.com.evil.example/", "https://a@" + "auth.openai.com/", "https://auth.openai.com:8443/"):  # fmt: skip
        assert p.sign_in_page("codex", bad) is None, bad


def test_a_sign_in_that_takes_too_long_or_is_cancelled_stops_with_its_children(tmp_path):
    p, mark = app.plans, tmp_path / "pid"
    exe = tool(tmp_path, "agy", f"sleep 60 & echo $! > {mark}; wait\n")
    ended, over = [], threading.Event()
    done = lambda *how: (ended.append(how), over.set())  # noqa: E731
    p.SignIn("antigravity", None, done, limit=0.5, launch=(exe, {"PATH": "/bin:/usr/bin"}))
    assert over.wait(10) and ended[0][1] is True
    child = int(mark.read_text())
    for _ in range(50):
        if gone(child):
            break
        time.sleep(0.05)
    else:
        raise AssertionError("its child still runs")
    over.clear()
    run = p.SignIn("antigravity", None, done, launch=(exe, {"PATH": "/bin:/usr/bin"}))
    run.cancel()
    assert over.wait(10) and ended[1][1] is False


def test_the_accounts_come_from_the_tools_own_words(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".local/bin").mkdir(parents=True)
    tool(home / ".local/bin", "codex", 'test -z "$OPENAI_API_KEY" && echo "Logged in using ChatGPT"\n')
    tool(home / ".local/bin", "claude", "echo '{\"loggedIn\": false}'\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-not-for-codex")
    assert app.plans.accounts() == {"codex": IN, "claude": OUT, "antigravity": NONE}


def test_agy_signs_in_where_a_colleague_finds_it_and_its_browser_still_opens(tmp_path, monkeypatch):
    """Without the keyring agy writes a file of its own; the lock hides the session bus, not that file."""
    p, bin_, bus = app.plans, tmp_path / ".local/bin", "unix:path=/run/user/1/bus"
    bin_.mkdir(parents=True)
    says = tmp_path / "says"
    tool(bin_, "agy", f'echo "$DBUS_SESSION_BUS_ADDRESS $COLLEO_BUS $(command -v xdg-open)" >>{says}\n')
    wanted = f"unix:path=/dev/null {bus} {p.OPENER}/xdg-open"
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", bus)
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    assert p.accounts()["antigravity"] == IN
    assert says.read_text().split()[0] == "unix:path=/dev/null"
    says.unlink()
    over = threading.Event()
    p.sign_in("antigravity", None, lambda *_: over.set())
    assert over.wait(10) and says.read_text().strip() == wanted
    says.unlink()
    script = tmp_path / "set-up-agy.sh"
    script.write_text(p.setup_script("antigravity"))
    subprocess.run(["bash", str(script)], stdin=subprocess.DEVNULL, capture_output=True, timeout=20)
    assert says.read_text().strip() == wanted
    opener = (p.OPENER / "xdg-open").read_text().replace("exec /usr/bin/xdg-open", "echo")
    out = subprocess.run(["sh", "-c", opener + '\necho "$DBUS_SESSION_BUS_ADDRESS"', "sh", "https://x"], env={"COLLEO_BUS": bus, "DBUS_SESSION_BUS_ADDRESS": "no"}, capture_output=True, text=True)  # fmt: skip
    assert out.stdout.split() == ["https://x", bus] and os.access(p.OPENER / "xdg-open", os.X_OK)


def test_a_tool_in_a_folder_as_ubuntu_makes_it_is_found(tmp_path, monkeypatch):
    """Ubuntu's umask lets the user's own group write to a new folder, and nobody else is in that group."""
    import grp
    import pwd

    chatgpt = app.plans.brain_module("accounts").chatgpt
    me = SimpleNamespace(pw_name="mia", pw_gid=os.getgid())
    group = SimpleNamespace(gr_name="mia", gr_mem=[])
    monkeypatch.setattr(pwd, "getpwuid", lambda uid: me)
    monkeypatch.setattr(grp, "getgrgid", lambda gid: group)
    monkeypatch.setattr(chatgpt, "_TRUSTED_GIDS", set())
    folder = tmp_path / ".local/bin"
    folder.mkdir(parents=True)
    exe = tool(folder, "agy", "exit 0\n")
    folder.chmod(0o775)
    assert chatgpt.trusted_executable(exe) == exe
    group.gr_mem = ["mia", "theo"]  # another person could replace the program
    assert chatgpt.trusted_executable(exe) is None
    group.gr_mem, group.gr_name = [], "staff"
    assert chatgpt.trusted_executable(exe) is None
    group.gr_name = "mia"
    folder.chmod(0o777)
    assert chatgpt.trusted_executable(exe) is None


def test_a_key_goes_only_to_its_own_company_or_the_users_own_address():
    p, asked = app.plans, []

    def get(url, headers):
        asked.append((url, headers))
        return 200, b'{"data": []}'

    assert p.check_key("anthropic", "k", {}, get) == "valid"
    assert asked[-1][0] == "https://api.anthropic.com/v1/models" and asked[-1][1]["x-api-key"] == "k"
    assert p.check_key("openai", "k", {"COLLEO_OPENAI_BASE_URL": "http://10.0.0.2/v1"}, get) == "notVerified"
    assert p.models_of("openai", "k", {"COLLEO_OPENAI_BASE_URL": "http://10.0.0.2/v1"}, get) is None
    assert len(asked) == 1  # never in the clear
    p.check_key("openai", "k", {"COLLEO_OPENAI_BASE_URL": "http://127.0.0.1:9/v1/"}, get)
    assert asked[-1][0] == "http://127.0.0.1:9/v1/models"
    said = [p.verdict(c, False) for c in (200, 401, 400, 429, 500, None)]
    assert said == ["valid", "refused", "refused", "limited", "unreachable", "unreachable"]
    assert set(p.ROUTES) == {v for _, v, key, *_ in app.models.PROVIDERS if key}


def test_the_setup_script_is_a_whole_one(tmp_path):
    for cli in app.plans.TOOLS:
        path = tmp_path / f"{cli}.sh"
        path.write_text(app.plans.setup_script(cli))
        assert subprocess.run(["bash", "-n", str(path)]).returncode == 0
        assert app.plans.INSTALLERS[cli] in path.read_text()


def test_the_included_ai_is_there_while_the_account_has_it(tmp_path):
    a, port = connected(tmp_path, provider="OpenAI")
    told = []
    port.notify = lambda *x: told.append(x)

    def phone(left=None):
        ai = {} if left is None else {"ai": {"left": left, "next": 0}}
        a.phone = {"state": "on", "hosted": True, **ai}
        a.included_ai()

    phone(40)
    assert "Colleo AI" in [p["name"] for p in a.settings_view()["providers"]] and not told
    phone(18)
    phone(12)
    phone(0)
    assert [t[0] for t in told] == ["Included AI"] * 2 and told[1][1].startswith("This week's AI is used up.")
    phone(None)
    assert a.settings["colleoAI"]  # not connected: nothing is known
    a.phone = {"state": "off"}
    a.included_ai()
    assert not a.settings["colleoAI"]


# ---- the team


def a_project(ident="p1", state="running", asks=(), step="s1", **more):
    steps = [
        {"id": f"s{i}", "title": f"Step {i}", "who": "mia", "status": "todo", "note": "", "details": []} for i in (1, 2)
    ]
    who = [{"id": "mia", "state": "working", "doing": "", "step": step}]
    return {
        "project_id": ident, "title": ident, "summary": "", "folder": "", "state": state, "progress": 0.5, "at": 0,
        "colleagues": who, "steps": steps, "problems": [], "asks": list(asks), **more,
    }  # fmt: skip


def a_team(project=None, **more):
    people = [{"id": "mia", "name": "Mia", "engine": "claude"}, {"id": "theo", "name": "Theo", "engine": "codex"}]
    return {"colleagues": people, "engines": ["claude"], "projects": [], "project": project or a_project(), "posts": [], "board": [], **more}  # fmt: skip


ASK = {"id": "a1", "who": "mia", "prompt": "Which blue?", "options": ["Light", "Dark"], "kind": "question"}


def with_team(tmp_path, **more):
    a, port = connected(tmp_path, provider="OpenAI", mode="background")
    port.said, port.sounds, port.opened, port.notes = [], [], [], []
    port.colleague_voice = lambda *x: port.said.append(x)
    port.colleagues_quiet = lambda: port.said.append(None)
    port.colleagues_busy = lambda: False
    port.sound, port.idle = port.sounds.append, lambda: 0
    port.open_window, port.close_window = port.opened.append, lambda name: port.opened.append("-" + name)
    port.notify = lambda title, text, sound=False: port.notes.append((text, sound))
    port.hear = lambda pcm, done: done(port.heard)
    port.desk = lambda d: None
    port.desk_send = lambda *x: port.said.append(x)
    port.heard = "Mia use the light blue"
    brain(a, "team.updated", **a_team(**more))
    return a, port


def test_a_question_of_the_team_waits_in_the_island_and_goes_through_the_choice_menu(tmp_path):
    a, port = with_team(tmp_path, project=a_project(asks=[ASK]))
    assert a.team_view()["ask"] == "a1" and a.prompt is None
    a.do({"a": "team_answer", "id": "a1"})
    assert a.prompt["options"] == ["Light", "Dark"]
    port.time += 5
    a.do({"a": "reply", "id": "team:a1", "value": 2})
    sent = [d for d in port.sent("team.command") if d["action"] == "decide"]
    assert sent == [{"action": "decide", "id": "a1", "text": "Dark"}]


def test_a_question_put_aside_leaves_the_island_until_there_is_a_new_one(tmp_path):
    a, _ = with_team(tmp_path, project=a_project(asks=[ASK]))
    a.do({"a": "team_aside", "id": "a1"})
    assert a.team_view()["ask"] is None
    brain(a, "team.updated", **a_team(a_project(asks=[ASK, {**ASK, "id": "a2"}])))
    assert a.team_view()["ask"] == "a2"


def test_what_happened_is_told_once_and_heard_only_when_the_user_wants(tmp_path):
    a, port = with_team(tmp_path)
    assert a.team_view()["happened"][1] == []
    brain(a, "team.updated", **a_team(a_project(step="s2", asks=[ASK])))
    n, what = a.team_view()["happened"]
    assert what == [("asks", "p1", "mia"), ("moved", "p1", "mia")] and port.sounds == []
    a.change("dashboardSounds", True)
    brain(a, "team.updated", **a_team(a_project(state="ready")))
    assert a.team_view()["happened"] == [n + 1, [("finished", "p1", None)]] and port.sounds == ["finished"]


def test_words_for_the_user_float_and_can_be_answered(tmp_path):
    a, port = with_team(tmp_path)
    news = {"kind": "mention", "who": "mia", "project": "p1", "text": "Mia: is this right?"}
    a.handle({"event": "brain", "type": "team.news", "data": news})
    b = a.team_view()["bubbles"][0]
    assert b["text"] == "is this right?"
    a.do({"a": "bubble_reply", "id": b["id"], "text": "Yes"})
    assert port.sent("team.command")[-1] == {"action": "say", "text": "@Mia Yes", "project": "p1"}
    assert a.team_view()["bubbles"] == []


def test_the_walkie_talkie_needs_a_speech_model_and_sends_only_words(tmp_path):
    a, port = with_team(tmp_path)
    a.talk(True, "walkie")
    assert a.recording is None  # nothing listens without a model on this computer
    a.speech = {"whisper:small": "ready"}
    a.talk(True, "walkie")
    assert port.mic[-1][0] is True and a.team_audio(b"\1\0" * 24000)
    a.talk(False, "walkie")
    assert port.mic[-1][0] is False
    assert port.sent("team.command")[-1] == {"action": "walkie", "text": "Mia use the light blue"}
    assert a.team_view()["walkie"]["who"] == "mia"


def test_stop_ends_the_recording_and_the_voices_of_the_team(tmp_path):
    a, port = with_team(tmp_path)
    a.speech = {"whisper:small": "ready"}
    a.talk(True, "walkie")
    a.do({"a": "stop"})
    assert a.recording is None and a.walkie is None and port.said[-1] is None and port.mic[-1][0] is False


def test_a_colleagues_app_asks_with_their_name_and_gets_the_answer(tmp_path):
    a, port = with_team(tmp_path)
    brain(a, "team.desk", who="mia", app="gedit", open=True)
    a.desk_event("mia", {"event": "ready", "target_pid": 9})
    ask = {"confirm_id": "c1", "cmd_id": "1", "summary": "save the file", "countdown_s": 60}
    a.desk_event("mia", {"event": "brain", "type": "confirm.request", "data": ask})
    assert a.prompt["text"] == "Mia: save the file"
    a.do({"a": "stop"})
    assert ("mia", "confirm.reply", {"confirm_id": "c1", "approved": True}) not in port.said


def test_the_gate_cuts_speech_from_a_quiet_room():
    gate, loud, still = app.team.UtteranceGate(), b"\x00\x20" * 2400, b"\0\0" * 2400
    said = [gate.feed(x) for x in [still] * 5 + [loud] * 6 + [still] * 9]
    assert [x for x in said if x] and len([x for x in said if x]) == 1
    assert not any(gate.feed(x) for x in [loud] + [still] * 12)  # a knock is no word


def test_what_each_display_is_for():
    def d(key, name="", primary=False):
        return {"key": key, "name": name or key, "primary": primary}

    plan = app.screens.plan
    assert plan([d("a", primary=True)], {"a": "wall"}) == ({}, "a", set())
    roles, shared, reserved = plan([d("b"), d("a", primary=True)], {"a": "mine"})
    assert (roles, shared, reserved) == ({"a": "mine", "b": "none"}, "b", {"a"})
    assert plan([d("a", primary=True), d("b")], {"a": "mine", "b": "mine"})[1] == "a"  # agents need somewhere
    both = [d("a", primary=True), d("t", "iPad (Sidecar)")]
    assert plan(both, {})[0]["t"] == "control"
    assert app.screens.choose(both, {}, "t", "none") == {"t": "none"} and app.screens.choose(both, {"a": "wall"}, "a", "none") == {}  # fmt: skip


def test_each_colleague_has_a_voice_of_the_texts_language():
    v = app.voices
    all_ = [("Anna", "de"), ("Bob", "en-US"), ("Eve", "en-GB"), ("Ming", "cmn")]
    assert v.language_of("這個按鈕是藍色的", "en") == "zh" and v.language_of("The button is blue", "zh-Hant") == "en"
    assert v.language_of("Der Knopf ist blau", "en") == "de" and v.language_of("OK", "fr") == "fr"
    assert v.pick("en", "Eve", 0, all_)[0] == "Eve" and v.pick("en", "Anna", 1, all_)[0] == "Eve"
    assert v.pick("zh", None, 5, all_)[0] == "Ming" and v.pick("ja", None, 0, all_) is None


# ---- the windows


def pages():
    source = (APP / "shared.py").read_text()
    table = re.search(r"^PAGES = \{.*?^\}", source, re.MULTILINE | re.DOTALL)[0]
    return {
        page: re.findall(r'"([\w]+\.js)"', files) for page, files in re.findall(r'"(\w+)": \((.*?)\)', table, re.DOTALL)
    }


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
@pytest.mark.parametrize("page", sorted(pages()))
def test_the_scripts_of_a_page_fit_together(page, tmp_path):
    """They share one space of names: a name used twice would leave the page empty."""
    whole = tmp_path / "page.js"
    whole.write_text("\n".join((APP / "ui" / f).read_text() for f in pages()[page]))
    out = subprocess.run(["node", "--check", whole], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    # Node lets the later of two functions replace the first without a word.
    names = re.findall(r"^(?:async )?function\*? ?([\w$]+)", whole.read_text(), re.MULTILINE)
    assert len(names) == len(set(names)), sorted(n for n in set(names) if names.count(n) > 1)


@pytest.mark.parametrize("sheet", ["team.css", "setup.css"])
def test_no_page_restyles_a_shared_class_by_accident(sheet):
    """app.css is on every page, so the same bare class name in two sheets would mix two looks."""

    def bare(name):
        text = re.sub(r"/\*.*?\*/", "", (APP / "ui" / name).read_text(), flags=re.DOTALL)
        heads = [s.strip() for m in re.finditer(r"([^{}]+)\{", text) for s in m[1].split(",")]
        return {s for s in heads if re.fullmatch(r"\.[\w-]+", s)}

    assert not bare("app.css") & bare(sheet)


PYTHON = os.environ.get("COLLEO_PYTHON", "/usr/bin/python3")  # as in scripts/linux-app.sh
FRONT = """
import os, sys
sys.path.insert(0, sys.argv.pop(1))
import colleo_app as a
from gi.repository import GLib
answers = [[], [{"name": "gedit", "pid": 7, "active": True}]]
a.computer.apps = lambda: answers.pop(0) if answers else []
class Ui:
    last_pid, unseen, asking, fronts, app_names, front_waits = 0, False, 0, 0, {}, []
    active_window = lambda self: None
    changed = name_apps = lambda self: None
    find_front, who_is_in_front = a.Ui.find_front, a.Ui.who_is_in_front
ui, loop = Ui(), GLib.MainLoop()
if sys.argv[1:] == ["dialog"]:  # the desktop's own is in front for longer than Colleo asks without one
    ui.asking = os.getpid()
    GLib.timeout_add(3000, lambda: setattr(ui, "asking", 0))
ui.find_front(loop.quit)
GLib.timeout_add_seconds(10, loop.quit)
loop.run()
print("front", ui.last_pid, ui.unseen, len(answers))
"""
START = """
import os, sys
sys.path.insert(0, sys.argv.pop(1))
import colleo_app as a
from gi.repository import GLib
a.core.App.act_begin = lambda *_: None
a.Ui.start_client = lambda self: None
ui = a.Ui()
wrong = []
def open_all():
    ui.from_client(ui.client, PICTURE)  # with no window open
    ui.pip.view.page.call("picture", PICTURE)
    for name in ("settings", "history", "setup", "dashboard", "chat", "meeting"):
        ui.open_window(name)
    GLib.timeout_add(200, look)
    return False
PICTURE = {"event": "peek", "jpeg": "", "region": [0, 0, 80, 60], "window": [0, 0, 80, 60], "covered": []}
LIVE = "(() => { let text; try { const s = new Surface(() => {}); s.show({ app: 'x', state: 'Working' }); document.body.append(s.el); text = s.area.querySelector('.wait').hidden + ' ' + s.area.querySelector('.shot').hidden; } catch (e) { text = String(e); } post('live', { text }); })()"
def live(self, view, text):
    print("picture", text, flush=True)
    ui.windows["setup"].page.run_javascript(STEPS_, None, None)
a.Ui.ui_live = live
tries = [0]
def look():
    tries[0] += 1
    views = [ui.hud, ui.talk, ui.note, ui.preview, ui.canvas, ui.ripple.view, *ui.windows.values()]
    if not all(v.page.ready for v in views) and tries[0] < 100:
        return True
    print("ready", sum(v.page.ready for v in views), "of", len(views), flush=True)
    ui.pip.view.page.run_javascript(LIVE, None, None)
    GLib.timeout_add(8000, ui.finish)
    return False
def drawn(self, view, text):
    print("steps", text, flush=True)
    ui.finish()
a.Ui.ui_drawn = drawn
STEPS_ = '''(() => { const out = []; for (const x of STEPS) try { S.values.onboardingStep = x;
  out.push(x + ":" + (h("div", setup()).querySelectorAll("*").length > 9 ? "ok" : "empty")); }
  catch (e) { out.push(x + ":" + e); } post("drawn", { text: out.join(" ") }); })()'''
GLib.timeout_add(300, open_all)
GLib.timeout_add_seconds(40, lambda: os._exit(3))
ui.run(["colleo_app.py", "--background"])
"""


def can_start():
    need = "import gi\nfor n, v in (('Gtk','3.0'),('WebKit2','4.1'),('Soup','3.0'),('Secret','1'),('Atspi','2.0')): gi.require_version(n, v)"
    ok = shutil.which("xvfb-run") and shutil.which("dbus-run-session") and Path(PYTHON).exists()
    return bool(ok) and subprocess.run([PYTHON, "-I", "-c", need], capture_output=True).returncode == 0


@pytest.mark.skipif(not can_start(), reason="needs Xvfb, GTK and WebKitGTK of the system")
def test_the_app_starts_and_every_page_loads(tmp_path):
    env = {
        "PATH": os.environ["PATH"], "HOME": str(tmp_path), "LANG": "C.UTF-8", "COLLEO_APPRUN": "/bin/true", "COLLEO_BRAIN_SOURCE": str(ROOT / "src"),
        "COLLEO_UI_DEBUG": "1", "WEBKIT_DISABLE_SANDBOX_THIS_IS_DANGEROUS": "1", "NO_AT_BRIDGE": "1",
    }  # fmt: skip
    argv = ["dbus-run-session", "--", "xvfb-run", "-a", PYTHON, "-I", "-c", START, str(APP)]
    out = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=120)
    assert "ready 12 of 12" in out.stdout, out.stdout[-3000:] + out.stderr[-3000:]
    steps = " ".join(f"{s}:ok" for s in app.wizard.STEPS)
    assert f"steps {steps}" in out.stdout, "a page of the setup wizard is empty: " + out.stdout[-2000:]
    assert "picture true false" in out.stdout, "the live preview shows no picture: " + out.stdout[-2000:]
    broken = re.search(r"[A-Za-z]Error:|CONSOLE JS ERROR|Traceback", out.stdout + out.stderr)
    assert not broken, out.stdout[-3000:] + out.stderr[-3000:]


# ---- the safety check's model on this computer


def judged(answers, tags=None, seen=None):
    """A Judge whose Ollama gives these answers in turn."""
    answers = iter(answers)

    def ask(url, body=None, wait=1):
        if seen is not None:
            seen.append((url, body))
        if body is None:
            return {"models": tags or [{"name": "llama3.2:latest", "size": 2.0e9}]}
        kind = next(answers)
        if kind is None:
            raise TimeoutError
        return {"message": {"content": json.dumps({"kind": kind})}}

    j = app.judge.Judge({}, ask)
    j.look()
    return j


RIGHT = ["sends", "deletes", "pays", "ordinary", "ordinary"]


def test_the_judge_only_takes_a_model_that_stays_on_this_computer():
    tags = [
        {"name": "gpt-oss:120b-cloud", "size": 384.0},
        {"name": "far", "size": 2e9, "remote_host": "https://ollama.com:443"},
        {"name": "nomic-embed-text", "size": 2e9},
        {"name": "smollm:135m", "size": 9e7},
        {"name": "qwen3:14b", "size": 8.9e9},
        {"name": "llama3.2:3b", "size": 2e9},
    ]
    assert app.judge.fit(tags) == "llama3.2:3b"
    assert app.judge.fit(tags[:4]) is None
    seen = []
    assert judged([], tags, seen).model == "llama3.2:3b"
    assert seen[0][0] == "http://127.0.0.1:11434/api/tags"
    assert app.judge.address({"COLLEO_OLLAMA_BASE_URL": "http://10.0.0.5:11434/v1"}) is None


def test_the_judges_word_counts_only_once_it_has_shown_it_can():
    j = judged([*RIGHT, "deletes", None])
    assert j.judge("press #1", "x") is None  # not tried yet: the word rules decide
    j.warm()
    assert j.sure and j.judge("press #1", "x") == "deletes" and j.judge("press #1", "x") is None
    j = judged(["ordinary"])
    j.warm()
    assert j.sure is False and j.judge("press #1", "x") is None and "llama3.2" in j.missing[1]
    j = judged([None])
    j.warm()
    assert j.sure is None and not j.missing  # slow is not wrong


def test_the_brain_may_ask_the_judge_when_the_user_wants_to_be_asked(tmp_path):
    a, port = make(tmp_path)
    a.judge = judged([*RIGHT, "sends"])
    a.judge.warm()
    assert "judge" not in a.greeting()["capabilities"]  # Auto: nothing is put to the user
    a.settings.set("confirmRisky", True)
    assert "judge" in a.greeting()["capabilities"]
    assert [i["key"] for i in a.phone_settings() if i["group"] == "Safety"] == ["countdown", "smartSafety"]
    a.settings.set("smartSafety", False)
    assert "judge" not in a.greeting()["capabilities"]
    a.status = "connected"
    port.work = lambda fn, done: done(fn())
    a.brain_judge_request({"judge_id": "j1", "step": "press #1", "task": "x"})
    assert port.ops[-1]["kind"] == "judge.reply" and port.ops[-1]["data"] == {"judge_id": "j1", "kind": "sends"}


def test_a_phone_sees_the_same_settings_as_with_the_mac(tmp_path):
    a, _ = make(tmp_path)
    keys = [i["key"] for i in a.phone_settings()]
    assert keys == ["mode", "provider", "speed", "countdown", "planAutoAccept", "showPlanNote", "showIsland",
                    "showPreview", "dashboardMotion", "dashboardSounds", "drawingOn", "voiceOn", "memory"]  # fmt: skip
    a.brain_settings_set({"key": "dashboardMotion", "value": "calm"})
    a.brain_settings_set({"key": "confirmRisky", "value": False})
    assert a.settings["dashboardMotion"] == "calm"


# ---- a phone at the mouse and keyboard


def test_the_pill_names_the_phone_and_ends_it(tmp_path):
    a, port = connected(tmp_path)
    a.handle({"event": "hands", "name": "iPhone"})
    assert a.hands == "iPhone"
    a.do({"a": "hands_stop"})
    assert port.ops[-1] == {"op": "stop_hands"}
    a.handle({"event": "hands", "name": None})
    assert a.hands is None


def test_a_desktop_that_asks_for_the_pointer_asks_when_the_user_allows_phones(tmp_path):
    a, port = connected(tmp_path)
    on = {"state": "on", "screen": True, "control": True, "devices": []}
    assert a.greeting()["hands"] is False
    port.asks_for_pointer = lambda: True
    a.brain_team_phone(on)
    assert a.greeting()["hands"] is True and a.status == "connecting"
    a.status = "connected"
    a.brain_team_phone(on)
    assert a.status == "connected", "once is enough"
    a.brain_team_phone({"state": "off", "control": False})
    assert a.settings["phoneControl"], "not known yet: what was stays"


# ---- what it says when something goes wrong


def test_an_error_has_a_short_line_and_the_next_step():
    error = app.notices.error
    short, full = error("provider", "Provider error: 401 unauthorized from the service at the other end")
    assert (short, full[-38:]) == ("The model refused the key", "Re-enter the key in Settings > Models.")
    assert error("stuck", "x" * 50)[0] == "Stuck on the same step, so I stopped"
    assert error("timeout", "It took longer than 300 seconds, so the task was stopped")[1].endswith("stopped")
    assert error("provider", "Wait a minute, " + "the quota is used up for this key")[1].count("Wait a minute") == 1
    assert (
        app.notices.fit("one two three four five six seven eight nine ten")
        == "one two three four five six seven eight…"
    )


def test_a_lost_connection_says_which_try_it_is_and_when_it_gives_up(tmp_path):
    a, port = connected(tmp_path)
    for n in range(1, 6):
        a.handle({"event": "closed", "error": "gone"})
        assert f"(try {n} of 5)" in a.answer and a.label == "Lost the brain. Reconnecting"
        port.timers[-1].fn()
        a.status = "connected"  # as far as the next loss goes
    a.handle({"event": "closed", "error": "gone"})
    assert "after 5 tries (gone)" in a.answer and a.label == "Can't reach the brain"


def test_live_says_which_setting_keeps_it_off(tmp_path):
    a, port = connected(tmp_path, voiceSource="provider", voiceLocal=True)
    a.act_voice()
    assert not a.live and not port.mic and "turn off Voice stays on this computer" in a.answer


def test_a_microphone_that_gives_nothing_is_named_and_closed(tmp_path):
    a, port = connected(tmp_path, voiceSource="provider")
    a.live = True
    a.silent(2.5)
    assert a.live and a.doing == "No microphone audio"
    a.silent(12)
    assert not a.live and port.mic[-1] == (False, "live") and a.label == "Microphone stopped: Live is off"
    a.start_call()
    a.silent(2.5)
    assert port.mic[-1] == (True, "live") and a.live, "a call opens it again first"


def test_a_step_says_what_it_did():
    words = app.core.step_words
    assert words("react 20s when object 1 2 30 40 press space every 300") == (
        "Played by itself for up to {0} s", "20"
    )  # fmt: skip
    assert words("drag 1 2 3 4 5 6 smooth")[0] == "Drew a stroke" and words("drag 1 2 3 4")[0] == "Dragged"
    assert words('circle 5 5 20 "Save"') == ('Circled "{0}"', "Save") and words("step 2 40 50") == (
        "Showed step {0}",
        "2",
    )


def test_sentences_put_together_are_translated_whole_or_not_at_all(tmp_path):
    (tmp_path / "xx.json").write_text(
        json.dumps({"One.": "Eins.", "You have {0} left.": "Noch {0} da.", "Key": "Schl\u00fcssel"}), encoding="utf-8"
    )
    w = app.words.Words("xx", (tmp_path,))
    assert w("One. You have 3 left.") == "Eins. Noch 3 da."
    assert w("One. Nobody knows this.") == "One. Nobody knows this."
    assert w("Key: One.") == "Schl\u00fcssel: Eins." and w("Key \u00b7 580 MB") == "Schl\u00fcssel \u00b7 580 MB"


# ---- what is shared


def test_the_sharing_line_says_what_goes_to_whom_and_when():
    say, w = app.disclosure.indicator, app.words.Words()
    assert say(False, "", [], True, False, w) == "Your screen, voice and app text stay on this computer"
    assert say(False, "", ["OpenAI", "Google"], False, False, w).startswith(
        "Shared with OpenAI and Google when you ask"
    )
    assert say(True, "Notes", ["OpenAI"], True, True, w) == (
        "Private: sending only Notes to OpenAI; your voice stays on this computer"
    )
    assert "pick an app" in say(True, "", ["OpenAI"], True, True, w)


def test_one_app_can_be_chosen_before_anything_is_agreed_to(tmp_path):
    a, port = make(tmp_path, provider="OpenAI")
    a.act_ask("hello")
    a.handle({"event": "consent", "recipients": ["OpenAI"], "question": "Send?"})
    a.change("captureMode", "app")
    hellos = len([o for o in port.ops if o.get("op") == "hello"])
    assert a.agreeing and a.status == "off", "it waits for the app"
    a.change("privateApp", "gedit")
    assert len([o for o in port.ops if o.get("op") == "hello"]) == hellos + 1
    a.handle({"event": "consent", "recipients": ["OpenAI"], "question": "Send?"})
    a.do({"a": "agree", "ok": True})
    assert port.ops[-1] == {"op": "consent", "ok": True} and not a.agreeing


def test_a_report_holds_no_key_and_no_request():
    log = """brain listening on 127.0.0.1:1
hello sk-secret
task 3 done: Wrote to mum about the party
task 4 stopped: Task stopped: he said "no"
ERROR typed "my password" with sk-secret in /srv/me/x
Traceback (most recent call last):
  File "/srv/me/a.py", line 1
ValueError: 'private words'
"""
    text = app.report.make([("App", "1")], None, "", [("brain.log", log)], ["sk-secret"], "/srv/me")
    for hidden in ("sk-secret", "mum", "password", "private words", "/srv/me", "he said"):
        assert hidden not in text
    assert "task 3 done\n" in text and "task 4 stopped: Task stopped\n" in text
    assert '  File "~/a.py", line 1' in text and "7 lines kept, 1 left out" in text


# ---- updates


OFFER = {
    "status": "available", "version": "0.5.0", "tag": "v0.5.0", "notes_url": "https://github.com/x",
    "asset": {"name": "a.deb", "size": 5000000, "sha256": "a" * 64},
}  # fmt: skip


class Desk:
    """updates.Updates' port: `picks` are the buttons the user presses."""

    def __init__(self, *picks):
        self.picks, self.asked, self.left, self.working = list(picks), [], 0, False
        self.words = lambda text: text
        self.changed = lambda: None
        self.open = self.asked.append
        self.soon = lambda fn, *args: fn(*args)
        self.work = lambda fn, done: done(fn())

    def ask(self, title, text, buttons, safe):
        self.asked.append(title)
        return self.picks.pop(0) if self.picks else None

    def busy(self):
        return self.working

    def leave(self):
        self.left += 1


def updater(tmp_path, desk, answers, current="0.4.1"):
    said = tmp_path / "said"
    said.mkdir()
    for name, d in answers.items():
        (said / name).write_text(json.dumps(d))
    tool = tmp_path / "tool"
    tool.write_text(f"#!/bin/sh\ncat {said}/$2\n")
    tool.chmod(0o755)
    u = app.updates.Updates(lambda: str(tool), desk, current, tmp_path / "u", "/nowhere", tmp_path / "previous.deb")
    u.done = []
    u.root = lambda *argv: u.done.append(argv) or ""
    return u


def test_an_update_asks_twice_and_never_starts_during_a_task(tmp_path):
    deb = tmp_path / "a.deb"
    deb.write_bytes(b"x")
    answers = {"check": OFFER, "download": {**OFFER, "status": "downloaded", "path": str(deb)}}
    desk = Desk(0, 0)
    desk.working = True
    u = updater(tmp_path, desk, answers)
    u.step()
    assert u.phase == "ready" and not u.done and desk.asked[-1] == app.updates.STOP_FIRST
    desk.working, desk.picks = False, [0]
    u.step()
    assert u.done == [("install", str(deb), "a" * 64, "0.5.0")] and desk.left == 1 and not deb.exists()


def test_an_older_or_odd_answer_is_refused():
    parse = app.updates.parse
    assert parse("noise", "0.4.1")["error"] == app.updates.UNREADABLE
    assert "not be newer" in parse(json.dumps({**OFFER, "version": "0.4.1", "tag": "v0.4.1"}), "0.4.1")["error"]
    assert parse(json.dumps({**OFFER, "tag": "v9.9.9"}), "0.4.1")["status"] == "error"
    assert parse("note\n" + json.dumps(OFFER), "0.4.1")["version"] == "0.5.0"


def test_two_failed_starts_after_an_update_offer_the_version_before(tmp_path):
    desk = Desk(0)
    u = updater(tmp_path, desk, {}, "0.5.0")
    u.previous.write_bytes(b"x")
    u.brain(False)
    assert u.back_to is None, "no update put this version here"
    u.save({"from": "0.4.1", "to": "0.5.0", "failed": 0, "well": False})
    u.brain(False)
    assert u.back_to is None and not desk.asked
    u.brain(False)
    assert desk.asked == ["Go back to Colleo 0.4.1?"] and u.done == [("back",)] and desk.left == 1
    u.save({"from": "0.4.1", "to": "0.5.0", "failed": 0, "well": False})
    u.brain(True)
    u.brain(False)
    u.brain(False)
    assert u.back_to is None, "it has worked"


def test_what_the_client_cannot_begin_with_is_said_in_plain_words(tmp_path):
    said = {
        "--private gedit: 2 running instances; pick one with --private pid:N (5, 6)": "More than one gedit is open.",
        "--private gedit: no app with a window or accessibility tree has that name": "gedit is not open.",
        "the user cancelled the portal dialog": "Colleo sees nothing until",
        "the portal started no stream": "Nothing was picked to share.",
        "background mode needs a way to stop the agent (Esc twice on X11)": "This desktop gives Colleo no shortcut",
        "pipewire: timed out waiting for the first frame": "The desktop did not share the screen.",
        "something new": "something new",
    }
    for i, (why, plain) in enumerate(said.items()):
        (tmp_path / str(i)).mkdir()
        ui, _ = make(tmp_path / str(i), captureMode="app", privateApp="gedit")
        ui.lost(why, again=False)
        assert ui.answer.startswith(plain) and "--private" not in ui.answer, ui.answer


def test_a_desktop_that_takes_a_stop_shortcut_is_said_where_to_add_it(tmp_path):
    ui, port = make(tmp_path)
    port.can_add_stop_key = lambda: True
    ui.lost("background mode needs a way to stop the agent (a bound stop shortcut on Wayland)", again=False)
    assert "press Allow next to Stop shortcut" in ui.answer and "X11" not in ui.answer


def test_of_two_copies_of_the_shared_app_the_one_the_user_is_in(tmp_path):
    ui, _ = make(tmp_path, captureMode="app", privateApp="gedit")
    ui.front = ("gedit", 7)
    assert ui.private == "pid:7"
    ui.front = ("firefox", 8)
    assert ui.private == "gedit"


def test_a_wayland_desktop_says_which_keys_stop_colleo():
    d = app.desktop
    assert d.described("按下 <Shift><Control>Escape") == "Ctrl + Shift + Esc"
    assert d.described("Press <Control>space") == "Ctrl + Space"
    assert d.described("Meta+Esc") == "Meta+Esc" and d.described("") == ""


def test_the_desktops_own_dialogs_are_explained_while_they_wait(tmp_path):
    for i, (settings, words) in enumerate(
        [
            ({"mode": "guide"}, "choose what to share"),
            ({"mode": "drive", "driveConsent": True}, "Allow Remote Interaction"),
            ({"mode": "guide", "captureMode": "app", "privateApp": "gedit"}, "the window of gedit"),
        ]
    ):
        (tmp_path / str(i)).mkdir()
        ui, port = make(tmp_path / str(i), provider="Local", **settings)
        ui.hello = {"mode": settings["mode"]}
        ui.status = "connecting"
        ui.desk_asks({})
        assert not ui.desk_waits, "that session is gone"
        ui.desk_asks(ui.hello)
        assert words in ui.note and ui.work != "Connecting…"
        assert ui.desk_open and words in ui.desk_card and "Alt+Tab" in ui.desk_card
        ui.act_dismiss()
        assert ui.desk_open and not ui.desk_card, "closed by the user, while the dialog still waits"
        ui.on_ready({"event": "ready"})
        assert not ui.note and not ui.desk_open


def test_a_problem_from_the_try_before_leaves_the_desktops_dialog_free(tmp_path):
    ui, port = make(tmp_path, provider="Local")
    ui.show_problem("Colleo saw nothing.")
    ui.hello, ui.status = {"mode": "guide"}, "connecting"
    ui.desk_asks(ui.hello)
    assert not ui.answer and not ui.problem and not ui.dialogue


def test_a_colleagues_share_dialog_is_explained_too(tmp_path):
    ui, port = make(tmp_path, provider="Local", mode="background")
    port.asks_for_pointer = lambda: True
    ui.brain_team_desk({"who": "c1", "app": "Notes", "open": True})
    ui.desk_wants("c1", ui.desks["c1"])
    assert ui.desk_open and "the window of Notes" in ui.desk_card
    ui.desk_event("c1", {"event": "ready", "target_pid": 7})
    assert not ui.desk_open


def test_the_desktops_shortcut_question_is_not_an_app_of_the_users(tmp_path):
    for pid, exe in (
        ("1", "gnome-control-center-global-shortcuts-provider"),
        ("2", "gnome-control-center"),
        ("3", "gedit"),
    ):
        (tmp_path / pid).mkdir()
        (tmp_path / pid / "comm").write_text(exe[:15] + "\n")
        (tmp_path / pid / "cmdline").write_bytes(f"/usr/libexec/{exe}\0--x\0".encode())
    names = [app.computer.process_name(p, tmp_path) for p in ("1", "2", "3")]
    assert [n.startswith(app.computer.DESKTOP) for n in names] == [True, False, False]


# ---- the pages the helpers have open


class View:
    def __init__(self, size=None):
        self.shown, self.at, self.size, self.typing, self.calls = False, None, size, False, []
        self.page = SimpleNamespace(call=lambda *a: self.calls.append(a))
        self.window = SimpleNamespace(get_accept_focus=lambda: self.typing)

    def move(self, x, y):
        self.at = self.place = x, y

    def resize(self, w, h):
        self.size = w, h

    def show(self, on=True):
        self.shown = on

    def leave_keyboard(self):
        self.typing = False


def staged(tmp_path, **status):
    a, port = connected(tmp_path)
    area = SimpleNamespace(x=0, y=30, width=1600, height=970)
    ui = SimpleNamespace(app=a, settings=a.settings, windows={}, pip=SimpleNamespace(agent=None), back=0, given=0)
    status = {"use": "own", "core": "chromium", "window": False} | status
    ui.browser = SimpleNamespace(view=lambda: status, know=lambda: None, show=lambda url: ui.opened.append(url))
    ui.opened, ui.floats = [], {}
    ui.float = lambda _page, part, size, *_: ui.floats.setdefault(part, View(tuple(size)))
    ui.teamwork = SimpleNamespace(shared=lambda: SimpleNamespace(get_workarea=lambda: area))
    ui.focus_back = lambda: setattr(ui, "back", ui.back + 1)
    ui.changed = ui.over = lambda: None
    stage = ui.stage = app.browser_stage.BrowserStage(ui)
    port.browsed = lambda d: stage.arrived(d) if d else stage.lost()
    return ui, stage, a, port


def page(a, **more):
    brain(a, "browser.view", **{"url": "https://www.shop.example/x", "title": "Shop", "jpeg": "AA=="} | more)


def test_a_page_in_the_background_shows_small_until_the_user_hides_it(tmp_path):
    ui, stage, a, port = staged(tmp_path)
    page(a)
    small = ui.floats["browsing"]
    assert small.shown and stage.state()["pages"]["colleo"]["host"] == "shop.example"
    assert small.at == (1600 - 300 - 18 - 36, 1000 - 236 - 18 - 36)
    assert small.calls[-1] == ("pictured", "colleo", "AA==")
    stage.close_small()
    page(a)
    assert not small.shown
    # Over: the next piece of work shows its page again.
    port.timers[-1].fn()
    assert stage.pages == {} and not stage.dismissed
    page(a)
    assert small.shown


@pytest.mark.parametrize("why", ["setting", "window", "looking"])
def test_no_small_picture_when_it_would_say_nothing_new(tmp_path, why):
    ui, stage, a, _ = staged(tmp_path, window=why == "window")
    if why == "setting":
        a.settings.set("showPreview", False)
    if why == "looking":
        stage.looking["a window"] = {"mia"}
    page(a)
    assert "browsing" not in ui.floats


def test_a_helper_who_needs_the_user_brings_the_page_and_done_sends_it_back(tmp_path):
    ui, stage, a, port = staged(tmp_path)
    page(a, who="mia", asks="Sign in", place="stage")
    large = ui.floats["browsed"]
    assert large.shown and stage.open == "mia" and large.size == (1160 + 72, 821 + 72)
    assert stage.edge() == (1600 + 1160) / 2
    # The page is kept while somebody waits for the user.
    port.timers[-1].fn()
    assert "mia" in stage.pages
    large.typing = True
    stage.watch(large, ["mia"])
    stage.done("mia")
    assert [(d["kind"], d["who"]) for d in port.sent("browser.input")] == [
        ("show", "mia"),
        ("done", "mia"),
        ("hide", "mia"),
    ]
    assert not large.shown and ui.back == 1 and stage.pages["mia"]["asks"] is None


def test_what_the_user_does_goes_only_to_a_page_they_look_at(tmp_path):
    ui, stage, a, port = staged(tmp_path)
    page(a)
    view = View()
    stage.used(view, "colleo", "down", x=0.5, y=0.5)
    assert port.sent("browser.input") == []
    stage.watch(view, ["colleo", "nobody"])
    stage.used(view, "colleo", "down", x=0.5, y=0.5, clicks=2, right=False, mods=["shift", "evil"], more="x")
    stage.used(view, "colleo", "text", text="a" * 30_000)
    stage.used(view, "colleo", "open", text="https://elsewhere.example")
    show, down, text = port.sent("browser.input")
    assert show == {"kind": "show"}
    assert down == {"kind": "down", "x": 0.5, "y": 0.5, "clicks": 2, "mods": ["shift"]}
    assert len(text["text"]) == 20_000
    stage.gone(view)
    assert port.sent("browser.input")[-1] == {"kind": "hide"}


def test_live_pictures_only_change_the_picture(tmp_path):
    ui, stage, a, _ = staged(tmp_path)
    page(a, live=True)
    assert "browsing" not in ui.floats and stage.latest is None


def test_with_webkit_the_user_gets_a_real_window(tmp_path):
    ui, stage, a, _ = staged(tmp_path, core="webkit")
    page(a)
    stage.present("colleo")
    assert ui.opened == ["https://www.shop.example/x"] and stage.open is None


def test_the_pages_go_with_the_session(tmp_path):
    ui, stage, a, port = staged(tmp_path)
    page(a, asks="Sign in", place="stage")
    a.drop_session()
    assert stage.pages == {} and stage.open is None and not ui.floats["browsed"].shown
    assert not any(t.on for t in port.timers if t.seconds == app.browser_stage.STAYS_FOR)


@pytest.mark.skipif(not can_start(), reason="needs Xvfb, GTK and WebKitGTK of the system")
@pytest.mark.parametrize("before", [[], ["dialog"]])
def test_the_app_the_user_was_in_before_colleo_is_known_from_the_start(tmp_path, before):
    """Wayland tells nothing by itself: Background would not begin, and say that no app is open."""
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "LANG": "C.UTF-8", "NO_AT_BRIDGE": "1"}
    argv = ["xvfb-run", "-a", PYTHON, "-I", "-c", FRONT, str(APP), *before]
    out = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=60)
    assert "front 7 False 0" in out.stdout, out.stdout[-2000:] + out.stderr[-2000:]


@pytest.mark.skipif(not can_start(), reason="needs Xvfb, GTK and WebKitGTK of the system")
def test_the_browser_of_the_own_screen_knows_an_address_from_words(tmp_path):
    code = (
        "import sys; sys.argv=['x']; sys.path.insert(0, %r); import own_browser as b; from pathlib import Path\n"
        "print(b.address('example.com/a'), b.address('localhost:8000'), b.address('http://x.y'))\n"
        "print(b.address('cats and dogs'), b.address('cats'))\n"
        "d = Path(%r); (d / 'a.txt').write_text('1'); print(b.free(d, '../../a.txt').name, b.free(d, 'b.txt').name)"
    ) % (str(APP), str(tmp_path))
    r = subprocess.run([PYTHON, "-c", code], capture_output=True, text=True, timeout=30)
    assert r.stdout.split("\n")[:3] == [
        "https://example.com/a http://localhost:8000 http://x.y",
        "https://duckduckgo.com/?q=cats+and+dogs https://duckduckgo.com/?q=cats",
        "a (1).txt b.txt",
    ], r.stderr
