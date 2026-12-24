"""Colleo's light browser: the WebKit that is already on this computer, for Colleo's
helpers. One program per user, started and stopped by the brain
(src/colleo/browser/engine.py), which talks to it over a socket in a folder only the
user can open:
  colleo-webkit --folder DIR --store UUID --how hidden|shown|sign-in [ADDRESS ...]
It does what app/Sources/colleo-webkit does on the Mac, step for step, with the same
script in the page and the same answers (tests/test_browser_webkit.py runs on both)."""

import json
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

if "hidden" in sys.argv and os.environ.get("DISPLAY"):
    os.environ["GDK_BACKEND"] = "x11"
os.environ.setdefault("WEBKIT_DISABLE_DMABUF_RENDERER", "1")  # black windows with NVIDIA's driver
os.umask(0o077)

import gi  # noqa: E402

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("Soup", "3.0")
gi.require_version("WebKit2", "4.1")
from gi.repository import Gdk, GLib, Gtk, Soup, WebKit2  # noqa: E402

HERE = Path(__file__).resolve().parent
WORLD = "colleo"
SIZE = 1280, 900
MOST_TABS = 24
HIDDEN, SHOWN, SIGN_IN = "hidden", "shown", "sign-in"

# WebKitGTK runs a script only in the page itself. A page embedded in it asks for its
# work instead, and its next question brings the answer.
EMBEDDED = """
if (window !== top) (() => {
  const id = Math.random(), say = (o) => webkit.messageHandlers.colleo.postMessage(JSON.stringify({ id, ...o }));
  const on = () => document.hasFocus() && !!document.activeElement && !['BODY', 'IFRAME'].includes(document.activeElement.tagName);
  // A page of another website gets the keyboard only once a person has clicked in it. So this
  // script, and only it, takes the element it chose for the one in use: keys go there, and are judged by it.
  const real = Object.getOwnPropertyDescriptor(Document.prototype, "activeElement").get, focus = HTMLElement.prototype.focus;
  let chosen = null;
  HTMLElement.prototype.focus = function (o) { chosen = this; return focus.call(this, o); };
  Object.defineProperty(document, "activeElement", { get: () => {
    const e = real.call(document);
    return (!e || e === document.body) && chosen && chosen.isConnected ? chosen : e;
  } });
  const serve = async () => {
    let w = window, at = 0;
    while (w.parent !== top) w = w.parent;
    while (at < top.length && top[at] !== w) at++;
    let said = { at };
    for (;;) {
      const job = JSON.parse(await say(said));
      if (!job) return;
      try {
        said = { value: (job.what === "focused" ? on() : colleo[job.what](...job.with)) ?? null };
      } catch (e) { said = { error: String(e && e.message || e) }; }
    }
  };
  addEventListener("pagehide", () => say({ gone: true }));
  addEventListener("pageshow", (e) => e.persisted && serve());
  serve();
})();
"""


def page_script():
    """The same as on the Mac: from there in a checkout, beside this file once packaged."""
    own = HERE / "webkit-page.js"
    if own.is_file():
        return own.read_text(encoding="utf-8")
    swift = HERE.parents[2] / "app/Sources/colleo-webkit/PageScript.swift"
    return swift.read_text(encoding="utf-8").split('##"""', 1)[1].rsplit('"""##', 1)[0]


class Failure(Exception):
    pass


# ------------------------------------------------------------------ waiting, on GTK's own loop
class Later:
    """Something that comes later. `await` it on the main loop."""

    def __init__(self):
        self.done, self.value, self.error, self.wake = False, None, None, None

    def set(self, value=None, error=None):
        if not self.done:
            self.done, self.value, self.error = True, value, error
            if self.wake:
                self.wake()

    def __await__(self):
        if not self.done:
            yield self
        if self.error is not None:
            raise self.error
        return self.value


def start(coro):
    out = Later()

    def step():
        while True:
            try:
                on = coro.send(None)
            except StopIteration as e:
                return out.set(e.value)
            except Exception as e:
                return out.set(error=e)
            if not on.done:
                on.wake = step
                return None

    step()
    return out


def sleep(ms):
    out = Later()
    GLib.timeout_add(ms, lambda: out.set() or False)
    return out


def asked(begin, finish):
    """One of GLib's own asynchronous calls."""
    out = Later()

    def came(_source, result, *_):
        try:
            out.set(finish(result))
        except GLib.Error as e:
            out.set(error=e)

    begin(came)
    return out


def variant(v):
    if isinstance(v, bool):
        return GLib.Variant("b", v)
    if isinstance(v, int | float):
        return GLib.Variant("d", v)
    return GLib.Variant("s", str(v))


async def javascript(web, body, **arguments):
    given = GLib.Variant("a{sv}", {k: variant(v) for k, v in arguments.items()})
    size = len(body.encode())
    try:
        value = await asked(
            lambda cb: web.call_async_javascript_function(body, size, given, WORLD, None, None, cb),
            web.call_async_javascript_function_finish,
        )
    except GLib.Error as e:
        why = re.sub(r"^(?:.*?\b(?:Error|Exception|Rejection): )+", "", (e.message or "").strip().split("\n")[0])
        raise Failure(why or "the page did not answer") from None
    text = value.to_json(0) if value is not None else None
    return json.loads(text) if text else None


def cut(s, n):
    return s if len(s) <= n else s[:n] + "\n(cut)"


def origin_of(url):
    try:
        u = urlsplit(url or "")
        port = f":{u.port}" if u.port else ""
    except ValueError:
        return None
    if u.scheme not in ("http", "https") or not u.hostname:
        return None
    host = f"[{u.hostname}]" if ":" in u.hostname else u.hostname
    return f"{u.scheme}://{host}{port}"


class Frame:
    """An embedded page of the page: it holds a question until there is work for it."""

    def __init__(self, id, at, js):
        self.id, self.at, self.js = id, at, js  # `at`: which one of the page it is in; `js`: makes its texts
        self.free = self.answer = None
        self.gone = False

    def asks(self, said, reply):
        self.free = reply
        if self.answer:
            a, self.answer = self.answer, None
            a.set(said.get("value"), Failure(said["error"]) if "error" in said else None)

    def give(self, job):
        reply, self.free = self.free, None
        reply.return_value(self.js.new_string(self.js.get_context(), json.dumps(job)))

    async def call(self, what, *arguments):
        for _ in range(100):  # it may be busy with another step
            if self.gone or self.free is not None:
                break
            await sleep(20)
        if self.free is None:
            raise Failure("that element is gone. Look again")
        self.answer = a = Later()
        self.give({"what": what, "with": arguments})
        GLib.timeout_add(10_000, lambda: a.set(error=Failure("the page did not answer")) or False)
        return await a

    def end(self):
        self.gone = True
        if self.free is not None:
            self.give(None)
        if self.answer:
            a, self.answer = self.answer, None
            a.set()  # what it was asked to do took it away


class Tab:
    """One page of one helper. Asleep, only its address, history and scroll position are
    kept, and its web process is gone."""

    def __init__(self, id, session, browser, related=None):
        self.id, self.session, self.browser = id, session, browser
        self.web = self.window = self.field = None
        self.kept, self.frames, self.loads, self.failed, self.notes = None, [], 0, None, []
        self.make(related)

    @property
    def asleep(self):
        return self.kept is not None

    @property
    def url(self):
        return (self.kept[1] if self.kept else self.web and self.web.get_uri()) or "about:blank"

    @property
    def title(self):
        return (self.kept[2] if self.kept else self.web and self.web.get_title()) or ""

    def make(self, related=None):
        own = WebKit2.UserContentManager()
        own.connect("script-message-with-reply-received::colleo", self.heard)
        own.register_script_message_handler_with_reply("colleo", WORLD)
        own.add_script(
            WebKit2.UserScript.new_for_world(
                self.browser.script + EMBEDDED,
                WebKit2.UserContentInjectedFrames.ALL_FRAMES,
                WebKit2.UserScriptInjectionTime.START,
                WORLD,
                None,
                None,
            )
        )
        with_what = {"related_view": related} if related else {"web_context": self.browser.context}
        w = self.web = WebKit2.WebView(user_content_manager=own, settings=self.browser.settings, **with_what)
        w.set_size_request(*(SIZE if self.browser.how == HIDDEN else (320, 240)))
        for name in (
            "load-changed", "load-failed", "load-failed-with-tls-errors", "web-process-terminated", "decide-policy",
            "create", "script-dialog", "run-file-chooser", "permission-request", "authenticate",
        ):  # fmt: skip
            w.connect(name, getattr(self, name.replace("-", "_")))
        w.connect("close", lambda _: self.browser.close(self))
        w.show()
        if self.window is None:
            self.make_window()
        self.attach()

    # ------------------------------------------------ on screen, quiet, or asleep
    def make_window(self):
        if self.browser.how == HIDDEN:
            self.window = Gtk.OffscreenWindow()  # the page believes it is shown, the user sees nothing
            return
        self.window = w = Gtk.Window(title="Colleo Browser")
        w.set_default_size(*SIZE)
        w.connect("delete-event", lambda *_: self.browser.window_closed(self) or True)
        w.connect("key-press-event", self.key)

    def attach(self):
        if self.web.get_parent():
            return
        if self.browser.how == HIDDEN:
            self.web.set_input_method_context(None)  # the user's own typing keeps it
            self.window.add(self.web)
            self.window.show_all()
            self.web.grab_focus()
            # Pages take the keyboard only in a window in front. This one hears it is; no key of the user goes there.
            e = Gdk.Event.new(Gdk.EventType.FOCUS_CHANGE)
            e.focus_change.in_ = 1
            self.web.event(e)
        else:
            self.window.add(self.chrome())
            self.window.show_all()
            self.window.present()

    def quiet(self):
        """Nobody uses it for the moment: out of its window, where WebKit stops the page's work."""
        if self.asleep or self.browser.how != HIDDEN or not self.web.get_parent():
            return
        self.window.remove(self.web)
        self.window.hide()

    async def sleep(self):
        if self.asleep or self.browser.how != HIDDEN:
            return
        # What was typed and not sent stays.
        typed = (
            "return [...document.querySelectorAll('input,textarea')].some((e) => "
            "!/^(hidden|submit|button|checkbox|radio|image|reset)$/.test(e.type) && e.value && e.value !== e.defaultValue)"
        )
        try:
            stays = await self.call(typed)
        except Failure:
            stays = True
        if stays is not False:
            self.quiet()
            return
        self.kept = self.web.get_session_state(), self.web.get_uri(), self.web.get_title() or ""
        if self.web.get_parent():
            self.window.remove(self.web)
        self.window.hide()
        self.end(self.web)
        self.web = None

    async def wake(self):
        if self.kept:
            (state, url, _), self.kept = self.kept, None
            self.make()
            before = self.loads
            self.web.restore_session_state(state)
            at = self.web.get_back_forward_list().get_current_item()
            if at:
                self.web.go_to_back_forward_list_item(at)
            elif url:
                self.web.load_uri(url)
            if at or url:
                await self.loaded(before)
        self.attach()

    def end(self, w):
        self.forget_frames()
        w.stop_loading()
        w.get_user_content_manager().remove_all_scripts()
        w.destroy()

    def close(self):
        if self.web:
            self.end(self.web)
            self.web = None
        self.window.destroy()

    # ------------------------------------------------------------------ loading
    async def open(self, url):
        before, self.failed = self.loads, None
        self.web.load_uri(url)
        await self.loaded(before)
        if self.url == "about:blank" and not url.startswith("about:"):  # WebKit keeps it from some ports
            raise Failure("The page did not open: this address is not allowed")

    async def loaded(self, before):
        """The new page is there, or slow parts of it no longer matter."""
        began = time.monotonic()
        while self.web and (self.loads == before or self.web.is_loading()):
            if self.failed:
                why, self.failed = self.failed, None
                raise Failure(f"The page did not open: {why}")
            if time.monotonic() - began > (25 if self.loads == before else 8):
                if self.loads == before:
                    raise Failure("The page did not answer in time.")
                break
            await sleep(40)
        # A page without scripts is as full as it gets; the others may still build themselves.
        try:
            if await self.call("return document.scripts.length") == 0:
                return
        except Failure:
            pass
        full = (
            "return document.body ? document.body.innerText.trim().length + "
            "document.body.querySelectorAll('input,button,iframe,img').length : 0"
        )
        for _ in range(15):
            await sleep(120)
            try:
                if (await self.call(full) or 0) > 20:
                    break
            except Failure:
                pass

    async def settle(self, before):
        """After a click or a key: a page it opened is waited for."""
        for _ in range(5):
            await sleep(60)
            if self.web is None:
                return
            if self.web.is_loading() or self.loads != before:
                await self.loaded(before)
                return

    # ------------------------------------------------------- talking to the page
    async def call(self, body, **arguments):
        if self.web is None:
            raise Failure("the page did not answer")
        return await javascript(self.web, body, **arguments)

    async def ask(self, frame, what, *arguments):
        """One of the page script's own functions, in the page or in one embedded in it."""
        if frame is not None:
            if what in ("act", "press"):  # it may not take the keyboard by itself
                give = "[...document.querySelectorAll('iframe,frame')].find((e) => e.contentWindow === window[at])"
                await self.call(f"{give}?.focus({{ preventScroll: true }})", at=frame.at)
            return await frame.call(what, *arguments)
        return await self.call(f"return colleo.{what}(...JSON.parse(given)) ?? null", given=json.dumps(arguments))

    async def parts(self):
        """The page and what is embedded in it, with the prefix of its numbers."""
        out = [("", None)]
        for i, f in enumerate(list(self.frames)):
            if f.gone:
                continue
            try:
                s = await f.call("size")
            except Failure:
                continue
            if s and s[0] > 40 and s[1] > 24:
                out.append((f"f{i + 1}", f))
        return out

    async def look(self):
        out = []
        for prefix, frame in await self.parts():
            try:
                out += await self.ask(frame, "look", prefix) or []
            except Failure:
                if frame is None:
                    raise
        return out

    async def text(self):
        out = []
        for _, frame in await self.parts():
            try:
                out.append(await self.ask(frame, "text") or "")
            except Failure:
                pass
        return "\n".join(filter(None, out))

    def element(self, ref):
        """ "@f2e14" is element 14 of the second embedded page."""
        m = re.fullmatch(r"@?(?:f(\d+))?e(\d+)", ref, re.A)
        if not m:
            raise Failure("that is not an element number")
        if not m[1]:
            return int(m[2]), None
        if not 0 < int(m[1]) <= len(self.frames):
            raise Failure("that element is gone. Look again")
        return int(m[2]), self.frames[int(m[1]) - 1]

    async def picture(self, quality):
        region, how = WebKit2.SnapshotRegion.VISIBLE, WebKit2.SnapshotOptions.NONE
        try:
            seen = await asked(lambda cb: self.web.get_snapshot(region, how, None, cb), self.web.get_snapshot_finish)
            wide, high = seen.get_width(), seen.get_height()
            picture = Gdk.pixbuf_get_from_surface(seen, 0, 0, wide, high)
            if wide != SIZE[0]:
                picture = picture.scale_simple(SIZE[0], max(1, round(high * SIZE[0] / wide)), 2)
            return picture.save_to_bufferv("jpeg", ["quality"], [str(quality)])[1]
        except (GLib.Error, AttributeError):
            raise Failure("no picture of this page") from None

    def heard(self, _manager, value, reply):
        try:
            said = json.loads(value.to_string())
        except ValueError:
            return False
        f = next((f for f in self.frames if f.id == said["id"]), None)
        if "gone" in said:
            if f:
                f.end()
            return False
        if f is None:
            if "at" not in said:
                return False
            f = Frame(said["id"], said["at"], value)
            # The next page in the same place takes over its number.
            i = next((i for i, old in enumerate(self.frames) if old.gone and old.at == f.at), len(self.frames))
            self.frames[i : i + 1] = [f]
        f.asks(said, reply)
        return True

    def forget_frames(self):
        old, self.frames = self.frames, []
        for f in old:
            f.end()

    # ------------------------------------------------------- what the page wants
    def load_changed(self, w, what):
        if what == WebKit2.LoadEvent.COMMITTED:
            self.loads += 1
            self.failed = None
            self.forget_frames()
            self.browser.visited(w.get_uri())
        if self.browser.how != HIDDEN and what in (WebKit2.LoadEvent.COMMITTED, WebKit2.LoadEvent.FINISHED):
            self.window.set_title(w.get_title() or "Colleo Browser")
            if self.field and not self.field.has_focus():
                self.field.set_text(w.get_uri() or "")

    def load_failed(self, _w, _event, _url, e):
        # Replaced by another address, or it became a download.
        if not (
            e.matches(WebKit2.NetworkError.quark(), WebKit2.NetworkError.CANCELLED)
            or e.matches(WebKit2.PolicyError.quark(), WebKit2.PolicyError.FRAME_LOAD_INTERRUPTED_BY_POLICY_CHANGE)
        ):
            self.failed = e.message
        return self.browser.how == HIDDEN

    def load_failed_with_tls_errors(self, *_):
        self.failed = "its certificate is not valid"
        return self.browser.how == HIDDEN

    def web_process_terminated(self, *_):
        self.failed = "the page crashed"
        self.forget_frames()

    def decide_policy(self, _w, d, kind):
        if kind == WebKit2.PolicyDecisionType.RESPONSE:
            if d.is_mime_type_supported():
                return False
            code = d.get_response().get_status_code()
            if code >= 400:  # an empty answer has no kind
                if d.is_main_frame_main_resource():
                    self.failed = f"the server answered with error {code}"
                d.ignore()
                return True
            name = d.get_response().get_suggested_filename() or Path(urlsplit(d.get_request().get_uri()).path).name
            self.notes.append(
                f"That address is a file to download ({name or 'unknown'}). Files are not downloaded here."
            )
            if d.is_main_frame_main_resource():
                self.failed = "it is a file to download, and files are not downloaded here"
            d.ignore()
            return True
        scheme = (d.get_navigation_action().get_request().get_uri() or "").partition(":")[0].lower()
        if scheme in ("http", "https", "about", "blob", "data"):
            return False
        self.notes.append(f"The page tried to open another app ({scheme}). That was not done.")
        d.ignore()
        return True

    def create(self, w, _action):
        t = self.browser.new_tab(self.session, related=w)
        return t.web if t else None

    def script_dialog(self, _w, d):
        text, kind = d.get_message()[:300], d.get_dialog_type()
        if kind == WebKit2.ScriptDialogType.ALERT:
            self.notes.append(f"The page said: {text}")
            self.question(d.get_message(), cancel=False)
        elif kind == WebKit2.ScriptDialogType.PROMPT:
            self.notes.append(f"The page asked for a text: {text} It got no answer.")
        else:
            yes = self.question(d.get_message(), cancel=True)
            d.confirm_set_confirmed(yes)
            said = "OK" if yes else "Cancel, because nobody could be asked here"
            self.notes.append(f"The page asked: {text} It was answered with {said}.")
        return True

    def question(self, text, cancel):
        if self.browser.how == HIDDEN:
            return not cancel
        buttons = Gtk.ButtonsType.OK_CANCEL if cancel else Gtk.ButtonsType.OK
        a = Gtk.MessageDialog(transient_for=self.window, modal=True, buttons=buttons)
        a.set_property("text", urlsplit(self.url).hostname or "")
        a.format_secondary_text(text)
        said = a.run()
        a.destroy()
        return said == Gtk.ResponseType.OK

    def run_file_chooser(self, _w, request):
        if self.browser.how != HIDDEN:
            return False  # GTK's own
        request.cancel()
        return True

    def permission_request(self, _w, request):
        request.deny()
        return True

    def authenticate(self, _w, request):
        if self.browser.how != HIDDEN:
            return False
        request.cancel()
        return True

    # ---------------------------------------------------- the window a person uses
    def chrome(self):
        def button(icon, tip, do):
            b = Gtk.Button.new_from_icon_name(icon, Gtk.IconSize.BUTTON)
            b.set_tooltip_text(tip)
            b.connect("clicked", lambda _: do())
            return b

        bar = Gtk.Box(spacing=6, margin_top=7, margin_bottom=7, margin_start=10, margin_end=10)
        w = self.web
        for b in (
            button("go-previous-symbolic", "Back", w.go_back),
            button("go-next-symbolic", "Forward", w.go_forward),
            button("view-refresh-symbolic", "Reload", w.reload),
        ):
            bar.pack_start(b, False, False, 0)
        self.field = Gtk.Entry(text=w.get_uri() or "", placeholder_text="https://")
        self.field.connect("activate", lambda _: self.go())
        bar.pack_start(self.field, True, True, 0)
        both = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        both.pack_start(bar, False, False, 0)
        both.pack_start(w, True, True, 0)
        return both

    def go(self):
        t = self.field.get_text().strip()
        t = t if "://" in t else "https://" + t
        if origin_of(t):
            self.web.load_uri(t)
            self.web.grab_focus()

    def key(self, _w, e):
        if not e.state & Gdk.ModifierType.CONTROL_MASK:
            return False
        what = Gdk.keyval_name(Gdk.keyval_to_lower(e.keyval))
        if what == "w":
            self.browser.window_closed(self)
        elif what == "q":
            self.browser.leave()
        elif what == "l":
            self.field.grab_focus()
        elif what == "r":
            self.web.reload()
        else:
            return False
        return True


class Browser:
    """Every helper's tabs. The commands and their answers are those of the framework that
    drives Chromium, so src/colleo/browser/tool.py treats both alike."""

    def __init__(self, how, store, folder):
        self.how, self.folder, self.script = how, Path(folder), page_script()
        self.tabs, self.current, self.made, self.soon = [], {}, 0, 0
        try:
            self.origins = [str(o) for o in json.loads((self.folder / "origins.json").read_text(encoding="utf-8"))]
        except (OSError, ValueError):
            self.origins = []
        place = self.folder / "webkit" / store
        place.mkdir(mode=0o700, parents=True, exist_ok=True)
        data = WebKit2.WebsiteDataManager(base_data_directory=str(place), base_cache_directory=str(place / "cache"))
        data.set_persistent_credential_storage_enabled(False)
        self.cookies = data.get_cookie_manager()
        self.cookies.set_persistent_storage(str(place / "cookies.sqlite"), WebKit2.CookiePersistentStorage.SQLITE)
        self.cookies.connect("changed", lambda _: self.changed())
        self.context = c = WebKit2.WebContext(website_data_manager=data)
        if boxed():
            c.set_sandbox_enabled(True)  # before the first page
        c.connect("download-started", self.download)
        s = self.settings = WebKit2.Settings()
        s.set_user_agent(s.get_user_agent() + " Colleo")
        s.set_enable_fullscreen(False)
        s.set_media_playback_requires_user_gesture(True)
        s.set_javascript_can_open_windows_automatically(True)
        if how == HIDDEN:
            s.set_hardware_acceleration_policy(WebKit2.HardwareAccelerationPolicy.NEVER)

    def visited(self, url):
        o = origin_of(url)
        if o and self.origins[:1] != [o]:
            self.origins = [o, *(x for x in self.origins if x != o)][:150]
            self.write("origins.json", self.origins)

    def write(self, name, value):
        with open(self.folder / name, "w", opener=lambda p, f: os.open(p, f, 0o600), encoding="utf-8") as f:
            json.dump(value, f)

    def new_tab(self, session, related=None):
        if len(self.tabs) >= MOST_TABS:
            return None
        self.made += 1
        t = Tab(f"t{self.made}", session, self, related)
        self.tabs.append(t)
        self.current[session] = t.id
        return t

    def close(self, t):
        if t not in self.tabs:
            return
        self.tabs.remove(t)
        if self.current.get(t.session) == t.id:
            self.current[t.session] = next((x.id for x in reversed(self.tabs) if x.session == t.session), None)
        t.close()

    def window_closed(self, t):
        """The user closed the last window: the browser ends, and helpers can start it again without one."""
        self.close(t)
        if not self.tabs:
            self.leave()

    def leave(self):
        """Quits at once, so it never holds up a logout; the session sign-ins are kept as they change."""
        GLib.timeout_add(3000, lambda: os._exit(0))  # what was kept before then stays

        async def go():
            await self.remember()
            Gtk.main_quit()

        start(go())
        return True

    def download(self, _context, d):
        name = Path(urlsplit(d.get_request().get_uri() or "").path).name or "unknown"
        d.cancel()
        for t in self.tabs:
            if t.web is not None and t.web == d.get_web_view():
                t.notes.append(f"That address is a file to download ({name}). Files are not downloaded here.")

    async def tab(self, session):
        t = next((t for t in self.tabs if t.session == session and t.id == self.current.get(session)), None)
        if t is None:
            raise Failure("No page is open yet. Begin with: open URL")
        await t.wake()
        return t

    async def run(self, session, argv):
        """(text, data), as an answer."""
        if not argv:
            raise Failure("no command")
        verb, *rest = argv
        first = rest[0] if rest else None
        if verb == "open" and first:
            try:
                t = await self.tab(session)
            except Failure:
                t = self.new_tab(session)
            if t is None:
                raise Failure("Too many pages are open. Close one first.")
            await t.open(first)
            return await self.page(t), {}
        if verb == "read":
            urls, most, given = [], 9000, iter(rest)
            for x in given:
                if x == "--max-chars":
                    most = int(next(given, most))
                else:
                    urls.append(x)
            if not urls:
                return cut(await (await self.tab(session)).text(), most), {}
            return await self.read(urls, most, session), {}
        if verb == "snapshot" and first == "find":
            t, what = await self.tab(session), " ".join(rest[1:]).casefold()
            hits = [x for x in [*await t.look(), *(await t.text()).split("\n")] if what in x.casefold()]
            return "\n".join(cut(x, 400) for x in hits[:40]) or "Not on this page.", {}
        if verb == "snapshot":
            return listed(await (await self.tab(session)).look()), {}
        if verb == "wait" and first:
            t = await self.tab(session)
            if first.isdecimal():
                await sleep(min(int(first), 15_000))
                return "✓", {}
            what, end = first.removeprefix("--text=").casefold(), time.monotonic() + 15
            while what not in (await t.text()).casefold():
                if time.monotonic() > end:
                    raise Failure("That text did not appear within 15 seconds.")
                await sleep(200)
            return "✓ It is there.", {}
        if verb == "scroll" and first:
            px = int(rest[1]) if len(rest) > 1 and rest[1].isdecimal() else 700
            t = await self.tab(session)
            at = await t.ask(None, "scroll", -px if first == "up" else px)
            await sleep(150)  # more may load now
            return f"✓ {at}", {}
        if verb in ("back", "forward", "reload"):
            t = await self.tab(session)
            before = t.loads
            if (verb == "back" and not t.web.can_go_back()) or (verb == "forward" and not t.web.can_go_forward()):
                raise Failure("There is no page to go to.")
            {"back": t.web.go_back, "forward": t.web.go_forward, "reload": t.web.reload}[verb]()
            await t.settle(before)
            return await self.page(t), {}
        if verb == "tab" and first == "list":
            mine, now = [t for t in self.tabs if t.session == session], self.current.get(session)
            data = [
                {"tabId": t.id, "title": t.title, "url": t.url, "active": t.id == now, "openedBySession": True}
                for t in mine
            ]
            lines = [f"{'→' if t.id == now else ' '} [{t.id}] {t.title} - {t.url}" for t in mine]
            return "\n".join(lines) or "No page is open.", {"tabs": data}
        if verb == "tab" and first == "close":
            self.close(await self.tab(session))
            return "✓ Closed.", {}
        if verb == "tab" and first:
            if not any(t.session == session and t.id == first for t in self.tabs):
                raise Failure(f"There is no tab {first}.")
            self.current[session] = first
            return await self.page(await self.tab(session)), {}
        if verb == "press" and first:

            async def press(t):
                await t.ask(await self.focused(t), "press", first)

            return await self.act(session, press), {}
        if verb in ("click", "fill", "select", "check", "uncheck") and first:

            async def do(t):
                n, frame = t.element(first)
                await t.ask(frame, "act", verb, n, rest[1] if len(rest) > 1 else "")

            return await self.act(session, do), {}
        if verb == "get" and first:
            return "", await self.get(first, rest, session)
        if verb == "screenshot" and first:
            q = rest[rest.index("--screenshot-quality") + 1] if "--screenshot-quality" in rest[:-1] else "75"
            picture = await (await self.tab(session)).picture(int(q) if q.isdecimal() else 75)
            Path(first).write_bytes(picture)
            return "✓", {}
        if verb == "close":
            for t in [t for t in self.tabs if t.session == session]:
                self.close(t)
            return "✓", {}
        if verb == "quiet":
            for t in self.tabs:
                t.quiet()
            return "", {}
        if verb == "sleep":
            for t in [t for t in self.tabs if t.session == session]:
                await t.sleep()
            return "", {}
        raise Failure("that is not a browser step")

    async def get(self, what, rest, session):
        t = await self.tab(session)
        if what == "url":
            return {"url": t.url}
        if what == "title":
            return {"title": t.title}
        if what == "facts":
            n, frame = t.element(rest[1] if len(rest) > 1 else "")
            return {"facts": await t.ask(frame, "facts", n) or {}}
        if what == "focus-facts":
            return {"facts": await t.ask(await self.focused(t), "facts", 0) or {}}
        raise Failure("that is not a browser step")

    async def focused(self, t):
        """The embedded page that has the keyboard; None is the page itself."""
        try:
            if await t.call("return document.activeElement ? document.activeElement.tagName : ''") != "IFRAME":
                return None
        except Failure:
            return None
        for f in list(t.frames):
            try:
                if await f.call("focused"):
                    return f
            except Failure:
                pass
        return None

    async def act(self, session, what):
        """Does something, then says what is different."""
        t = await self.tab(session)
        before, loads, count = set(await t.look()), t.loads, len(self.tabs)
        await what(t)
        await t.settle(loads)
        if len(self.tabs) > count and (new := self.tabs[-1]).session == session and new is not t:
            await new.loaded(0)
            return f"{self.notes(t)}It opened in a new tab, {new.id}.\n{await self.page(new)}"
        if t not in self.tabs:
            return "✓ The page closed itself."
        if t.loads != loads:
            return self.notes(t) + await self.page(t)
        new = [x for x in await t.look() if x not in before]
        changes = "changes:\n" + "\n".join("+ " + x for x in new) if new else "No control changed."
        return "✓\n" + self.notes(t) + changes

    def notes(self, t):
        said, t.notes = t.notes[-5:], []
        return "".join(x + "\n" for x in said)

    async def page(self, t):
        lines = await t.look()
        return f"✓ {cut(t.title, 200)}\n  {cut(t.url, 500)}\n{self.notes(t)}{listed(lines)}"

    async def read(self, urls, most, session):
        """Several pages at once, in tabs that close again."""
        back = self.current.get(session)
        reading = [(u, self.new_tab(session)) for u in urls]
        self.current[session] = back

        async def one(u, t):
            if t is None:
                return "Too many pages are open."
            try:
                await t.open(u)
                return f"{t.title}\n{cut(await t.text(), most)}"
            except Failure as e:
                return str(e)

        jobs = [(u, start(one(u, t))) for u, t in reading]
        out = [f"## {u}\n{await j}" for u, j in jobs]
        for _, t in reading:
            if t is not None:
                self.close(t)
        self.current[session] = back
        return "\n\n".join(out)

    # ------------------------------ moving to the other engine, and session sign-ins
    async def all_cookies(self):
        c = self.cookies
        return await asked(lambda cb: c.get_all_cookies(None, cb), c.get_all_cookies_finish) or []

    def bare(self):
        return WebKit2.WebView(web_context=self.context, settings=self.settings)

    async def at(self, origin, web, body, **arguments):
        """Runs on an empty page of that address. Nothing is asked of the website."""
        web.load_html("<!doctype html>", origin + "/")
        for _ in range(300):
            await sleep(10)
            if not web.is_loading() and origin_of(web.get_uri()) == origin_of(origin):
                break
        try:
            return await javascript(web, body, **arguments)
        except Failure:
            return None

    async def dump(self, script, only=None):
        """`only`: the addresses whose storage is wanted; None is all of them."""
        web, storage = self.bare(), {}
        for o in self.origins if only is None else only:
            if s := await self.at(o, web, f"return await {script.strip()}.dump()"):
                storage[o] = s
        web.destroy()
        return {"cookies": [neutral(c) for c in await self.all_cookies()], "storage": storage}

    async def load(self, data, script):
        """`drop` missing: the cookies become exactly these. Else these are added, and only those in `drop` go."""
        cookies, c = data.get("cookies") or [], self.cookies
        keep = {
            (x.get("name"), x.get("domain") or urlsplit(x.get("url") or "").hostname, x.get("path")) for x in cookies
        }
        drop = None if data.get("drop") is None else {tuple(x) for x in data["drop"]}
        for x in await self.all_cookies():
            who = x.get_name(), x.get_domain(), x.get_path()
            if (who in drop) if drop is not None else (who not in keep):
                await asked(lambda cb, x=x: c.delete_cookie(x, None, cb), c.delete_cookie_finish)
        await self.put(cookies)
        web = self.bare()
        for o, kept in (data.get("storage") or {}).items():
            if not origin_of(o):
                continue
            await self.at(o, web, f"return await {script.strip()}.load(JSON.parse(kept))", kept=json.dumps(kept))
            if o not in self.origins:
                self.origins.append(o)
        web.destroy()
        self.write("origins.json", self.origins)

    def changed(self):
        """Sign-ins "until the browser closes" would be lost each time it closes to save memory."""
        if self.soon:
            GLib.source_remove(self.soon)

        def now():
            self.soon = 0
            start(self.remember())
            return False

        self.soon = GLib.timeout_add(500, now)

    async def remember(self):
        left = [n for n in map(neutral, await self.all_cookies()) if "expires" not in n]
        (self.folder / "webkit-session.json").unlink(missing_ok=True)
        if left:
            self.write("webkit-session.json", left)

    async def recall(self):
        try:
            kept = json.loads((self.folder / "webkit-session.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        await self.put(kept)

    async def put(self, cookies):
        """Sign-ins the user picked in the wizard."""
        done, m = 0, self.cookies
        for c in cookies:
            host = c.get("domain") or urlsplit(c.get("url") or "").hostname
            if not isinstance(c.get("name"), str) or not isinstance(c.get("value"), str) or not host:
                continue
            k = Soup.Cookie.new(c["name"], c["value"], host, c.get("path") or "/", -1)
            k.set_secure(c.get("secure") is True)
            k.set_http_only(c.get("httpOnly") is True)
            if isinstance(c.get("expires"), int | float):
                k.set_expires(GLib.DateTime.new_from_unix_utc(int(c["expires"])))
            same = {"Lax": Soup.SameSitePolicy.LAX, "Strict": Soup.SameSitePolicy.STRICT}
            k.set_same_site_policy(same.get(c.get("sameSite"), Soup.SameSitePolicy.NONE))
            try:
                await asked(lambda cb, k=k: m.add_cookie(k, None, cb), m.add_cookie_finish)
                done += 1
            except GLib.Error:
                pass
        return done


def listed(lines):
    return "\n".join("- " + x for x in lines) or "No controls on this page."


def neutral(c):
    """The same shape as in src/colleo/browser/bridge.py."""
    out = {
        "name": c.get_name(), "value": c.get_value(), "path": c.get_path(),
        "secure": c.get_secure(), "httpOnly": c.get_http_only(),
    }  # fmt: skip
    if c.get_domain().startswith("."):
        out["domain"] = c.get_domain()
    else:
        out["url"] = f"{'https' if c.get_secure() else 'http'}://{c.get_domain()}{c.get_path()}"
    if e := c.get_expires():
        out["expires"] = e.to_unix()
    same = {Soup.SameSitePolicy.LAX: "Lax", Soup.SameSitePolicy.STRICT: "Strict"}.get(c.get_same_site_policy())
    if same or c.get_secure():
        out["sameSite"] = same or "None"
    return out


def boxed():
    """WebKit's own sandbox needs bubblewrap, and a system that lets it work. Where it
    cannot, WebKit would end instead of showing a page."""
    try:
        for exe in ("/usr/bin/xdg-dbus-proxy", "/usr/bin/bwrap"):
            os.stat(exe)
        test = [
            "/usr/bin/bwrap",
            "--unshare-all",
            "--ro-bind",
            "/",
            "/",
            "--proc",
            "/proc",
            "--dev",
            "/dev",
            "/bin/true",
        ]
        return subprocess.run(test, stdin=subprocess.DEVNULL, capture_output=True, timeout=5).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


async def answer(browser, r):
    try:
        if isinstance(r.get("cookies"), list):
            return {"success": True, "data": {"count": await browser.put(r["cookies"])}}
        if isinstance(r.get("dump"), str):
            return {"success": True, "data": await browser.dump(r["dump"], r.get("only"))}
        if isinstance(r.get("load"), dict) and isinstance(r.get("script"), str):
            await browser.load(r["load"], r["script"])
            return {"success": True}
        text, data = await browser.run(str(r.get("session") or ""), [str(x) for x in r.get("argv") or []])
        return {"success": True, "text": text, "data": data}
    except Failure as e:
        return {"success": False, "error": str(e)}
    except (GLib.Error, OSError, ValueError) as e:
        return {"success": False, "error": getattr(e, "message", None) or str(e)}


def listen(path, browser):
    """One JSON line in, one out, per connection."""
    path.unlink(missing_ok=True)
    s = socket.socket(socket.AF_UNIX)
    s.bind(str(path))  # only the user can open it (umask)
    s.listen(32)

    def serve(c):
        with c, c.makefile("rwb") as f:
            try:
                r = json.loads(f.readline())
            except ValueError:
                return
            if not isinstance(r, dict):
                return
            done, out = threading.Event(), []

            def begin():
                job = start(answer(browser, r))

                def ready():
                    out.append(job.value if job.error is None else {"success": False, "error": str(job.error)})
                    done.set()

                if job.done:
                    ready()
                else:
                    job.wake = ready
                return False

            GLib.idle_add(begin)
            done.wait()
            try:
                f.write(json.dumps(out[0]).encode() + b"\n")
            except OSError:
                pass  # it no longer waits

    def accept():
        while True:
            threading.Thread(target=serve, args=(s.accept()[0],), daemon=True).start()

    threading.Thread(target=accept, daemon=True).start()


def main():
    given, options, addresses = sys.argv[1:], {}, []
    while given:
        a = given.pop(0)
        if a.startswith("--") and given:
            options[a[2:]] = given.pop(0)
        else:
            addresses.append(a)
    folder, how, store = options.get("folder"), options.get("how"), options.get("store") or ""
    if not re.fullmatch(r"[0-9A-Fa-f-]{36}", store) or not folder or how not in (HIDDEN, SHOWN, SIGN_IN):
        sys.exit("error: --folder, --store and --how are needed")
    GLib.set_prgname("ai.colleo.app")
    if not Gtk.init_check()[0]:
        sys.exit("error: no screen")
    browser = Browser(how, store, folder)
    try:
        gi.require_version("GLibUnix", "2.0")
        from gi.repository import GLibUnix

        on_signal = GLibUnix.signal_add
    except (ImportError, ValueError, AttributeError):  # before GLib 2.80 or so
        on_signal = GLib.unix_signal_add
    on_signal(GLib.PRIORITY_HIGH, signal.SIGTERM, browser.leave)

    async def begin():
        await browser.recall()
        if how != HIDDEN:
            for a in addresses or ["about:blank"]:
                if t := browser.new_tab("user"):
                    t.web.load_uri(a)
        if how != SIGN_IN:  # nobody can steer it while the user types a password
            listen(Path(folder) / "webkit.sock", browser)
        print("ready", flush=True)

    start(begin())
    Gtk.main()


if __name__ == "__main__":
    main()
