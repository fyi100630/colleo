//! What a window manager does, for Colleo's own screen (`own`): an app's window
//! fills it, a dialog stands in the middle, the newest has the keyboard. There
//! are no title bars: apps of today bring theirs.

use x11rb::connection::Connection;
use x11rb::protocol::Event;
use x11rb::protocol::xproto::{
    AtomEnum, ChangeWindowAttributesAux, ClientMessageEvent, ConfigureWindowAux, ConnectionExt as _, CreateWindowAux,
    EventMask, InputFocus, PropMode, StackMode, Window, WindowClass,
};
use x11rb::rust_connection::RustConnection;
use x11rb::wrapper::ConnectionExt as _;

use crate::own::SIZE;
use crate::x11::X11;

fn e<E: std::fmt::Display>(err: E) -> String {
    format!("Colleo's own screen: {err}")
}

x11rb::atom_manager! {
    Atoms: AtomsCookie {
        _NET_SUPPORTED, _NET_SUPPORTING_WM_CHECK, _NET_WM_NAME, _NET_CLIENT_LIST, _NET_CLIENT_LIST_STACKING,
        _NET_ACTIVE_WINDOW, _NET_WORKAREA, _NET_NUMBER_OF_DESKTOPS, _NET_CURRENT_DESKTOP, _NET_DESKTOP_GEOMETRY,
        _NET_DESKTOP_VIEWPORT, _NET_CLOSE_WINDOW, _NET_WM_STATE, _NET_WM_STATE_FULLSCREEN,
        _NET_WM_STATE_MAXIMIZED_VERT, _NET_WM_STATE_MAXIMIZED_HORZ, _NET_WM_WINDOW_TYPE,
        _NET_WM_WINDOW_TYPE_NORMAL, _GTK_FRAME_EXTENTS, WM_PROTOCOLS, WM_DELETE_WINDOW, WM_TAKE_FOCUS,
        WM_STATE, WM_NORMAL_HINTS, UTF8_STRING,
    }
}

struct Keeper {
    c: RustConnection,
    root: Window,
    a: Atoms,
    /// The app windows, the one on top last.
    shown: Vec<Window>,
}

/// Look after the windows from a thread of its own, until the screen is gone.
pub fn keep(x: X11) -> Result<(), String> {
    let (c, root) = x.into_parts();
    let a = Atoms::new(&c).map_err(e)?.reply().map_err(e)?;
    let events = EventMask::SUBSTRUCTURE_REDIRECT | EventMask::SUBSTRUCTURE_NOTIFY;
    let ask = ChangeWindowAttributesAux::new().event_mask(events);
    c.change_window_attributes(root, &ask).map_err(e)?.check().map_err(e)?;
    let mut keeper = Keeper {
        c,
        root,
        a,
        shown: Vec::new(),
    };
    keeper.introduce().map_err(e)?;
    std::thread::Builder::new()
        .name("colleo-own-windows".into())
        .spawn(move || {
            while let Ok(event) = keeper.c.wait_for_event() {
                // A window can be gone before its event is read: that is no error of the screen.
                let _ = keeper.hear(event);
                if keeper.c.flush().is_err() {
                    return;
                }
            }
        })
        .map_err(e)?;
    Ok(())
}

type Done = Result<(), Box<dyn std::error::Error>>;

impl Keeper {
    fn introduce(&mut self) -> Done {
        let (c, a, root) = (&self.c, &self.a, self.root);
        let me = c.generate_id()?;
        let aux = CreateWindowAux::new().override_redirect(1);
        c.create_window(0, me, root, -1, -1, 1, 1, 0, WindowClass::INPUT_ONLY, 0, &aux)?;
        for w in [me, root] {
            c.change_property32(
                PropMode::REPLACE,
                w,
                a._NET_SUPPORTING_WM_CHECK,
                AtomEnum::WINDOW,
                &[me],
            )?;
        }
        c.change_property8(PropMode::REPLACE, me, a._NET_WM_NAME, a.UTF8_STRING, b"Colleo")?;
        let can = [
            a._NET_SUPPORTED,
            a._NET_SUPPORTING_WM_CHECK,
            a._NET_CLIENT_LIST,
            a._NET_CLIENT_LIST_STACKING,
            a._NET_ACTIVE_WINDOW,
            a._NET_WORKAREA,
            a._NET_CLOSE_WINDOW,
            a._NET_WM_STATE,
            a._NET_WM_STATE_FULLSCREEN,
            a._NET_WM_STATE_MAXIMIZED_VERT,
            a._NET_WM_STATE_MAXIMIZED_HORZ,
            a._GTK_FRAME_EXTENTS, // GTK then says how wide its shadow is
        ];
        c.change_property32(PropMode::REPLACE, root, a._NET_SUPPORTED, AtomEnum::ATOM, &can)?;
        let [w, h] = SIZE.map(u32::from);
        for (prop, value) in [
            (a._NET_NUMBER_OF_DESKTOPS, &[1][..]),
            (a._NET_CURRENT_DESKTOP, &[0]),
            (a._NET_DESKTOP_GEOMETRY, &[w, h]),
            (a._NET_DESKTOP_VIEWPORT, &[0, 0]),
            (a._NET_WORKAREA, &[0, 0, w, h]),
        ] {
            c.change_property32(PropMode::REPLACE, root, prop, AtomEnum::CARDINAL, value)?;
        }
        // Plain grey as long as nothing is open.
        let grey = ChangeWindowAttributesAux::new().background_pixel(0x0080_8080);
        self.c.change_window_attributes(self.root, &grey)?;
        self.c.clear_area(false, self.root, 0, 0, 0, 0)?;
        self.tell()?;
        self.c.flush()?;
        Ok(())
    }

    fn hear(&mut self, event: Event) -> Done {
        match event {
            Event::MapRequest(m) => self.show(m.window)?,
            Event::ConfigureRequest(r) => {
                let mut aux = ConfigureWindowAux::from_configure_request(&r);
                if self.shown.contains(&r.window) && self.fills(r.window)? {
                    aux = aux.x(0).y(0).width(u32::from(SIZE[0])).height(u32::from(SIZE[1]));
                }
                self.c.configure_window(r.window, &aux)?;
            }
            Event::UnmapNotify(u) => self.gone(u.window)?,
            Event::DestroyNotify(d) => self.gone(d.window)?,
            Event::ClientMessage(m) if m.type_ == self.a._NET_ACTIVE_WINDOW => {
                if self.shown.contains(&m.window) {
                    self.front(m.window)?;
                }
            }
            Event::ClientMessage(m) if m.type_ == self.a._NET_CLOSE_WINDOW => {
                self.say(m.window, self.a.WM_DELETE_WINDOW)?;
            }
            Event::ClientMessage(m) if m.type_ == self.a._NET_WM_STATE => {
                let [act, one, two, ..] = m.data.as_data32();
                if one == self.a._NET_WM_STATE_FULLSCREEN || two == self.a._NET_WM_STATE_FULLSCREEN {
                    // It has the whole screen already; it only wants to hear so.
                    let on = act == 1 || (act == 2 && !self.is(m.window, self.a._NET_WM_STATE_FULLSCREEN)?);
                    self.state(m.window, on)?;
                }
            }
            _ => {}
        }
        Ok(())
    }

    fn numbers(&self, w: Window, prop: u32) -> Result<Vec<u32>, Box<dyn std::error::Error>> {
        let r = self.c.get_property(false, w, prop, AtomEnum::ANY, 0, 64)?.reply()?;
        Ok(r.value32().map(Iterator::collect).unwrap_or_default())
    }

    fn is(&self, w: Window, state: u32) -> Result<bool, Box<dyn std::error::Error>> {
        Ok(self.numbers(w, self.a._NET_WM_STATE)?.contains(&state))
    }

    /// Whether it gets the whole screen: an app's own window that can grow.
    fn fills(&self, w: Window) -> Result<bool, Box<dyn std::error::Error>> {
        if !self.numbers(w, AtomEnum::WM_TRANSIENT_FOR.into())?.is_empty() {
            return Ok(false);
        }
        let kind = self.numbers(w, self.a._NET_WM_WINDOW_TYPE)?;
        let hints = self.numbers(w, self.a.WM_NORMAL_HINTS)?;
        Ok(kind.first().is_none_or(|k| *k == self.a._NET_WM_WINDOW_TYPE_NORMAL) && can_grow(&hints))
    }

    fn show(&mut self, w: Window) -> Done {
        let [sw, sh] = SIZE.map(i32::from);
        let watch = ChangeWindowAttributesAux::new().event_mask(EventMask::PROPERTY_CHANGE);
        self.c.change_window_attributes(w, &watch)?;
        let size = if self.fills(w)? {
            self.state(w, false)?;
            [0, 0, sw, sh]
        } else {
            let g = self.c.get_geometry(w)?.reply()?;
            // One that is larger than the screen shows its top left corner.
            middle([sw, sh], [i32::from(g.width), i32::from(g.height)])
        };
        let aux = ConfigureWindowAux::new().x(size[0]).y(size[1]);
        let aux = aux.width(size[2] as u32).height(size[3] as u32).border_width(0);
        self.c.configure_window(w, &aux)?;
        let normal = [1, x11rb::NONE];
        self.c
            .change_property32(PropMode::REPLACE, w, self.a.WM_STATE, self.a.WM_STATE, &normal)?;
        self.c.map_window(w)?;
        self.front(w)
    }

    /// Say what it is: over the whole screen, and `full` without its own bars.
    fn state(&self, w: Window, full: bool) -> Done {
        let a = &self.a;
        let mut is = vec![a._NET_WM_STATE_MAXIMIZED_VERT, a._NET_WM_STATE_MAXIMIZED_HORZ];
        if full {
            is.push(a._NET_WM_STATE_FULLSCREEN);
        }
        self.c
            .change_property32(PropMode::REPLACE, w, a._NET_WM_STATE, AtomEnum::ATOM, &is)?;
        Ok(())
    }

    fn front(&mut self, w: Window) -> Done {
        self.shown.retain(|s| *s != w);
        self.shown.push(w);
        self.c
            .configure_window(w, &ConfigureWindowAux::new().stack_mode(StackMode::ABOVE))?;
        self.c
            .set_input_focus(InputFocus::POINTER_ROOT, w, x11rb::CURRENT_TIME)?;
        self.say(w, self.a.WM_TAKE_FOCUS)?;
        self.tell()
    }

    fn gone(&mut self, w: Window) -> Done {
        let was_front = self.shown.last() == Some(&w);
        self.shown.retain(|s| *s != w);
        match self.shown.last() {
            Some(next) if was_front => self.front(*next),
            _ => self.tell(),
        }
    }

    /// A message of the window protocols, to a window that knows it.
    fn say(&self, w: Window, what: u32) -> Done {
        if self.numbers(w, self.a.WM_PROTOCOLS)?.contains(&what) {
            let m = ClientMessageEvent::new(32, w, self.a.WM_PROTOCOLS, [what, x11rb::CURRENT_TIME, 0, 0, 0]);
            self.c.send_event(false, w, EventMask::NO_EVENT, m)?;
        }
        Ok(())
    }

    /// The list of windows and the one in front, for the apps and for Colleo.
    fn tell(&self) -> Done {
        let front = self.shown.last().copied().unwrap_or(x11rb::NONE);
        let a = &self.a;
        for (prop, list) in [
            (a._NET_CLIENT_LIST, self.shown.as_slice()),
            (a._NET_CLIENT_LIST_STACKING, &self.shown),
            (a._NET_ACTIVE_WINDOW, &[front]),
        ] {
            self.c
                .change_property32(PropMode::REPLACE, self.root, prop, AtomEnum::WINDOW, list)?;
        }
        Ok(())
    }
}

/// By WM_NORMAL_HINTS: not when its smallest and its largest size are the same.
fn can_grow(hints: &[u32]) -> bool {
    const SMALLEST: u32 = 1 << 4;
    const LARGEST: u32 = 1 << 5;
    match hints {
        [flags, _, _, _, _, w0, h0, w1, h1, ..] if flags & SMALLEST != 0 && flags & LARGEST != 0 => w1 > w0 && h1 > h0,
        _ => true,
    }
}

fn middle([sw, sh]: [i32; 2], [w, h]: [i32; 2]) -> [i32; 4] {
    [((sw - w) / 2).max(0), ((sh - h) / 2).max(0), w.max(1), h.max(1)]
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_window_of_one_size_is_left_as_it_is() {
        let hints = |w1, h1| [1 << 4 | 1 << 5, 0, 0, 0, 0, 300, 200, w1, h1, 0, 0];
        assert!(!can_grow(&hints(300, 200)));
        assert!(can_grow(&hints(5000, 5000)));
        assert!(can_grow(&[]), "it says nothing");
    }

    #[test]
    fn a_dialog_stands_in_the_middle_and_its_corner_is_never_lost() {
        assert_eq!(middle([1440, 900], [400, 300]), [520, 300, 400, 300]);
        assert_eq!(middle([1440, 900], [2000, 1000]), [0, 0, 2000, 1000]);
    }
}
