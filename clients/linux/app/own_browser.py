#!/usr/bin/python3 -I
"""A plain browser window for Colleo's own screen (clients/linux/src/own.rs), where the
user's browser can not run: a snap runs only in the user's session, and Ubuntu's Firefox
is one. The user's sign-ins are not in it.

    own_browser.py FOLDER [ADDRESS]
"""

import os
import sys
from pathlib import Path
from urllib.parse import quote_plus, urlsplit

os.environ.setdefault("WEBKIT_DISABLE_DMABUF_RENDERER", "1")
os.umask(0o077)

import gi  # noqa: E402

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
gi.require_version("WebKit2", "4.1")
from gi.repository import Gdk, GLib, Gtk, WebKit2  # noqa: E402

SEARCH = "https://duckduckgo.com/?q="


def address(text):
    """What the user of the address field means: a page, or words to search for."""
    text = text.strip()
    if urlsplit(text).scheme in ("http", "https", "about"):
        return text
    if " " not in text and ("." in text.strip(".") or text.split(":")[0] == "localhost"):
        return ("http://" if text.split(":")[0].split("/")[0] == "localhost" else "https://") + text
    return SEARCH + quote_plus(text)


def free(folder, name):
    """A name in the folder that no file has yet."""
    name = Path(name).name or "download"
    path, n = folder / name, 1
    while path.exists():
        path, n = folder / f"{Path(name).stem} ({n}){Path(name).suffix}", n + 1
    return path


class Window(Gtk.Window):
    def __init__(self, folder):
        super().__init__(title="Colleo Browser")
        self.set_default_size(1200, 800)
        data = WebKit2.WebsiteDataManager(
            base_data_directory=str(folder / "data"), base_cache_directory=str(folder / "cache")
        )
        context = WebKit2.WebContext.new_with_website_data_manager(data)
        context.get_cookie_manager().set_persistent_storage(
            str(folder / "cookies.sqlite"), WebKit2.CookiePersistentStorage.SQLITE
        )
        context.connect("download-started", self.download)
        self.view = view = WebKit2.WebView.new_with_context(context)
        policy = WebKit2.HardwareAccelerationPolicy.NEVER
        view.get_settings().set_hardware_acceleration_policy(policy)
        self.entry = Gtk.Entry(hexpand=True, placeholder_text="Address or words to search for")
        self.entry.get_accessible().set_name("Address")
        self.entry.connect("activate", lambda e: view.load_uri(address(e.get_text())))
        bar = Gtk.Box(spacing=6, margin=6)
        for icon, name, act in (
            ("go-previous-symbolic", "Back", view.go_back),
            ("go-next-symbolic", "Forward", view.go_forward),
            ("view-refresh-symbolic", "Reload", view.reload),
        ):
            b = Gtk.Button.new_from_icon_name(icon, Gtk.IconSize.BUTTON)
            b.set_tooltip_text(name)
            b.get_accessible().set_name(name)
            b.connect("clicked", lambda _b, act=act: act())
            bar.add(b)
        bar.add(self.entry)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.add(bar)
        box.pack_start(view, True, True, 0)
        self.add(box)
        view.connect("notify::uri", lambda v, _: self.entry.is_focus() or self.entry.set_text(v.get_uri() or ""))
        view.connect("notify::title", lambda v, _: self.set_title(v.get_title() or "Colleo Browser"))
        view.connect("load-changed", self.loaded)
        view.connect("create", self.another)
        self.connect("key-press-event", self.key)
        self.connect("destroy", Gtk.main_quit)

    def loaded(self, view, what):
        if what == WebKit2.LoadEvent.COMMITTED:
            self.entry.set_text(view.get_uri() or "")
            view.grab_focus()

    def another(self, view, action):
        """A link for a new window opens here: there is one window."""
        view.load_request(action.get_request())

    def download(self, _context, download):
        def where(d, name):
            folder = Path(GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DOWNLOAD) or Path.home())
            d.set_destination(free(folder, name).as_uri())
            return True

        download.connect("decide-destination", where)

    def key(self, _w, e):
        ctrl, alt = e.state & Gdk.ModifierType.CONTROL_MASK, e.state & Gdk.ModifierType.MOD1_MASK
        name = Gdk.keyval_name(e.keyval)
        if ctrl and name == "l":
            self.entry.grab_focus()
        elif ctrl and name == "r" or name == "F5":
            self.view.reload()
        elif alt and name == "Left":
            self.view.go_back()
        elif alt and name == "Right":
            self.view.go_forward()
        else:
            return False
        return True


if __name__ == "__main__":
    home = Path(sys.argv[1])
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    GLib.set_prgname("colleo-own-browser")
    window = Window(home)
    window.show_all()
    if len(sys.argv) > 2:
        window.view.load_uri(address(sys.argv[2]))
    else:
        window.entry.grab_focus()
    Gtk.main()
