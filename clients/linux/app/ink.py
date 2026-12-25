"""Drawings: where a draw line lands on the screen, and which ones are up.

The lines are read by the brain's own parser (src/colleo/commands.py), so the
app refuses what the brain refuses: a text that asks for a password, a link, a
point outside the picture. Places and rules are the Mac app's
(app/Sources/ColleoCore/DrawGeometry.swift). `ui/draw.js` paints them.
"""

import importlib
import itertools
import math
import sys
import types
from pathlib import Path

OWN_SCREEN = 100_000  # points: where Colleo's own screen begins, right of every one of the user's (both.rs)
LIFE = 6.0
FADE = 0.8
SETTLE = 0.5
MAX_ON_SCREEN, MAX_KEPT = 24, 8
PACED = ("stroke", "pen", "marker")


def brain_module(name):
    """A module of the brain's `colleo` package, without what the package needs to run."""
    here = Path(__file__).resolve().parent
    found = [here.parents[2] / "src/colleo", *sorted(here.parent.glob("python/lib/python3*/site-packages/colleo"))]
    found += [Path(p) / "colleo" for p in sys.path]  # Windows: this Python is the brain's
    folder = next((p for p in found if (p / "commands.py").is_file()), None)
    if folder is None:
        raise ImportError("Colleo's brain is not beside this app. Install Colleo again.")
    if "colleo" not in sys.modules:
        package = types.ModuleType("colleo")
        package.__path__ = [str(folder)]
        package.__version__ = "0"
        sys.modules["colleo"] = package
    return importlib.import_module("colleo." + name)


class Anyone:
    """Every #N is fine to parse here: the client already looked it up."""

    table = None

    def get(self, n, default=None):
        return {"n": n, "role": "", "title": ""}


def read(line, frame):
    c = brain_module("commands").parse_line(line, width=frame[0], height=frame[1], elements=Anyone())
    return c if type(c).__name__ == "Command" else None


def bounding(points):
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return [min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)]


def edge(rect, start):
    """Where the line from `start` to the middle of `rect` meets its edge."""
    cx, cy = rect[0] + rect[2] / 2, rect[1] + rect[3] / 2
    dx, dy = start[0] - cx, start[1] - cy
    t = min(rect[2] / 2 / abs(dx) if dx else math.inf, rect[3] / 2 / abs(dy) if dy else math.inf, 1)
    return [cx + dx * t, cy + dy * t]


def around(shape, x, y, w, h, screen):
    """Where a drawing for an element at that place goes."""
    if shape == "circle":
        r = math.hypot(w, h) / 2 + 4
        return [x + w / 2 - r, y + h / 2 - r, 2 * r, 2 * r], [], None
    if shape in ("box", "ellipse"):
        dx, dy = (4, 4) if shape == "box" else (10, 8)
        return [x - dx, y - dy, w + 2 * dx, h + 2 * dy], [], None
    if shape == "arrow":
        starts = [
            [x - 90 if left else x + w + 90, y - 54 if up else y + h + 54]
            for left, up in ((True, True), (False, True), (True, False), (False, False))
        ]

        def fits(p):
            return 12 <= p[0] - screen[0] <= screen[2] - 12 and 12 <= p[1] - screen[1] <= screen[3] - 12

        start = next(filter(fits, starts), starts[0])
        points = [start, edge([x - 6, y - 6, w + 12, h + 12], start)]
        return bounding(points), points, start
    if shape == "step":
        return [x - 17, y + h / 2 - 13, 26, 26], [], [x - 4, y + h / 2]
    return [x, y, w, h], [], [x + w / 2, y + h + 6] if shape == "label" else [x + w + 12, y]


def place(shape, a, region, frame, element, screen):
    """Rect, points and anchor in screen coordinates; None when the app picks the place."""
    kx, ky = region[2] / frame[0], region[3] / frame[1]

    def at(x, y):
        return [region[0] + (x + 0.5) * kx, region[1] + (y + 0.5) * ky]

    def size(x, y, w, h):
        return [region[0] + x * kx, region[1] + y * ky, w * kx, h * ky]

    if element:
        return around(shape, *size(*element), screen)
    if shape in ("box", "ellipse", "erase"):
        return size(a["x"], a["y"], a["w"], a["h"]), [], None
    if shape == "circle":
        (x, y), r = at(a["x"], a["y"]), a["r"] * kx
        return [x - r, y - r, 2 * r, 2 * r], [], None
    if shape in ("line", "arrow"):
        points = [at(a["x1"], a["y1"]), at(a["x2"], a["y2"])]
        return bounding(points), points, points[0]
    if shape == "stroke":
        points = [at(*p) for p in a["pts"]]
        return bounding(points), points, None
    if shape in ("pen", "marker"):
        steps = itertools.accumulate(a["moves"], lambda p, m: (p[0] + m[0], p[1] + m[1]), initial=(a["x"], a["y"]))
        points = [at(*p) for p in steps]
        return bounding(points), points, None
    if "x" not in a:
        return None
    x, y = at(a["x"], a["y"])
    return [x - 13, y - 13, 26, 26], [], [x, y]


class Refused(Exception):
    """A drawing that is not shown, and why, in the words the brain knows."""


def grown(r, by):
    return [r[0] - by, r[1] - by, r[2] + 2 * by, r[3] + 2 * by]


def hides(shape, spot, fields):
    """The ink would cover part of a password field."""
    rect, _, anchor = spot
    if shape in ("step", "label", "text", "card", "answer"):
        x, y = anchor or rect[:2]
        ink = bounding([[x - 14, y - 14], [x + 14, y + 14], rect[:2], [rect[0] + rect[2], rect[1] + rect[3]]])
    else:
        ink = grown(rect, 4)
    return any(touches(ink, f) for f in fields)


class Board:
    """The drawings that are up. `tell(kind, names, by)` is what the brain hears about them (`draw.event`)."""

    def __init__(self, tell=lambda kind, names, by: None):
        self.items = []
        self.ids = itertools.count(1)
        self.tell = tell
        self.paused = False
        self.moved = {}  # drawing -> when it last moved

    def line(self, e, display, now, window=None):
        """Take a `line` event. Returns where the companion goes: (x, y, label) or None.
        `display(x, y)`: the screen there; `window(x, y)`: the (id, x, y) of the window there, which the drawing then follows."""
        region, frame = e.get("region"), e.get("frame")
        if not region or not frame:
            region = display(0, 0)
            frame = region[2:]
        screen = display(region[0] + region[2] / 2, region[1] + region[3] / 2)
        c = read(e["line"], frame)
        if not c:
            return None
        shape = c.verb[3:] if c.verb.startswith("el_") else c.verb
        a, element = c.args, e.get("element")
        unseen = region[0] >= OWN_SCREEN
        shapes = brain_module("draw").DRAW_VERBS
        if shape == "clear":
            self.items.clear()
        elif shape == "erase" and "id" in a:
            self.items = [i for i in self.items if i["name"] != a["id"]]
        elif shape in shapes or shape == "answer":
            spot = place(shape, a, region, frame, element, screen)
            if shape == "erase":
                self.erase(spot[0])
                return None
            if self.paused:
                raise Refused("draw_paused: the user turned drawing off")
            if spot and unseen:
                raise Refused(
                    "draw_own_screen: the user does not see your own screen, so nothing was drawn; go on without"
                )
            rx, ry, rw, rh = region
            fields = [[rx + f[0] * rw, ry + f[1] * rh, f[2] * rw, f[3] * rh] for f in e.get("covered") or []]
            if spot and hides(shape, spot, fields):
                raise Refused("draw_secure_field: never drawn over a password field")
            item = self.add(shape, a, spot, bool(element), now)
            if element:
                item["cmd"] = e.get("cmd_id")
            if spot and window:
                x, y, w, h = spot[0]
                item["window"], *item["origin"] = window(x + w / 2, y + h / 2) or (None, 0, 0)
            return (*spot[1][-1], None) if spot and spot[1] else None
        else:
            if shape == "point" and not self.paused and not unseen:
                self.point(a, region, frame, element, now)
            return target(a, region, frame, element)
        return None

    def point(self, a, region, frame, element, now):
        """What `point` leaves behind: a box around its element and its label under the companion."""
        x, y, label = target(a, region, frame, element)
        below = y + 34
        if element:
            kx, ky = region[2] / frame[0], region[3] / frame[1]
            r = [region[0] + element[0] * kx, region[1] + element[1] * ky, element[2] * kx, element[3] * ky]
            if r[2] > 2 and r[3] > 2:
                self.add("box", {}, (grown(r, 4), [], None), False, now)
                below = max(below, r[1] + r[3] + 8)
        if label:
            self.add("label", {"text": label}, ([x, y, 0, 0], [], [x, below]), False, now)

    def erase(self, spot):
        x, y, w, h = spot

        def hit(i):
            near = i["rect"] and touches(grown(i["rect"], 2), spot)
            at = i["anchor"]
            return near or at and x <= at[0] < x + w and y <= at[1] < y + h

        self.items = [i for i in self.items if not hit(i)]

    def add(self, shape, a, spot, on_element, now):
        rect, points, anchor = spot or (None, [], None)
        keep = bool(a.get("keep")) or shape == "answer"
        draw = 0.45
        if shape in PACED:
            length = sum(math.dist(p, q) for p, q in zip(points, points[1:]))
            speed = a.get("speed", {"marker": 900, "stroke": 1400}.get(shape, 700))
            speed = {"slow": 300, "normal": 700, "fast": 1600}.get(speed, speed)
            draw = min(6, max(0.2, length / speed))
        name = a.get("id")
        item = {
            "id": next(self.ids), "name": name, "shape": shape, "rect": rect, "points": points,
            "anchor": anchor or (rect and [rect[0] + rect[2] / 2, rect[1] + rect[3]]), "onElement": on_element,
            "text": a.get("text") or a.get("label"), "color": a.get("color"), "width": a.get("width"),
            "icon": a.get("icon"), "step": a.get("n") if shape == "step" else None, "straight": bool(a.get("straight")), "keep": keep,
            "drawTime": draw, "until": None if keep else now + draw + LIFE, "window": None, "origin": [0, 0], "cmd": None, "followed": False,
        }  # fmt: skip
        full = sum(i["keep"] for i in self.items) >= MAX_KEPT
        for n, old in enumerate(self.items):
            if name and old["name"] == name:
                if keep and full and not old["keep"]:
                    raise Refused(f"draw_limit: at most {MAX_KEPT} kept drawings")
                self.items[n] = item
                return item
        if keep and full:
            raise Refused(f"draw_limit: at most {MAX_KEPT} kept drawings; erase some first")
        while len(self.items) >= MAX_ON_SCREEN:
            self.items.remove(next(i for i in self.items if not i["keep"]))
        self.items.append(item)
        return item

    def result(self, text, now):
        """What a task ended with, as an answer that stays until it is dismissed or the next task
        begins. Not a drawing: it shows also while drawing is off."""
        self.items = [i for i in self.items if not i.get("result")]
        if text:
            kept = [i for i in self.items if i["keep"]]
            if len(kept) >= MAX_KEPT:
                self.items.remove(kept[0])
            self.add("answer", {"text": text}, None, False, now)["result"] = True

    # ---- what the user does with them, and what happens to them

    def pause(self, on):
        if on != self.paused:
            self.paused = on
            if on:
                self.items.clear()
            self.tell("paused" if on else "resumed", [], "user")

    def clear(self):
        """Esc, or the menu."""
        names = [i["name"] for i in self.items if i["name"]]
        if self.items:
            self.items.clear()
            self.tell("cleared", names, "user")

    def drop(self, ident, by="user"):
        self.lose([i for i in self.items if i["id"] == ident], by)

    def drop_window(self, window, by="user"):
        self.lose([i for i in self.items if i["window"] == window], by)

    def lose(self, gone, by):
        if gone:
            self.items = [i for i in self.items if i not in gone]
            self.tell("dismissed", [i["name"] for i in gone if i["name"]], by)

    @property
    def windows(self):
        """The windows with a drawing that does not follow an element there."""
        return {i["window"] for i in self.items if i["window"] and not i["followed"]}

    def follow(self, origins, places, display, now):
        """Windows moved (`origins`: id -> x and y, None when it is gone) and elements did (`places`: command -> rect)."""
        for window, at in origins.items():
            on = [i for i in self.items if i["window"] == window and not i["followed"]]
            if at is None:
                self.lose(on, "client")
                continue
            for i in on:
                dx, dy = at[0] - i["origin"][0], at[1] - i["origin"][1]
                if abs(dx) > 0.5 or abs(dy) > 0.5:
                    i["origin"] = list(at)
                    i["rect"] = [i["rect"][0] + dx, i["rect"][1] + dy, *i["rect"][2:]]
                    i["points"] = [[x + dx, y + dy] for x, y in i["points"]]
                    i["anchor"] = [i["anchor"][0] + dx, i["anchor"][1] + dy]
                    self.moved[i["id"]] = now
        for i in list(self.items):
            if i["cmd"] not in places:
                continue
            if places[i["cmd"]] is None:
                self.lose([i], "client")
                continue
            i["followed"] = True
            x, y, w, h = places[i["cmd"]]
            rect, points, anchor = around(i["shape"], x, y, w, h, display(x + w / 2, y + h / 2))
            if any(abs(a - b) > 1 for a, b in zip(rect, i["rect"])):
                i["rect"], i["points"] = rect, points
                i["anchor"] = anchor or [rect[0] + rect[2] / 2, rect[1] + rect[3]]
                self.moved[i["id"]] = now

    def settle(self, now):
        """One word to the brain about what moved, once it stands still."""
        still = [n for n, at in self.moved.items() if now - at >= SETTLE]
        for n in still:
            del self.moved[n]
        some = [i for i in self.items if i["id"] in still]
        if names := [i["name"] for i in some if i["name"]]:
            self.tell("moved", names, "client")
        if any(not i["name"] for i in some):
            self.tell("moved", [], "client")

    def expire(self, now):
        """Take away what has faded. True while some of the rest will."""
        self.items = [i for i in self.items if i["until"] is None or i["until"] + FADE > now]
        return any(i["until"] is not None for i in self.items)


def touches(a, b):
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


def target(a, region, frame, element):
    """Where a click, a point or a drag goes, on the screen."""
    if element:
        x, y = element[0] + element[2] / 2, element[1] + element[3] / 2
    elif "x" in a and "y" in a:
        x, y = a["x"], a["y"]
    elif "x2" in a:
        x, y = a["x2"], a["y2"]
    else:
        return None
    return region[0] + x * region[2] / frame[0], region[1] + y * region[3] / frame[1], a.get("label")
