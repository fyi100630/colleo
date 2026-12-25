"""The live preview while Colleo works in a window behind the user's own:
small in the corner, larger on a click, with Take over and Hand back
(PiPWindow.swift)."""

EDGE = 36  # around the card, for its shadow
SMALL = (300, 220)


def wanted(on, mode, working, hands_on, dismissed, agent, front):
    """Whether the preview belongs on the screen."""
    if not (on and mode == "background" and working and agent) or dismissed:
        return False
    # The user can see that window already, unless they took it over: then
    # Hand back must stay in reach.
    return hands_on or agent != front


def size(expanded, ratio, area):
    """The card's; `area` is the screen without its panels."""
    if not expanded:
        return SMALL
    ratio = ratio or 0.66
    w = min(area.width * 0.62, (area.height * 0.72 - 44) / ratio)
    return round(max(480, w)), round(max(320, w * ratio + 44))


class Preview:
    def __init__(self, ui, floating):
        self.ui, self.view = ui, floating
        self.expanded = False
        self.ratio = None  # of the window in the picture
        self.agent = None
        self.asked = None  # what the client was last told
        self.drag = None
        self.seen = False  # a picture of Colleo's own screen came in this task

    @property
    def shown(self):
        return self.view.shown

    def picture(self, e):
        w = e["window"]
        if not self.seen:
            self.seen = True
            self.update()
        self.ratio = w[3] / max(1, w[2])
        if self.view.shown:
            self.view.page.call("picture", e)
            if self.expanded and size(True, self.ratio, self.ui.work) != self.card:
                self.place()

    card = SMALL

    def update(self):
        app, ui = self.ui.app, self.ui
        bound = "own screen" if app.own_screen and app.status == "connected" else app.bound_pid
        if app.current and bound:
            self.agent = bound
        elif not app.current:
            self.agent = ui.agent_cursor = None
            self.seen = False
        show = wanted(
            ui.settings["showPreview"], app.mode, bool(app.current), app.hands_on, app.preview_dismissed,
            self.agent, 0 if ui.unseen else ui.last_pid,
        )  # fmt: skip
        asks = show  # its own screen is empty at first, and then there is nothing to show
        show = show and (self.seen or not app.own_screen)
        if show and not self.view.shown:
            self.place()
        if not show:
            self.expanded = False
            self.view.leave_keyboard()
        self.view.show(show)
        # The wall shows Colleo's own work as well.
        wall, large = ui.teamwork.films("colleo")
        ask = {"op": "preview", "on": asks or wall, "large": self.expanded or large}
        if app.status != "connected":
            self.asked = None
        elif ask != self.asked:
            self.asked = ask
            ui.send(ask)

    def state(self, v):
        task = self.ui.app.current
        steps = (task or {}).get("steps") or [{}]
        paused = v["run"]["paused"]
        return {
            "app": self.ui.say("Colleo's own screen") if self.ui.app.own_screen else v["bound"] or "Colleo",
            "own": self.ui.app.own_screen,
            "state": "Your turn" if self.ui.app.hands_on else "Paused" if paused else "Working",
            "paused": paused, "handsOn": self.ui.app.hands_on, "expanded": self.expanded,
            "intent": self.ui.say(steps[-1].get("text", ""), steps[-1].get("detail", "")), "cursor": self.ui.agent_cursor,
        }  # fmt: skip

    def place(self):
        a = self.ui.work
        w, h = self.card = size(self.expanded, self.ratio, a)
        x, y = a.x + a.width - 18, a.y + a.height - 18  # its lower right
        if at := self.ui.settings["pipOrigin"]:
            x, y = at
        if self.expanded:
            left, top = a.x + (a.width - w) / 2, a.y + (a.height - h) / 2
        else:
            left, top = x - w, y - h
        left = min(max(left, a.x), a.x + a.width - w)
        top = min(max(top, a.y), a.y + a.height - h)
        self.view.resize(w + 2 * EDGE, h + 2 * EDGE)
        self.view.move(left - EDGE, top - EDGE)

    def toggle(self):
        self.expanded = not self.expanded
        self.place()

    def start_drag(self, at):
        """The window follows the pointer while its button is down."""
        self.drag = (at[0] - self.view.place[0], at[1] - self.view.place[1])

    def dragged(self):
        """Called again and again; False when it is let go."""
        down = self.ui.button_down()  # first: the last of the way comes with the release
        x, y = self.ui.pointer()
        self.view.move(x - self.drag[0], y - self.drag[1])
        if down:
            return True
        if not self.expanded:
            left, top = self.view.place
            self.ui.settings.set("pipOrigin", [left + EDGE + self.card[0], top + EDGE + self.card[1]])
        self.drag = None
        self.place()
        return False
