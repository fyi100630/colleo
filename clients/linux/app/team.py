"""The colleagues in the app (TeamModel.swift).

The brain owns the team and its work. This holds what is on screen, the
microphone for meetings and the walkie-talkie, the voices, and the sessions of
the apps colleagues work in. `Teaming` is a part of `core.App`.
"""

import array
import math
import re

DESK_ASKS_ONE = (
    "Your desktop asks first: choose the window of {0} and press Share. If it asks about shortcuts, press Add."
)
# GNOME lets no app put this dialog before the one the user is in.
DESK_BEHIND = "It may be behind your windows: click the notification at the top, or press Alt+Tab."

FEELS = ("calm", "lively", "showy")
TABS = ("Plan", "Board", "Stage")
UNDER_WAY = ("running", "paused", "ready")
NOT_THERE = "Colleo is not connected yet. Try again in a moment."
BUBBLE_S = 12
NEWS_S = 4
AWAY_S = 180
RATE = 24000
LONGEST = RATE * 2 * 60  # a minute held on the walkie-talkie


class UtteranceGate:
    """Cuts a running microphone into utterances by loudness, for meetings (UtteranceGate.swift).

    The room's own noise sets the threshold. Audio is 24 kHz mono PCM16.
    """

    PAUSE, SHORTEST, LONGEST = 0.8, 0.3, 30.0

    def __init__(self):
        self.noise = 0.006
        self.reset()

    def reset(self):
        self.speaking = False
        self.before, self.said = b"", b""
        self.loud = self.quiet = 0.0

    @staticmethod
    def level(pcm):
        samples = array.array("h", pcm[: len(pcm) & ~1])
        return math.sqrt(sum(s * s for s in samples) / len(samples)) / 32768 if samples else 0.0

    def feed(self, pcm):
        """The next piece; an utterance when one just ended, else None."""
        level, seconds = self.level(pcm), len(pcm) / 2 / RATE
        loud = level > max(0.012, self.noise * 3)
        if not self.speaking:
            self.before = (self.before + pcm)[-int(RATE * 0.35) * 2 :]
            if not loud:
                self.noise = min(0.05, self.noise * 0.95 + level * 0.05)
                return None
            self.speaking, self.said, self.before = True, self.before, b""
            self.loud, self.quiet = seconds, 0.0
            return None
        self.said += pcm
        if loud:
            self.loud += seconds
            self.quiet = 0.0
        else:
            self.quiet += seconds
        if self.quiet < self.PAUSE and len(self.said) / 2 / RATE < self.LONGEST:
            return None
        out, enough = self.said, self.loud >= self.SHORTEST
        self.reset()
        return out if enough else None


def under_way(team):
    """Every project under way, the shown one first."""
    if not team:
        return []
    all_ = [team["project"]] if team.get("project") else []
    return [p for p in all_ + team["others"] if p["state"] in UNDER_WAY or p["asks"]]


def stands(p):
    """Where everyone stands: {who: step}, on the step they work on or wait at (PlanTrack.stands)."""
    out, steps = {}, p["steps"]
    for d in p["colleagues"]:
        if d["state"] == "idle":
            continue
        tests = (
            lambda s, d=d: s["id"] == d.get("step"),
            lambda s, d=d: s["who"] == d["id"] and s["status"] == "working",
            lambda s, d=d: s["who"] == d["id"] and s["status"] != "done",
        )
        i = next((i for t in tests for i, s in enumerate(steps) if t(s)), None)
        if i is not None and i not in out.values():
            out[d["id"]] = i
    return out


def happened(old, new):
    """What happened between two states, worth a jump or a sound: (kind, project, who)."""
    if not old or not new:
        return []
    out = []
    was = {p["project_id"]: p for p in under_way(old)}
    for p in under_way(new):
        ident = p["project_id"]
        o = was.get(ident)
        if o is None:
            continue
        if p["state"] == "ready":
            out += [] if o["state"] == "ready" else [("finished", ident, None)]
            continue
        known, before = {a["id"] for a in o["asks"]}, stands(o)
        out += [("asks", ident, a["who"]) for a in p["asks"] if a["id"] not in known]
        out += [("moved", ident, who) for who, step in stands(p).items() if who in before and before[who] != step]
    return out


class ScreenYes:
    """The front-screen permissions the user gave in this app (ScreenYes.swift).

    The brain reports who is on the screen; only what is noted here lets it use
    the real pointer while Colleo is set to work in the background."""

    def __init__(self, settings):
        self.settings, self.once, self.last = settings, set(), None

    def note(self, action, m, asks):
        """Reads a command the user is sending; anything else changes nothing."""
        always = set(self.settings["screenAlways"])
        if action == "decide":
            a = next((a for a in asks if a["id"] == m.get("id") and a.get("kind") == "screen"), None)
            if a and m.get("text") in a["options"]:
                i = a["options"].index(m["text"])
                if i < len(a["options"]) - 1:  # the last option is always no
                    self.once.add(a["who"])
                if i == 1:
                    always.add(a["who"])
        c = m.get("colleague") or {}
        if action == "colleague.save" and c.get("id") and c.get("screen"):
            if c["screen"] == "allow":
                always.add(c["id"])
            else:
                always.discard(c["id"])
                self.once.discard(c["id"])
        if action == "colleague.remove":
            always.discard(m.get("id"))
            self.once.discard(m.get("id"))
        if always != set(self.settings["screenAlways"]):
            self.settings.set("screenAlways", sorted(always))

    def screen(self, who):
        """Who is on the screen: a single yes ends when that colleague leaves it."""
        if self.last and self.last != who:
            self.once.discard(self.last)
        self.last = who

    def allows(self, who):
        return bool(who) and (who in self.once or who in self.settings["screenAlways"])


class Teaming:
    """The team's part of the app: needs `self.port`, `self.settings`, `self.words`."""

    def init_team(self):
        self.team = None  # the brain's team.updated
        self.team_problem = ""
        self.home, self.creating, self.editing, self.tab, self.on_stage = True, False, False, "Plan", None
        self.arriving = None  # asked for, and not yet sent by the brain: (project, tab)
        self.island_news, self.news_queue, self.news_timer = None, [], None
        self.put_aside = set()
        self.screen_yes, self.front_said = ScreenYes(self.settings), None
        self.bubbles, self.bubble_count, self.held = [], 0, set()
        self.walkie, self.walkie_timer = None, None
        self.recording = None  # what the walkie-talkie heard while its keys are down
        self.speaking, self.caption = None, ""
        self.team_muted, self.hearing, self.meeting_mic = False, False, False
        self.gate = UtteranceGate()
        self.desks = {}  # who -> the app they work in, and how that goes
        self.was_away, self.away_timer = False, None
        self.seen_posts, self.seen_pins = {}, {}
        self.chat_in_front = False
        self.happenings = [0, []]  # a number for each batch, so a page plays it once

    # ---- what there is

    @property
    def project(self):
        return (self.team or {}).get("project")

    @property
    def colleagues(self):
        return (self.team or {}).get("colleagues") or []

    @property
    def projects_on(self):
        return under_way(self.team) if self.team else []

    def colleague(self, who):
        return next((c for c in self.colleagues if c.get("id") == who), None)

    def name_of(self, who):
        c = self.colleague(who)
        return (
            c["name"]
            if c
            else self.words({"you": "You", "everyone": "Everyone", "coordinator": "Coordinator"}.get(who, "Colleo"))
        )

    @property
    def pending_ask(self):
        """The question the island holds: the oldest one not put aside."""
        return next((a for p in self.projects_on for a in p["asks"] if a["id"] not in self.put_aside), None)

    @property
    def followed(self):
        """The project the island and the note follow: with a question or news, else the shown one, else any."""
        on, ask = self.projects_on, self.pending_ask
        if ask:
            return next(p for p in on if ask in p["asks"])
        key = (self.island_news or {}).get("project")
        return next((p for p in on if p["project_id"] == key), on[0] if on else None)

    def mood(self, who):
        if self.speaking == who:
            return "talking"
        on = self.projects_on
        states = [d["state"] for p in on for d in p["colleagues"] if d["id"] == who]
        if "stuck" in states or any(a["who"] == who for p in on for a in p["asks"]):
            return "stuck"
        return "thinking" if "working" in states else "calm"

    ENGINES = (("claude", "claude"), ("agy", "antigravity"), ("codex", "codex"))

    @property
    def engines(self):
        """The coding tools on this computer: what the brain found, else what the app did."""
        found = (self.team or {}).get("engines")
        return found if found is not None else self.ready_engines

    @property
    def ready_engines(self):
        """Of those, the ones that are signed in as well."""
        return [name for name, cli in self.ENGINES if self.accounts.get(cli) == "signed-in"]

    # ---- several projects

    def show_project(self, key, tab="Plan"):
        """A project's page; looking never starts or stops work."""
        self.arriving = None
        if key and key != (self.project or {}).get("project_id"):
            # Its page opens once it is here, so the page never shows another project first.
            if self.team_command("open", id=key):
                self.arriving = (key, tab)
        if self.arriving is None:
            self.turn_to(tab)
        self.port.open_window("dashboard")

    def turn_to(self, tab):
        self.tab, self.creating, self.editing, self.home, self.on_stage = tab, False, False, False, None

    def act_team_show(self, id=None, tab="Plan"):  # noqa: A002 - the page's own name
        self.show_project(id, tab if tab in TABS else "Plan")

    def act_team_page(self, **m):
        """Home, the form, a tab, or what the stage shows."""
        if m.get("tab") in TABS:
            self.tab = m["tab"]
        for key in ("home", "creating", "editing"):
            if isinstance(m.get(key), bool):
                setattr(self, key, m[key])
        if "stage" in m:
            self.on_stage = m["stage"]

    def act_team_chat(self, id=None):  # noqa: A002
        """The chat has its own window, so it can stay open next to anything."""
        if id and id != (self.project or {}).get("project_id"):
            self.team_command("open", id=id)
        self.port.open_window("chat")

    def act_team_news(self):
        """A click on the news in the island."""
        n = self.island_news
        if n:
            self.show_project(n.get("project"), "Stage" if n["kind"] == "present" else "Plan")

    def unread(self, entries, seen):
        last = seen.get((self.project or {}).get("project_id"))
        return 0 if last is None else sum(1 for e in entries if e["who"] != "you" and e["id"] > last)

    def act_team_saw(self, what):
        p, t = self.project, self.team
        if not p:
            return
        if what == "chat" and t["posts"]:
            self.seen_posts[p["project_id"]] = t["posts"][-1]["id"]
        elif what == "board":
            self.seen_pins[p["project_id"]] = t["board"][0]["id"] if t["board"] else 0

    def act_board_order(self, project, order):
        """How the user arranged a project's board, by the pins' numbers."""
        self.change("boardOrder", {**self.settings["boardOrder"], project: [int(n) for n in order]})

    def act_team_hire(self, colleague):
        """A new colleague: at once when the brain is there, else as soon as it is."""
        c = {
            k: str(v)
            for k, v in colleague.items()
            if k in ("name", "role", "engine", "model", "color", "voice", "screen") and v
        }
        if self.team is not None and self.status == "connected":
            self.team_command("colleague.save", colleague=c)
        else:
            self.settings.set("teamDrafts", [*self.settings["teamDrafts"], c])

    def act_team(self, action, **more):
        self.team_command(action, **{k: v for k, v in more.items() if v is not None})

    def team_command(self, action, **more):
        """True when it went to the brain."""
        self.team_problem = ""
        if self.status != "connected":
            if action not in self.QUIET:
                self.team_problem = NOT_THERE
                self.connect()
            return False
        asks = [a for p in under_way(self.team) for a in p["asks"]]
        self.screen_yes.note(action, more, asks)
        self.say_front()
        # The answer gives a colleague the screen now, not "later" or "no": it
        # should happen, also after an earlier Stop.
        lets = action == "decide" and any(
            a["id"] == more.get("id") and a.get("kind") == "screen" and more.get("text") in a["options"][:2]
            for a in asks
        )
        self.send("team.command", go=lets, action=action, **more)
        return True

    def say_front(self, always=False):
        """The session may lend the real pointer only while this holds."""
        on = self.screen_yes.allows((self.team or {}).get("screen"))
        if always or on != self.front_said:
            self.front_said = on
            self.port.send({"op": "front", "on": on})

    QUIET = ("memory", "away", "phone.show", "phone.local", "memory.list")

    # ---- from the brain

    def brain_team_updated(self, d):
        before, self.team = self.team, d
        self.screen_yes.screen(d.get("screen"))
        self.say_front()
        d.setdefault("others", [])
        d.setdefault("board", [])
        p = d.get("project")
        if self.arriving and p and p["project_id"] == self.arriving[0]:
            tab, self.arriving = self.arriving[1], None
            self.turn_to(tab)
        what = happened(before, d)
        if what:
            self.happenings = [self.happenings[0] + 1, what]
            if self.settings["dashboardSounds"]:
                kinds = {k for k, *_ in what}
                if kinds & {"finished", "asks"}:
                    self.port.sound("finished" if "finished" in kinds else "asks")
        if p and p["project_id"] not in self.seen_posts:  # what was there before is not new
            self.seen_posts[p["project_id"]] = d["posts"][-1]["id"] if d["posts"] else 0
            self.seen_pins[p["project_id"]] = d["board"][0]["id"] if d["board"] else 0
        if drafts := self.settings["teamDrafts"]:
            self.settings.set("teamDrafts", [])
            known = {c["name"].lower() for c in d["colleagues"]}
            for c in drafts:
                if c["name"].lower() not in known:
                    self.team_command("colleague.save", colleague=c)
        live = {a["id"] for p in self.projects_on for a in p["asks"]}
        self.put_aside &= live
        # Answered elsewhere, or no longer needed: the menu goes.
        for q in [self.prompt, *self.prompts]:
            if q and q["id"].startswith("team:") and q["id"][5:] not in live:
                self.withdraw(q["id"])
        if d.get("meeting") and not (before or {}).get("meeting"):
            self.caption = ""
            self.port.open_window("meeting")
            self.start_meeting_mic()
        elif (d.get("meeting") or {}).get("state") != "live":
            self.stop_meeting_mic()
        if not d.get("meeting"):
            self.port.close_window("meeting")
        self.watch_away(bool(self.projects_on))

    def brain_team_news(self, d):
        """The island first, a notification when nobody would see it."""
        away = self.port.idle() > AWAY_S
        if away or not self.settings["showIsland"]:
            title = {"ask": "Your team needs you", "error": "A problem in your project"}.get(d["kind"], "Your team")
            self.port.notify(self.words(title), self.words(d["text"]), d["kind"] in ("ask", "ready"))
        if d["kind"] == "ask":
            return  # the question itself stays in the island
        if d["kind"] == "mention":  # a message, not news: a bubble, unless the chat is in front of them
            if not (self.chat_in_front and d.get("project") == (self.project or {}).get("project_id")):
                self.bubble(d)
            return
        self.news_queue.append(d)
        if self.island_news is None:
            self.next_news()

    def next_news(self):
        if self.news_timer:
            self.news_timer.cancel()
        self.island_news = self.news_queue.pop(0) if self.news_queue else None
        if self.island_news:
            self.news_timer = self.port.later(NEWS_S, self.next_news)
        self.port.changed()

    def brain_team_voice(self, d):
        ids = [c.get("id") for c in self.colleagues]
        seat = ids.index(d["who"]) if d["who"] in ids else 0
        self.port.colleague_voice(d["text"], d["who"], (self.colleague(d["who"]) or {}).get("voice", ""), seat)
        if d["kind"] == "walkie":
            self.show_walkie(d["who"], d["text"], False, max(5, len(d["text"]) / 13))

    def on_speaking(self, who, text):
        """The voices say who speaks now; nobody when they are silent."""
        self.speaking = who
        if who:
            self.caption = text
        self.port.changed()

    def team_lost(self):
        for who in list(self.desks):
            self.port.desk({"who": who, "app": "", "open": False})
        self.desks = {}
        self.stop_meeting_mic()
        self.recording = None
        self.port.colleagues_quiet()

    # ---- bubbles: words of a colleague for the user, floating until read or answered

    def bubble(self, d):
        own = self.name_of(d["who"]) + ": "
        self.bubble_count += 1
        b = {"id": self.bubble_count, "who": d["who"], "text": d["text"].removeprefix(own), "project": d.get("project")}
        self.bubbles = [*self.bubbles, b][-3:]
        self.fade(b["id"])

    def fade(self, ident):
        def over():
            if ident in self.held:  # the pointer or an answer is on it
                self.fade(ident)
            else:
                self.act_bubble_close(ident)
                self.port.changed()

        if any(b["id"] == ident for b in self.bubbles):
            self.port.later(BUBBLE_S, over)

    def act_bubble_hold(self, id, on):  # noqa: A002
        self.held.add(id) if on else self.held.discard(id)

    def act_bubble_close(self, id):  # noqa: A002
        self.held.discard(id)
        self.bubbles = [b for b in self.bubbles if b["id"] != id]

    def act_bubble_reply(self, id, text):  # noqa: A002
        b = next((b for b in self.bubbles if b["id"] == id), None)
        if b and text.strip():
            more = {"project": b["project"]} if b["project"] else {}
            if self.team_command("say", text=f"@{self.name_of(b['who'])} {text.strip()}", **more):
                self.act_bubble_close(id)

    # ---- away

    def watch_away(self, on):
        if not on:
            if self.away_timer:
                self.away_timer.cancel()
            self.away_timer, self.was_away = None, False
        elif self.away_timer is None:
            self.away_timer = self.port.later(20, self.check_away)

    def check_away(self):
        away = self.port.idle() > AWAY_S
        if away and not self.was_away:
            self.team_command("away")
        self.was_away = away
        self.away_timer = self.port.later(20, self.check_away)

    # ---- questions in the big choice menu

    def act_team_answer(self, id):  # noqa: A002
        a = next((a for p in self.projects_on for a in p["asks"] if a["id"] == id), None)
        if a is None:
            return

        def said(words):
            if words:
                self.team_command("decide", id=id, text=words)
            else:
                self.put_aside.add(id)

        self.put("team:" + id, a["prompt"], a["options"], 600, said)

    def act_team_decide(self, id, text):  # noqa: A002
        self.team_command("decide", id=id, text=text)

    def act_team_aside(self, id):  # noqa: A002
        self.put_aside.add(id)

    def put(self, ident, text, options, seconds, answer):
        """A question that is not Colleo's own: it comes after Colleo's."""
        if any(q and q["id"] == ident for q in [self.prompt, *self.prompts]):
            return
        if len(options) >= 2:
            self.ask_user("decision", ident, text, seconds, options=options, answer=answer)
        else:
            self.ask_user("clarify", ident, text, seconds, answer=answer)

    # ---- one session per app a colleague works in

    def brain_team_desk(self, d):
        old = self.desks.get(d["who"])
        if old and d["open"] and old["app"].casefold() == d["app"].casefold():
            return
        if old:
            del self.desks[d["who"]]
        if d["open"] and self.mode != "background":
            return
        self.port.desk(d)
        if d["open"]:
            self.desks[d["who"]] = {
                "app": d["app"], "pid": None, "paused": False, "handsOn": False, "hidden": False, "cursor": None, "waits": False,
            }  # fmt: skip
            if self.port.asks_for_pointer():
                self.port.later(1.5, lambda desk=self.desks[d["who"]]: self.desk_wants(d["who"], desk))

    def desk_wants(self, who, d):
        """The desktop asks for that app's window too, and says so behind the app the user is in."""
        if self.desks.get(who) is d and d["pid"] is None:
            d["waits"] = True
            asks = self.words(DESK_ASKS_ONE, d["app"])
            self.desk_card = f"{self.name_of(who)}: {asks} {self.words(DESK_BEHIND)}"
            self.port.changed()

    def desk_event(self, who, e):
        """From the client of that colleague's app."""
        d = self.desks.get(who)
        if d is None:
            return
        kind, data = e.get("event"), e.get("data") or {}
        if kind == "ready":
            d["pid"], d["waits"] = e.get("target_pid"), False
        elif kind == "closed":
            del self.desks[who]
        elif kind == "line" and (at := e.get("point")):
            d["cursor"] = at
        elif kind == "brain" and e["type"] == "run.state":
            d["paused"] = data["paused"]
        elif kind == "brain" and e["type"] == "computer.safety.started" and data.get("global"):
            d["cursor"] = data["global"]
        elif kind == "brain" and e["type"] == "request.closed":
            for q in [self.prompt, *self.prompts]:
                if q and q["id"] == f"desk:{who}:{data['id']}":
                    self.withdraw(q["id"])
        elif kind == "brain" and e["type"] in ("confirm.request", "decision.request", "clarify.request"):
            self.desk_question(who, e["type"].split(".")[0], data)
        self.port.changed()

    def desk_question(self, who, what, d):
        """What a colleague's app asks goes through the same menu, with their name."""
        ident = d[f"{what}_id"]
        options = {"confirm": [self.words("Yes"), self.words("No")], "decision": d.get("options", [])[:4]}.get(what, [])

        def said(answer):
            data = {f"{what}_id": ident}
            if what == "confirm":
                data["approved"] = answer == options[0]
            elif what == "decision":
                data.update(choice=options.index(answer) + 1 if answer in options else None, label=answer)
            else:
                data["text"] = answer
            self.port.desk_send(who, f"{what}.reply", data)

        text = d.get("summary") or d.get("prompt") or ""
        self.put(f"desk:{who}:{ident}", f"{self.name_of(who)}: {text}", options, d["countdown_s"], said)

    def act_desk(self, who, what):
        """Pause, resume, take over, hand back or hide a colleague's window."""
        d = self.desks.get(who)
        if d is None:
            return
        if what == "pause":
            self.port.desk_send(who, "task.resume" if d["paused"] else "task.pause", {})
        elif what == "take":
            d["handsOn"] = not d["handsOn"]
            self.port.desk_send(who, "task.pause" if d["handsOn"] else "task.resume", {})
            if d["handsOn"] and d["pid"]:
                self.port.bring_forward(d["pid"])
        elif what == "hide":
            d["hidden"] = True

    # ---- walkie-talkie: hold, speak, let go

    def show_walkie(self, who, text, mine, seconds=None):
        if self.walkie_timer:
            self.walkie_timer.cancel()
            self.walkie_timer = None
        self.walkie = {"who": who, "text": text, "mine": mine}
        if seconds:

            def over():
                self.walkie = self.walkie_timer = None
                self.port.changed()

            self.walkie_timer = self.port.later(seconds, over)

    @property
    def cannot_hear(self):
        """Why no speech can be turned into text on this computer; "" when it can."""
        return "" if self.speech_here else "Pick a speech model in Settings, Voice, to talk to your team."

    @property
    def speech_here(self):
        """The speech model on this computer that is ready: the chosen one first."""
        ready = [k for k, state in self.speech.items() if state == "ready"]
        chosen = self.settings["speechModel"]
        return chosen if chosen in ready else ready[0] if ready else ""

    def start_walkie(self):
        if self.recording is not None or self.listening or self.live or self.meeting_mic:
            return
        if self.status != "connected":
            self.connect()
            self.set_state("error", "Colleo is starting. Try again in a moment.")
            return
        if not self.project:
            self.show_problem("There is no project yet. Give your team some work first, then talk to them here.")
            return
        if self.cannot_hear:
            self.show_problem(self.cannot_hear)
            return
        self.port.colleagues_quiet()
        self.port.quiet()
        self.recording = b""
        self.port.microphone(True, "walkie")
        self.show_walkie(None, self.words("Say a name, then your message"), True)

    def stop_walkie(self):
        if self.recording is None:
            return
        pcm, self.recording = self.recording, None
        self.port.microphone(False, "walkie")
        if len(pcm) <= RATE // 2:  # a tap, not words
            self.walkie = None
            return

        def heard(text):
            if not text:
                self.show_walkie(None, self.words("I could not hear that"), True, 3)
            else:
                self.show_walkie(self.spoken_to(text), text, True, 20)
                self.team_command("walkie", text=text)
            self.port.changed()

        self.port.hear(pcm, heard)

    def spoken_to(self, text):
        first = [w.lower() for w in re.findall(r"[^\W\d_]+(?:-[^\W\d_]+)*", text)[:2]]
        return next((c["id"] for c in self.colleagues if c["name"].lower() in first), None)

    # ---- the microphone: True when a piece of sound was the team's

    def team_audio(self, pcm):
        if self.recording is not None:
            if len(self.recording) < LONGEST:
                self.recording += pcm
            return True
        if not self.meeting_mic:
            return False
        # Their own voices from the loudspeaker are not the user's words.
        meeting = (self.team or {}).get("meeting") or {}
        if self.team_muted or self.port.colleagues_busy() or meeting.get("speaking"):
            self.gate.reset()
            self.hear_change(False)
            return True
        said = self.gate.feed(pcm)
        self.hear_change(self.gate.speaking)
        if said:
            self.port.hear(said, lambda text: text and self.act_meeting_say(text))
        return True

    def hear_change(self, on):
        if self.hearing != on:
            self.hearing = on
            self.port.changed()

    # ---- meeting: the microphone stays open while nobody else speaks

    def start_meeting_mic(self):
        if self.meeting_mic:
            return
        if self.live:
            self.end_live()
        if self.cannot_hear:
            self.team_problem = self.cannot_hear
            return  # it can still be typed
        self.gate.reset()
        self.team_muted = False
        self.meeting_mic = True
        self.port.microphone(True, "meeting")

    def stop_meeting_mic(self):
        if self.meeting_mic:
            self.meeting_mic = self.hearing = False
            self.port.microphone(False, "meeting")

    def act_meeting_say(self, text):
        if text.strip():
            self.caption = f"{self.words('You')}: {text.strip()}"
            self.team_command("meeting.say", text=text.strip())
            self.port.changed()

    def act_meeting_mute(self):
        self.team_muted = not self.team_muted

    def act_hear_colleague(self, name, voice="", seat=0):
        """A voice to try, before that colleague is there."""
        self.port.colleague_voice(self.words("Hi, I am {0}. Good to meet you.", name), name, voice, int(seat))

    # ---- what the pages show

    def team_view(self):
        t, p, w = self.team, self.project, self.words
        people = [c.get("id") for c in self.colleagues]
        ask, follow = self.pending_ask, self.followed
        why = self.team_problem
        return {
            "status": self.status, "team": t, "unavailable": self.ready.get("team") is False, "home": self.home,
            "creating": self.creating, "editing": self.editing, "tab": self.tab, "onStage": self.on_stage,
            "followed": follow and follow["project_id"], "ask": ask and ask["id"], "news": self.island_news,
            "aside": sorted(self.put_aside), "moods": {i: self.mood(i) for i in people},
            "engines": self.engines, "ready": self.ready_engines, "accounts": self.accounts, "drafts": self.settings["teamDrafts"],
            "newPosts": self.unread(t["posts"], self.seen_posts) if t and p else 0,
            "newPins": self.unread(t["board"], self.seen_pins) if t and p else 0,
            "bubbles": self.bubbles, "walkie": self.walkie, "speaking": self.speaking, "caption": self.caption,
            "muted": self.team_muted, "hearing": self.hearing, "listens": self.meeting_mic, "problem": w(why) if why else "",
            "feel": self.settings["dashboardMotion"], "island": self.settings["showIsland"], "order": self.settings["boardOrder"],
            "happened": self.happenings, "desks": self.desks, "talks": self.settings["walkie"],
        }  # fmt: skip
