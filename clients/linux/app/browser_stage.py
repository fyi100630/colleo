"""The pages the helpers have open in the background (BrowserStage.swift): a
small picture in the corner, and on the stage the live page itself, which the
user can use. Pictures come only while somebody looks at them."""

from urllib.parse import urlsplit

import preview

EDGE = preview.EDGE
SMALL = (300, 236)
STAYS_FOR = 20  # seconds a page without news stays
KINDS = ("down", "up", "drag", "move", "scroll", "text", "key")
MAX_TEXT = 20_000


def host(url):
    try:
        name = urlsplit(url).hostname or ""
    except ValueError:
        name = ""
    return name.removeprefix("www.")


def stage_size(place, area):
    """The large window: (width, height) without its shadow."""
    if place == "ardia":  # the page is in the user's own window now; this only says so
        return 420, 330
    w = min(1160, area.width * 0.8)
    return int(w), int(min(w * 0.625 + 96, area.height * 0.86))


class BrowserStage:
    def __init__(self, ui):
        self.ui = ui
        self.pages = {}  # by colleague; "colleo" is Colleo itself
        self.latest = None  # whose page the small window shows
        self.open = None  # whose page the large one shows
        self.dismissed = False  # closed by the user: stays away until this work is over
        self.small = self.large = None
        self.ends = {}
        self.looking = {}  # a view -> whose live page it shows

    # ---- what the pages show

    def state(self):
        shown = ("title", "host", "asks", "place")
        return {
            "pages": {who: {k: p[k] for k in shown} for who, p in self.pages.items()}, "latest": self.latest,
            "open": self.open, "own": self.ui.browser.view()["use"] == "own",
        }  # fmt: skip

    def name(self, who):
        return "Colleo" if who == "colleo" else self.ui.app.name_of(who)

    def arrived(self, d):
        who = d.get("who") or "colleo"
        self.ui.browser.know()  # whose browser it is decides what the user can do here
        self.pages[who] = {
            "url": d["url"], "title": d["title"], "host": host(d["url"]), "asks": d.get("asks"),
            "place": d.get("place"), "jpeg": d["jpeg"],
        }  # fmt: skip
        self.lasts(who)
        for view in self.views(who):
            view.page.call("pictured", who, d["jpeg"])
        if d.get("live"):
            return
        self.latest = who
        if d.get("place"):
            self.hide_small()
            if d["place"] == "stage" and d.get("who") and self.dashboard_shows(who):
                self.ui.app.on_stage, self.ui.app.tab = who, "Stage"
            else:
                self.present(who)
        elif not d.get("asks"):
            self.show_small()

    def views(self, who):
        """Every window that shows this page now."""
        out = {view for view, all_ in self.looking.items() if who in all_}
        if self.small and self.small.shown and self.latest == who:
            out.add(self.small)
        return out

    def dashboard_shows(self, who):
        app, view = self.ui.app, self.ui.windows.get("dashboard")
        here = view and view.window.get_visible() and view.window.is_active()
        return bool(here and not app.home and any(d["id"] == who for d in (app.project or {}).get("colleagues", ())))

    def lasts(self, who):
        """A page without news leaves after a while, unless somebody needs it."""
        if old := self.ends.pop(who, None):
            old.cancel()

        def over():
            self.ends.pop(who, None)
            p = self.pages.get(who)
            if not p:
                return
            if p["asks"] or any(who in all_ for all_ in self.looking.values()):
                return self.lasts(who)
            del self.pages[who]
            if self.latest == who:
                self.latest, self.dismissed = None, False
                self.hide_small()
            self.ui.changed()

        self.ends[who] = self.ui.app.port.later(STAYS_FOR, over)

    def lost(self):
        """The session is over, and its pages with it."""
        for timer in self.ends.values():
            timer.cancel()
        self.ends, self.pages, self.latest, self.dismissed = {}, {}, None, False
        self.hide_small()
        self.close()

    # ---- looking and helping

    def watch(self, view, who):
        """The live pages this window shows now."""
        before = self.watched()
        self.looking[view] = {w for w in who if w in self.pages}
        if not self.looking[view]:
            del self.looking[view]
        self.say_watched(before)
        for w in self.looking.get(view, ()):
            view.page.call("pictured", w, self.pages[w]["jpeg"])

    def gone(self, view):
        before = self.watched()
        self.looking.pop(view, None)
        self.say_watched(before)

    def watched(self):
        return set().union(*self.looking.values())

    def say_watched(self, before):
        now = self.watched()
        for who in now - before:
            self.hand("show", who)
        for who in before - now:
            self.hand("hide", who)

    def hand(self, kind, who, **more):
        if who != "colleo":
            more["who"] = who
        self.ui.app.send("browser.input", kind=kind, **more)

    def used(self, view, who, kind, **m):
        """What the user does on the live page goes to the page."""
        if kind not in KINDS or who not in self.looking.get(view, ()):
            return
        more = {k: float(m[k]) for k in ("x", "y", "dx", "dy") if isinstance(m.get(k), (int, float))}
        if isinstance(m.get("clicks"), int):
            more["clicks"] = m["clicks"]
        if m.get("right") is True:
            more["right"] = True
        if isinstance(m.get("text"), str):
            more["text"] = m["text"][:MAX_TEXT]
        if mods := [x for x in m.get("mods") or () if x in ("alt", "control", "command", "shift")]:
            more["mods"] = mods
        self.hand(kind, who, **more)

    def done(self, who):
        """The helper goes on."""
        self.hand("done", who)
        if p := self.pages.get(who):
            p["asks"] = p["place"] = None
        if self.open == who:
            self.close()

    # ---- the small picture

    def show_small(self):
        ui = self.ui
        busy = self.dismissed or self.open or self.looking
        if busy or not ui.settings["showPreview"] or ui.browser.view()["window"]:
            return
        if self.small is None:
            size = [n + 2 * EDGE for n in SMALL]
            self.small = ui.float("team", "browsing", size, True)
        if not self.small.shown:
            a = ui.teamwork.shared().get_workarea()
            above = preview.SMALL[1] + 12 if ui.app.mode == "background" and ui.pip.agent else 0
            self.small.move(a.x + a.width - SMALL[0] - 18 - EDGE, a.y + a.height - SMALL[1] - 18 - above - EDGE)
            self.small.show()
        self.small.page.call("pictured", self.latest, self.pages[self.latest]["jpeg"])

    def hide_small(self):
        if self.small:
            self.small.leave_keyboard()
            self.small.show(False)

    def close_small(self):
        self.dismissed = True
        self.hide_small()

    # ---- the stage

    def present(self, who):
        """The same page, large. It stays in the browser it is in, so nothing of it is lost."""
        p = self.pages.get(who)
        if not p:
            return
        self.hide_small()
        if self.ui.browser.view()["core"] == "webkit" and not p["place"]:  # a real window instead; the task waits
            if who == "colleo" and self.ui.app.current:
                self.ui.app.do({"a": "pause"})
            return self.ui.browser.show(p["url"])
        self.open = who
        a = self.ui.teamwork.shared().get_workarea()
        w, h = stage_size(p["place"], a)
        if self.large is None:
            self.large = self.ui.float("team", "browsed", (w + 2 * EDGE, h + 2 * EDGE), True)
        else:
            self.large.show(False)
        self.large.resize(w + 2 * EDGE, h + 2 * EDGE)
        self.width, corner = w, p["place"] == "ardia"
        x = a.x + a.width - w - 18 if corner else a.x + (a.width - w) / 2
        y = a.y + a.height - h - 18 if corner else a.y + (a.height - h) / 2
        self.large.move(x - EDGE, y - EDGE)
        self.large.show()
        self.ui.over()
        self.large.page.call("pictured", who, p["jpeg"])

    def close(self):
        if not self.open:
            return
        self.open = None
        typed = self.large.window.get_accept_focus()
        self.large.leave_keyboard()
        self.large.show(False)
        self.gone(self.large)
        if typed:
            self.ui.focus_back()

    def edge(self):
        """Where the large window ends on the right."""
        return self.large.place[0] + EDGE + self.width if self.open else 0

    def floats(self):
        return [v for v in (self.small, self.large) if v]

    def update(self, state):
        for view in self.floats():
            self.ui.give(view, state)  # also a hidden one: it stops asking for live pictures
