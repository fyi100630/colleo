"""The main loop, the shell with the windows (shell/main.js), and the windows
as the app sees them. What the Ubuntu app has from GTK."""

import heapq
import itertools
import json
import queue
import sys
import threading
import time
import traceback
from collections import namedtuple

import shared

Rect = namedtuple("Rect", "x y width height")
MARGIN = 48  # around a framed window, for the shadow its page draws


class Loop:
    """One thread runs everything the app does; others hand it work with `soon`."""

    def __init__(self):
        self.jobs, self.timers, self.quiet = queue.Queue(), [], []
        self.over, self.count, self.live = False, itertools.count(1), {}

    def soon(self, fn, *args):
        self.jobs.put((fn, args))

    def when_idle(self, fn):
        """After everything that is happening now. Main thread only."""
        self.quiet.append(fn)

    def every(self, ms, fn):
        """`fn` again and again, until it says no. Its number, for `drop`."""
        n = next(self.count)
        self.live[n] = (max(1, ms) / 1000, fn)
        heapq.heappush(self.timers, (time.monotonic() + self.live[n][0], n))
        return n

    def drop(self, n):
        self.live.pop(n, None)

    def _do(self, fn, *args):
        try:
            return fn(*args)
        except Exception:  # noqa: BLE001 - one bad moment must not end the app
            traceback.print_exc()
            return None

    def turn(self):
        """Wait for the next thing, and do it."""
        while self.timers and self.timers[0][1] not in self.live:
            heapq.heappop(self.timers)
        now = time.monotonic()
        if self.timers and self.timers[0][0] <= now:
            _, n = heapq.heappop(self.timers)
            wait, fn = self.live[n]
            if self._do(fn) and n in self.live:
                heapq.heappush(self.timers, (time.monotonic() + wait, n))
            else:
                self.live.pop(n, None)
        wait = 0 if self.quiet else max(0, self.timers[0][0] - time.monotonic()) if self.timers else None
        try:
            fn, args = self.jobs.get(timeout=wait) if wait is None or wait > 0 else self.jobs.get_nowait()
        except queue.Empty:
            quiet, self.quiet = self.quiet, []
            for fn in quiet:
                self._do(fn)
            return
        self._do(fn, *args)

    def run(self):
        while not self.over:
            self.turn()

    def until(self, there):
        """For an answer of the user's in a dialog: everything else goes on meanwhile."""
        while not self.over and not there():
            self.turn()

    def quit(self):
        self.over = True
        self.soon(lambda: None)


class Timer:
    def __init__(self, loop, seconds, fn):
        self.loop, self.n = loop, loop.every(int(seconds * 1000), lambda: fn() and False)

    def cancel(self):
        self.loop.drop(self.n)


class Shell:
    """JSON lines to and from the shell. `heard(event)` is called on the loop."""

    def __init__(self, loop, out=None, source=None):
        self.loop, self.out = loop, out or sys.stdout.buffer
        self.source = source or sys.stdin.buffer
        self.lock, self.count, self.answers = threading.Lock(), itertools.count(1), {}
        self.mic = None

    def listen(self, heard, gone):
        def read():
            for line in self.source:
                try:
                    m = json.loads(line)
                except ValueError:
                    continue
                self.loop.soon(heard, m)
            self.loop.soon(gone)

        threading.Thread(target=read, daemon=True).start()

    def do(self, what, **more):
        line = json.dumps({"do": what, **more}).encode() + b"\n"
        try:
            with self.lock:
                self.out.write(line)
                self.out.flush()
        except (OSError, ValueError):
            pass  # it is gone; its closed end ends this too

    def sound(self, fn, *args):
        self.do("sound", fn=fn, args=args)

    def ask(self, what, then, **more):
        """`then(value)` once the shell answers."""
        n = next(self.count)
        self.answers[n] = then
        self.do(what, n=n, **more)

    def wait(self, what, **more):
        """The same, for those who need the answer before they go on."""
        got = []
        self.ask(what, got.append, **more)
        self.loop.until(lambda: got)
        return got[0] if got else None

    def answered(self, n, value):
        if then := self.answers.pop(n, None):
            then(value)


class Display:
    """One display. `bounds` and `work` are in the windows' units, `px` in real pixels."""

    def __init__(self, d):
        self.name, self.primary, self.scale = d["name"], d["primary"], d["scale"]
        self.bounds, self.work, self.px = (Rect(*(d[k][n] for n in Rect._fields)) for k in ("bounds", "work", "px"))

    def get_geometry(self):
        return self.bounds

    def get_workarea(self):
        return self.work


def nearest(rects, x, y):
    """The number of the rectangle that has this point, or of the nearest."""

    def far(r):
        dx = max(r.x - x, 0, x - (r.x + r.width - 1))
        dy = max(r.y - y, 0, y - (r.y + r.height - 1))
        return dx * dx + dy * dy

    return min(range(len(rects)), key=lambda i: far(rects[i]))


class Page:
    """The page in a window, and what is said to it."""

    pressed = None

    def __init__(self, view):
        self.view, self.ready, self.waiting = view, False, []

    def call(self, fn, *args):
        if self.ready:
            self.view.ui.shell.do("call", id=self.view.id, fn=fn, args=args)
        else:
            self.waiting.append((fn, args))

    def loaded(self):
        self.ready = True
        waiting, self.waiting = self.waiting, []
        for fn, args in waiting:
            self.call(fn, *args)

    def reload(self):
        self.ready = False
        self.view.ui.shell.do("reload", id=self.view.id)


class Handle:
    """What the shared code asks of a window: GTK's names for it."""

    def __init__(self, view):
        self.view = view

    def is_active(self):
        return self.view.active

    def get_visible(self):
        return self.view.shown and not self.view.folded

    def get_accept_focus(self):
        return self.view.takes_keys

    def set_title(self, title):
        self.view.ui.shell.do("title", id=self.view.id, title=title)

    def iconify(self):
        self.view.ui.shell.do("minimize", id=self.view.id)

    def destroy(self):
        self.view.destroy()


class View:
    """A window of the shell with one of the pages."""

    count = itertools.count(1)
    active = folded = takes_keys = shown = False

    def __init__(self, ui, kind, page, part, title, rect, through=False):
        self.ui, self.kind, self.part, self.through = ui, kind, part, through
        self.id = next(self.count)
        self.outer = rect  # where its window is, with everything around the page's part
        self.window, self.page = Handle(self), Page(self)
        self.rects = []
        ui.views[self.id] = self
        url = "colleo://app/" if page == "app" else f"colleo://ui/{page}.html#{part}"
        ui.shell.do("make", id=self.id, kind=kind, url=url, title=title, through=through, **self.numbers())
        if ui.protected:
            ui.shell.do("protect", on=True)

    def numbers(self):
        return dict(zip("xywh", (round(n) for n in self.outer), strict=True))

    def put(self, rect):
        rect = Rect(*(round(n) for n in rect))
        if rect != self.outer:
            self.outer = rect
            self.ui.shell.do("place", id=self.id, **self.numbers())

    def shape(self):
        """Clicks beside these go to what is behind the window."""
        if not self.through:
            self.ui.shell.do("rects", id=self.id, rects=[r[:4] for r in self.rects])

    def screen_rects(self):
        """Those parts on the screen, in the client's units."""
        if not self.shown or self.folded:
            return []
        x, y = self.outer[:2]
        return [self.ui.to_px([x + r[0], y + r[1], r[2], r[3]]) for r in self.rects]

    def destroy(self):
        self.shown = False
        if self.ui.views.pop(self.id, None):
            self.ui.shell.do("destroy", id=self.id)


class Floating(View):
    """A see-through window above the others that takes clicks only where the page has something."""

    shift = (0, 0)
    wanted = False

    def __init__(self, ui, page, part, size, focusable=False, through=False):
        super().__init__(ui, "float", page, part, ui.say(shared.TITLES.get(part, "Colleo")), Rect(0, 0, *size), through)

    @property
    def place(self):
        return self.outer[:2]

    spot = place

    def move(self, x, y):
        self.put((int(x), int(y), *self.outer[2:]))
        self.ui.moved()

    def resize(self, w, h):
        self.put((*self.outer[:2], w, h))

    def show(self, on=True, long=0):
        self.wanted = on
        if on == self.shown:
            return
        self.shown = on
        self.ui.shell.do("show", id=self.id, on=on, long=long if self.ui.moves() else 0)
        self.ui.moved()

    def fade(self, on, long=0.18):
        """`show`, but softly."""
        self.show(on, long)

    def take_keyboard(self):
        """The user opened it or it asks them something."""
        self.takes_keys = True
        if self.shown:
            self.ui.shell.do("front", id=self.id)

    def leave_keyboard(self):
        if self.takes_keys:
            self.takes_keys = False
            self.ui.shell.do("back", id=self.id)

    def pointer_went(self, x, y): ...  # the shell looks for itself


def snapped(screen, work, x, y, near=8, corner=60):
    """Where a window goes that is let go at (x, y): "full", a half or a quarter of the room, or None."""
    left, right = x < screen.x + near, x >= screen.x + screen.width - near
    top, bottom = y < screen.y + near, y >= screen.y + screen.height - near
    half = work.width // 2
    if left or right:
        at = work.x if left else work.x + work.width - half
        if y < screen.y + corner:
            return Rect(at, work.y, half, work.height // 2)
        if y >= screen.y + screen.height - corner:
            return Rect(at, work.y + work.height - work.height // 2, half, work.height // 2)
        return Rect(at, work.y, half, work.height)
    return "full" if top and not bottom else None


class Window(View):
    """An ordinary window: settings, setup, history, the team. Its page draws the Mac's frame
    (`frame` in base.js), and here also the shadow (ui/windows.css)."""

    EDGE = 6  # of it changes the size
    full = False
    loose = None  # its own size, while it is in a place at an edge

    def __init__(self, ui, part, title, size, page="windows", smallest=None, fills=None):
        self.ui, self.framed = ui, page != "app" and fills is None
        self.page_is_app = page == "app"
        self.fills, self.smallest = fills, smallest
        room = ui.display_of(*ui.pointer()).work
        # With its shadow it may not be larger than the screen: Windows would cut it, and the
        # page would be smaller than what is known of it here.
        around = 2 * MARGIN if self.framed and not ui.solid else 0
        least = smallest or (0, 0)
        w = min(size[0], max(room.width - max(16, around), min(least[0], room.width - 16)))
        h = min(size[1], max(room.height - max(8, around), min(least[1], room.height - 8)))
        self.card = Rect(room.x + (room.width - w) // 2, room.y + (room.height - h) // 2, w, h)
        if fills is not None:
            self.card = fills.bounds
        kind = "frame" if self.framed else "plain" if fills is None else "fill"
        super().__init__(ui, kind, page, part, title, self.around())
        self.tell_rects()
        self.shown = True
        ui.shell.do("show", id=self.id, on=True)
        if fills is None:
            self.present()

    @property
    def margin(self):
        """For the shadow. None where it fills the screen or a part of it."""
        return MARGIN if self.framed and not (self.full or self.loose or self.ui.solid) else 0

    @property
    def sizes(self):
        """Whether its edges change its size now."""
        return bool(self.smallest and not (self.full or self.loose))

    def around(self):
        x, y, w, h = self.card
        m = self.margin
        return Rect(x - m, y - m, w + 2 * m, h + 2 * m)

    def tell_rects(self):
        m = self.margin
        self.rects = [[m, m, self.card.width, self.card.height, 16 if m else 0]]
        self.shape()

    def set_card(self, x, y, w, h):
        self.card = Rect(x, y, w, h)
        self.put(self.around())
        self.tell_rects()
        self.ui.moved()

    def tell_frame(self):
        """The page's title bar follows the window: in front or not, and with no round corners when it fills the screen."""
        if self.framed:
            self.page.call("front", self.active)
            self.page.call("filled_", not self.margin)
            self.page.call("sizes_", self.sizes)

    def frame(self, does):
        """What a button or a drag on the page's title bar or edge asks for."""
        if does == "close":
            self.closed()
        elif does == "mini":
            self.window.iconify()
        elif does == "zoom" and self.smallest:
            self.zoom()
        elif does == "move" and self.ui.button_down():
            if self.full:  # it comes off under the pointer, as everywhere on Windows
                x, y = self.ui.pointer()
                part = (x - self.card.x) / self.card.width
                self.zoom()
                self.set_card(round(x - part * self.card.width), round(y - 14), *self.card[2:])
            elif self.loose:  # out of its place at an edge it has its own size again
                x, y = self.ui.pointer()
                w, h = self.loose
                part = (x - self.card.x) / self.card.width
                self.loose = None
                self.set_card(round(x - part * w), self.card.y, w, h)
                self.tell_frame()
            self.follow(lambda dx, dy, c: (c.x + dx, c.y + dy, c.width, c.height), self.dropped)
        elif does.startswith("size-") and self.sizes and self.ui.button_down():
            sides = does.removeprefix("size-")
            self.follow(lambda dx, dy, c: sized(c, sides, dx, dy, self.smallest))

    def zoom(self):
        if self.full:
            self.full, back = False, self.before
            self.set_card(*back)
        else:
            if self.loose:  # back from the whole screen it has its own size, not that of the edge
                (w, h), self.loose = self.loose, None
                self.card = Rect(self.card.x + MARGIN, self.card.y + MARGIN, w, h)
            self.before, self.full = self.card, True
            self.set_card(*self.ui.display_of(self.card.x + self.card.width / 2, self.card.y + 20).work)
        self.tell_frame()

    def dropped(self):
        """Let go at an edge of the screen: it fills it, a half or a quarter, as every window on Windows."""
        x, y = self.ui.pointer()
        d = self.ui.display_of(x, y)
        place = snapped(d.bounds, d.work, x, y) if self.smallest else None
        if place == "full":
            self.zoom()
        elif place and place.width >= self.smallest[0] and place.height >= self.smallest[1]:
            self.loose = (self.card.width, self.card.height)
            self.set_card(*place)
            self.tell_frame()

    def follow(self, way, then=lambda: None):
        """The window goes with the pointer until the button is up."""
        first, start = self.ui.pointer(), self.card
        self.ui.shell.do("held", id=self.id, on=True)

        def step():
            down = self.ui.button_down()  # first: the last of the way comes with the release
            x, y = self.ui.pointer()
            if self.id not in self.ui.views:
                return False
            self.set_card(*way(x - first[0], y - first[1], start))
            if not down:
                self.ui.shell.do("held", id=self.id, on=False)
                if self.ui.pointer() != first:
                    then()
            return down

        self.ui.every(10, step)

    def fit(self, h):
        """As tall as what it says."""
        room = self.ui.display_of(self.card.x, self.card.y).work
        self.set_card(*self.card[:3], min(int(h), room.height - max(8, 2 * self.margin)))

    def present(self):
        self.ui.shell.do("front", id=self.id)

    def closed(self, *_):
        if self.part.startswith("fill:"):
            return
        self.ui.window_closed(self.part)
        self.destroy()

    take_keyboard = present

    def leave_keyboard(self): ...


def sized(card, sides, dx, dy, smallest):
    """`card` with those sides moved ("n", "se", …), never under `smallest`; the other sides stay."""
    x, y, w, h = card
    least = min(smallest[0], w), min(smallest[1], h)
    if "e" in sides:
        w = max(least[0], w + dx)
    if "s" in sides:
        h = max(least[1], h + dy)
    if "w" in sides:
        new = max(least[0], w - dx)
        x, w = x + w - new, new
    if "n" in sides:
        new = max(least[1], h - dy)
        y, h = y + h - new, new
    return x, y, w, h
