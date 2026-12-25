//! X11 backends (Linux only): the window list, full-screen capture from the
//! root window, Private-mode capture from the target's own window pixmaps
//! (Composite), XTest input for drive mode and the XInput2 monitor.
//!
//! Never run on real Linux by its author: built and cross-checked from macOS
//! (`cargo check --target x86_64-unknown-linux-gnu`); the Xvfb end-to-end test
//! (`clients/linux/scripts/e2e.sh`) exercises it on a Linux runner.

use std::cell::RefCell;
use std::collections::{HashMap, HashSet};
use std::sync::mpsc::Sender;
use std::time::Instant;

use colleo_client_core::backend::{Capture, Frame};
use colleo_client_core::privacy::{CapturePlan, ProcessProbe, TargetBinding, WindowInfo};
use colleo_client_core::protocol::DisplayInfo;
use x11rb::connection::{Connection, RequestConnection};
use x11rb::protocol::Event;
use x11rb::protocol::composite::{self, ConnectionExt as _};
use x11rb::protocol::damage::{self, ConnectionExt as _};
use x11rb::protocol::randr::ConnectionExt as _;
use x11rb::protocol::xinput::{self, ConnectionExt as _};
use x11rb::protocol::xproto::{
    self, AtomEnum, ChangeWindowAttributesAux, ConnectionExt as _, EventMask, GrabMode, ImageFormat, ImageOrder,
    MapState, Window,
};
use x11rb::protocol::xtest::ConnectionExt as _;
use x11rb::rust_connection::{DefaultStream, RustConnection};
use x11rb::wrapper::ConnectionExt as _;

use crate::atspi::{Layout, Placed};
use crate::hotkeys::{Bindings, Pressed};
use crate::input::{self, Op};
use crate::keysyms;
use crate::monitor;
use crate::pixels::{self, Canvas, PixelFormat};
use crate::proc::ProcProbe;
use crate::secure::{self, Mask};
use crate::target::Candidate;
use crate::windows::{self, Owned, PaintTracker, X11Window};

fn e<E: std::fmt::Display>(err: E) -> String {
    format!("x11: {err}")
}

struct Atoms {
    client_list_stacking: u32,
    client_list: u32,
    active: u32,
    wm_pid: u32,
    wm_state: u32,
    wm_state_hidden: u32,
    wm_name: u32,
    frame_extents: u32,
}

/// One X connection with what every backend needs from it.
pub struct X11 {
    conn: RustConnection,
    screen: usize,
    root: Window,
    atoms: Atoms,
}

impl X11 {
    pub fn connect() -> Result<X11, String> {
        let (conn, screen) = RustConnection::connect(None).map_err(e)?;
        X11::over(conn, screen)
    }

    /// Colleo's own screen: with its key, as the user's says nothing of it.
    pub fn at(place: &crate::own::Place) -> Result<X11, String> {
        use x11rb::reexports::x11rb_protocol::parse_display::parse_display;
        let parsed = parse_display(Some(&place.display)).map_err(e)?;
        let stream = parsed
            .connect_instruction()
            .find_map(|to| DefaultStream::connect(&to).ok())
            .ok_or("x11: Colleo's own screen does not answer")?
            .0;
        let key = b"MIT-MAGIC-COOKIE-1".to_vec();
        let conn = RustConnection::connect_to_stream_with_auth_info(stream, 0, key, place.cookie.clone()).map_err(e)?;
        X11::over(conn, 0)
    }

    /// The connection itself, for who keeps the windows there.
    pub fn into_parts(self) -> (RustConnection, Window) {
        (self.conn, self.root)
    }

    fn over(conn: RustConnection, screen: usize) -> Result<X11, String> {
        let root = conn.setup().roots[screen].root;
        let atom = |name: &[u8]| -> Result<u32, String> {
            Ok(conn.intern_atom(false, name).map_err(e)?.reply().map_err(e)?.atom)
        };
        let atoms = Atoms {
            client_list_stacking: atom(b"_NET_CLIENT_LIST_STACKING")?,
            client_list: atom(b"_NET_CLIENT_LIST")?,
            active: atom(b"_NET_ACTIVE_WINDOW")?,
            wm_pid: atom(b"_NET_WM_PID")?,
            wm_state: atom(b"_NET_WM_STATE")?,
            wm_state_hidden: atom(b"_NET_WM_STATE_HIDDEN")?,
            wm_name: atom(b"_NET_WM_NAME")?,
            frame_extents: atom(b"_GTK_FRAME_EXTENTS")?,
        };
        Ok(X11 {
            conn,
            screen,
            root,
            atoms,
        })
    }

    fn prop32(&self, w: Window, prop: u32, kind: impl Into<u32>, max: u32) -> Vec<u32> {
        self.conn
            .get_property(false, w, prop, kind.into(), 0, max)
            .ok()
            .and_then(|c| c.reply().ok())
            .and_then(|r| r.value32().map(|v| v.collect()))
            .unwrap_or_default()
    }

    /// Top-level ancestor (child of the root) of `w`.
    fn frame_of(&self, mut w: Window) -> Option<Window> {
        for _ in 0..32 {
            let tree = self.conn.query_tree(w).ok()?.reply().ok()?;
            if tree.parent == self.root || tree.parent == x11rb::NONE {
                return Some(w);
            }
            w = tree.parent;
        }
        None
    }

    fn describe(&self, id: Window) -> Option<X11Window> {
        let attrs = self.conn.get_window_attributes(id).ok()?.reply().ok()?;
        let geo = self.conn.get_geometry(id).ok()?.reply().ok()?;
        let at = self
            .conn
            .translate_coordinates(id, self.root, 0, 0)
            .ok()?
            .reply()
            .ok()?;
        let frame = self.frame_of(id)?;
        let offset = if frame == id {
            [0, 0]
        } else {
            let o = self.conn.translate_coordinates(id, frame, 0, 0).ok()?.reply().ok()?;
            [o.dst_x as i32, o.dst_y as i32]
        };
        let pid = self
            .prop32(id, self.atoms.wm_pid, AtomEnum::CARDINAL, 1)
            .first()
            .copied();
        let hidden = self
            .prop32(id, self.atoms.wm_state, AtomEnum::ATOM, 64)
            .contains(&self.atoms.wm_state_hidden);
        Some(X11Window {
            id,
            frame,
            pid,
            rect: [at.dst_x as i32, at.dst_y as i32, geo.width as i32, geo.height as i32],
            offset,
            viewable: attrs.map_state == MapState::VIEWABLE,
            hidden,
        })
    }

    /// The window in front, on a screen whose window manager says so.
    pub fn front_window(&self) -> Option<Window> {
        let id = *self.prop32(self.root, self.atoms.active, AtomEnum::WINDOW, 1).first()?;
        (id != x11rb::NONE).then_some(id)
    }

    /// The windows there, the one in front last, each with the names of its app.
    pub fn named_windows(&self) -> Vec<(Window, Vec<String>)> {
        let all = self.prop32(self.root, self.atoms.client_list_stacking, AtomEnum::WINDOW, 256);
        let names = |w: Window| {
            let pid = self
                .prop32(w, self.atoms.wm_pid, AtomEnum::CARDINAL, 1)
                .first()
                .copied();
            let mut names = pid.map(crate::proc::names).unwrap_or_default();
            names.extend(self.class_names(w));
            names
        };
        all.into_iter().map(|w| (w, names(w))).collect()
    }

    /// The processes that are connected to this display. The server has them from
    /// the kernel, so no app can say it is another one.
    pub fn clients(&self) -> Result<Vec<u32>, String> {
        use x11rb::protocol::res::{ClientIdMask, ClientIdSpec, ConnectionExt as _};
        self.conn.res_query_version(1, 2).map_err(e)?.reply().map_err(e)?;
        let all = ClientIdSpec {
            client: 0,
            mask: ClientIdMask::LOCAL_CLIENT_PID,
        };
        let said = self.conn.res_query_client_ids(&[all]).map_err(e)?.reply().map_err(e)?;
        let mut pids: Vec<u32> = said.ids.iter().filter_map(|id| id.value.first().copied()).collect();
        pids.sort_unstable();
        pids.dedup();
        Ok(pids)
    }

    /// Ask the window manager to bring it to the front.
    pub fn activate(&self, w: Window) -> Result<(), String> {
        let ask = xproto::ClientMessageEvent::new(32, w, self.atoms.active, [2, 0, 0, 0, 0]);
        let to = EventMask::SUBSTRUCTURE_REDIRECT | EventMask::SUBSTRUCTURE_NOTIFY;
        self.conn.send_event(false, self.root, to, ask).map_err(e)?;
        self.conn.sync().map_err(e)
    }

    /// The process of the window in front.
    pub fn front(&self) -> Option<u32> {
        let id = *self.prop32(self.root, self.atoms.active, AtomEnum::WINDOW, 1).first()?;
        self.prop32(id, self.atoms.wm_pid, AtomEnum::CARDINAL, 1)
            .first()
            .copied()
    }

    /// The visible windows of `pid`, each without the shadow its app draws around it.
    pub fn placed(&self, pid: u32) -> Vec<Placed> {
        self.windows_of(pid).into_iter().map(|(_, p)| p).collect()
    }

    /// Wayland shares one window in a picture of `size`. For an app that speaks
    /// X11 there: how that picture shows its windows. None: it has none here.
    pub fn streamed(&self, pid: u32, size: [f64; 2]) -> Option<Layout> {
        let outer = |w: X11Window| {
            let at = self.conn.get_geometry(w.frame).ok()?.reply().ok()?;
            Some([at.x as i32, at.y as i32, at.width as i32, at.height as i32])
        };
        let windows = self.windows_of(pid).into_iter();
        Layout::of_one(windows.filter_map(|(w, p)| Some((outer(w)?, p))).collect(), size)
    }

    fn windows_of(&self, pid: u32) -> Vec<(X11Window, Placed)> {
        let mine = |w: &X11Window| w.pid == Some(pid) && w.viewable && !w.hidden;
        self.list()
            .into_iter()
            .filter(mine)
            .map(|w| {
                let shadow = self.prop32(w.id, self.atoms.frame_extents, AtomEnum::CARDINAL, 4);
                let [l, r, t, b] = <[u32; 4]>::try_from(shadow).unwrap_or_default().map(|v| v as i32);
                let placed = Placed {
                    title: self.title(w.id),
                    rect: [w.rect[0] + l, w.rect[1] + t, w.rect[2] - l - r, w.rect[3] - t - b],
                };
                (w, placed)
            })
            .collect()
    }

    fn title(&self, w: Window) -> String {
        let asked = self
            .conn
            .get_property(false, w, self.atoms.wm_name, AtomEnum::ANY, 0, 1024);
        let raw = asked.ok().and_then(|c| c.reply().ok()).map(|r| r.value);
        String::from_utf8_lossy(&raw.unwrap_or_default()).into_owned()
    }

    /// Managed windows bottom to top (`_NET_CLIENT_LIST_STACKING`, else
    /// `_NET_CLIENT_LIST`), plus override-redirect top-levels (menus,
    /// tooltips) that carry a pid. Without a window manager: the root's
    /// mapped children that carry a pid.
    pub fn list(&self) -> Vec<X11Window> {
        let mut ids = self.prop32(self.root, self.atoms.client_list_stacking, AtomEnum::WINDOW, 4096);
        if ids.is_empty() {
            ids = self.prop32(self.root, self.atoms.client_list, AtomEnum::WINDOW, 4096);
        }
        let managed = !ids.is_empty();
        let children = self
            .conn
            .query_tree(self.root)
            .ok()
            .and_then(|c| c.reply().ok())
            .map(|t| t.children)
            .unwrap_or_default();
        let mut seen: HashSet<Window> = ids.iter().copied().collect();
        for c in children {
            if seen.contains(&c) {
                continue;
            }
            let extra = if managed {
                self.conn
                    .get_window_attributes(c)
                    .ok()
                    .and_then(|a| a.reply().ok())
                    .is_some_and(|a| a.override_redirect)
            } else {
                true
            };
            if extra {
                ids.push(c);
                seen.insert(c);
            }
        }
        ids.into_iter()
            .filter_map(|id| self.describe(id))
            .filter(|w| w.pid.is_some())
            .collect()
    }

    /// Monitors from RandR, primary first; the whole screen without RandR.
    pub fn monitors(&self) -> Vec<[f64; 4]> {
        let mut out: Vec<(bool, [f64; 4])> = self
            .conn
            .randr_get_monitors(self.root, true)
            .ok()
            .and_then(|c| c.reply().ok())
            .map(|r| {
                r.monitors
                    .iter()
                    .map(|m| (m.primary, [m.x as f64, m.y as f64, m.width as f64, m.height as f64]))
                    .collect()
            })
            .unwrap_or_default();
        out.sort_by_key(|(primary, _)| !*primary);
        if out.is_empty() {
            let s = &self.conn.setup().roots[self.screen];
            out.push((true, [0.0, 0.0, s.width_in_pixels as f64, s.height_in_pixels as f64]));
        }
        out.into_iter().map(|(_, r)| r).collect()
    }

    fn format(&self, depth: u8, visual: u32) -> Result<PixelFormat, String> {
        let setup = self.conn.setup();
        let pf = setup
            .pixmap_formats
            .iter()
            .find(|f| f.depth == depth)
            .ok_or("no pixmap format for the depth")?;
        let v = setup
            .roots
            .iter()
            .flat_map(|s| s.allowed_depths.iter())
            .flat_map(|d| d.visuals.iter())
            .find(|v| v.visual_id == visual)
            .ok_or("unknown visual")?;
        Ok(PixelFormat {
            bits_per_pixel: pf.bits_per_pixel,
            red_mask: v.red_mask,
            green_mask: v.green_mask,
            blue_mask: v.blue_mask,
            lsb_first: setup.image_byte_order == ImageOrder::LSB_FIRST,
        })
    }

    fn scanline_pad(&self, depth: u8) -> u8 {
        self.conn
            .setup()
            .pixmap_formats
            .iter()
            .find(|f| f.depth == depth)
            .map(|f| f.scanline_pad)
            .unwrap_or(32)
    }

    /// One rectangle of a drawable as RGB.
    fn image(&self, drawable: u32, visual: u32, x: i16, y: i16, w: u16, h: u16) -> Result<Vec<u8>, String> {
        let r = self
            .conn
            .get_image(ImageFormat::Z_PIXMAP, drawable, x, y, w, h, !0)
            .map_err(e)?
            .reply()
            .map_err(e)?;
        let visual = if r.visual != x11rb::NONE { r.visual } else { visual };
        let f = self.format(r.depth, visual)?;
        let stride = pixels::x11_stride(w as u32, f.bits_per_pixel, self.scanline_pad(r.depth));
        pixels::to_rgb(&r.data, w as u32, h as u32, stride, f)
    }

    fn keyboard_map(&self) -> Result<(u8, u8, Vec<u32>), String> {
        let s = self.conn.setup();
        let (min, max) = (s.min_keycode, s.max_keycode);
        let r = self
            .conn
            .get_keyboard_mapping(min, max - min + 1)
            .map_err(e)?
            .reply()
            .map_err(e)?;
        Ok((min, r.keysyms_per_keycode, r.keysyms))
    }

    /// Keycodes whose first two columns hold `keysym`, with whether Shift is needed.
    fn keycodes_for(&self, keysym: u32) -> Result<Vec<(u8, bool)>, String> {
        let (min, per, syms) = self.keyboard_map()?;
        let per = per.max(1) as usize;
        let mut out = Vec::new();
        for (i, chunk) in syms.chunks(per).enumerate() {
            if chunk.first() == Some(&keysym) {
                out.push((min + i as u8, false));
            } else if chunk.get(1) == Some(&keysym) {
                out.push((min + i as u8, true));
            }
        }
        Ok(out)
    }

    /// The app instance in front and its name.
    pub fn active(&self, probe: &dyn ProcessProbe) -> (Option<TargetBinding>, Option<String>) {
        let Some(w) = self
            .prop32(self.root, self.atoms.active, AtomEnum::WINDOW, 1)
            .first()
            .copied()
            .filter(|w| *w != x11rb::NONE)
        else {
            return (None, None);
        };
        let Some(pid) = self
            .prop32(w, self.atoms.wm_pid, AtomEnum::CARDINAL, 1)
            .first()
            .copied()
        else {
            return (None, None);
        };
        let binding = probe
            .start_time(pid)
            .map(|start_time| TargetBinding { pid, start_time });
        (
            binding,
            self.class_names(w).pop().or_else(|| crate::proc::names(pid).pop()),
        )
    }

    fn class_names(&self, w: Window) -> Vec<String> {
        let class = self
            .conn
            .get_property(false, w, AtomEnum::WM_CLASS, AtomEnum::STRING, 0, 256)
            .ok()
            .and_then(|c| c.reply().ok())
            .map(|r| r.value)
            .unwrap_or_default();
        class
            .split(|b| *b == 0)
            .filter(|s| !s.is_empty())
            .map(|s| String::from_utf8_lossy(s).into_owned())
            .collect()
    }

    /// The pointer position in root coordinates.
    pub fn pointer(&self) -> Result<(i16, i16), String> {
        let p = self.conn.query_pointer(self.root).map_err(e)?.reply().map_err(e)?;
        Ok((p.root_x, p.root_y))
    }

    /// Candidates for `--private`: every process that owns a window, by
    /// /proc name, executable and WM_CLASS.
    pub fn candidates(&self, probe: &dyn ProcessProbe) -> Vec<Candidate> {
        let mut out = Vec::new();
        for w in self.list() {
            let Some(pid) = w.pid else { continue };
            let Some(start_time) = probe.start_time(pid) else {
                continue;
            };
            let mut names = crate::proc::names(pid);
            names.extend(self.class_names(w.id));
            out.push(Candidate {
                binding: TargetBinding { pid, start_time },
                names,
            });
        }
        out
    }
}

// ------------------------------------------------------------------ capture

pub struct X11Capture {
    x: X11,
    probe: ProcProbe,
    /// Private mode: the only app instance frames may be built from.
    target: Option<TargetBinding>,
    /// Frames this capture redirected (Automatic) with their Damage object;
    /// unredirected and destroyed on drop.
    redirected: RefCell<HashMap<Window, u32>>,
    /// Which redirected frames hold only their app's own pixels.
    paint: RefCell<PaintTracker>,
    private_ok: bool,
    /// Finds the password fields to black out; None: only in tests of the picture itself.
    pub mask: Option<Mask>,
    /// Colleo's own screen: none of the interface's windows are there to leave out.
    pub own: bool,
    covered: Vec<[f64; 4]>,
}

impl X11Capture {
    pub fn new(x: X11, target: Option<TargetBinding>) -> Result<X11Capture, String> {
        let has = |name: &'static str| x.conn.extension_information(name).ok().flatten().is_some();
        let private_ok = has(composite::X11_EXTENSION_NAME)
            && has(damage::X11_EXTENSION_NAME)
            && x.conn
                .composite_query_version(0, 4)
                .ok()
                .and_then(|c| c.reply().ok())
                .is_some()
            && x.conn
                .damage_query_version(1, 1)
                .ok()
                .and_then(|c| c.reply().ok())
                .is_some();
        if target.is_some() && !private_ok {
            return Err("Private mode needs the X Composite and Damage extensions, which this X server lacks".into());
        }
        Ok(X11Capture {
            x,
            probe: ProcProbe,
            target,
            redirected: RefCell::new(HashMap::new()),
            paint: RefCell::new(PaintTracker::default()),
            private_ok,
            mask: None,
            own: false,
            covered: Vec::new(),
        })
    }

    fn owned(&self) -> Vec<Owned> {
        windows::owned(&self.x.list(), &self.probe)
    }

    /// Redirect each of the target's frames once, watch it for drawing
    /// (Damage) and for map and size changes (StructureNotify), and ask the
    /// app to repaint it all. Frames seen before keep their state.
    fn track_target(&self, owned: &[Owned], target: TargetBinding) -> Result<(), String> {
        for o in owned
            .iter()
            .filter(|o| o.owner == target && o.win.viewable && !o.win.hidden)
        {
            let w = &o.win;
            let client = [w.offset[0], w.offset[1], w.rect[2], w.rect[3]];
            if self.paint.borrow().tracked(w.frame) {
                self.paint.borrow_mut().update_client(w.frame, client);
                continue;
            }
            let c = &self.x.conn;
            // Read before the redirect: a resize in between leaves a stale
            // size, so the next ConfigureNotify resets (never the reverse).
            let geo = c.get_geometry(w.frame).map_err(e)?.reply().map_err(e)?;
            c.composite_redirect_window(w.frame, composite::Redirect::AUTOMATIC)
                .map_err(e)?
                .check()
                .map_err(e)?;
            c.change_window_attributes(
                w.frame,
                &ChangeWindowAttributesAux::new().event_mask(EventMask::STRUCTURE_NOTIFY),
            )
            .map_err(e)?;
            // Created after the redirect: the server's seed copy is never
            // reported, only drawing that happens from now on.
            let damage = c.generate_id().map_err(e)?;
            c.damage_create(damage, w.frame, damage::ReportLevel::BOUNDING_BOX)
                .map_err(e)?;
            c.clear_area(true, w.id, 0, 0, 0, 0).map_err(e)?;
            self.redirected.borrow_mut().insert(w.frame, damage);
            self.paint
                .borrow_mut()
                .track(w.frame, client, [geo.width as i32, geo.height as i32]);
        }
        Ok(())
    }

    /// Apply every pending Damage, map and configure event.
    fn pump(&self) -> Result<(), String> {
        self.x.conn.sync().map_err(e)?;
        while let Some(event) = self.x.conn.poll_for_event().map_err(e)? {
            let mut paint = self.paint.borrow_mut();
            match event {
                Event::DamageNotify(d) => {
                    paint.on_damage(
                        d.drawable,
                        [
                            d.area.x as i32,
                            d.area.y as i32,
                            d.area.width as i32,
                            d.area.height as i32,
                        ],
                    );
                    // Re-arm: with a bounding-box level the next report comes only after a subtract.
                    let _ = self.x.conn.damage_subtract(d.damage, x11rb::NONE, x11rb::NONE);
                }
                Event::MapNotify(m) => paint.on_map_change(m.window),
                Event::UnmapNotify(u) => paint.on_map_change(u.window),
                Event::ConfigureNotify(c) => paint.on_configure(c.window, c.width as i32, c.height as i32),
                Event::DestroyNotify(d) => {
                    paint.forget(d.window);
                    self.redirected.borrow_mut().remove(&d.window);
                }
                _ => {}
            }
        }
        self.x.conn.flush().map_err(e)
    }

    fn full(&self, plan: &CapturePlan) -> Result<Canvas, String> {
        let [x, y, w, h] = plan.region.map(|v| v.round() as i64);
        let root_visual = self.x.conn.setup().roots[self.x.screen].root_visual;
        let rgb = self
            .x
            .image(self.x.root, root_visual, x as i16, y as i16, w as u16, h as u16)?;
        let mut canvas = Canvas {
            width: w as u32,
            height: h as u32,
            rgb,
        };
        let over = |r: &[f64; 4]| {
            r[0] < (x + w) as f64 && r[1] < (y + h) as f64 && r[0] + r[2] > x as f64 && r[1] + r[3] > y as f64
        };
        let hide: Vec<_> = colleo_client_core::app::hidden()
            .into_iter()
            .filter(|_| !self.own)
            .filter(over)
            .collect();
        self.leave_out(&mut canvas, [x, y], &hide);
        Ok(canvas)
    }

    /// Paint what is behind the interface's own windows over them, as the Mac
    /// app's frames show it: the other windows under each of `hide`, bottom to
    /// top, from their own pixmaps. Those exist while a compositor runs; where
    /// one cannot be read the frame stays as it was seen.
    fn leave_out(&self, canvas: &mut Canvas, at: [i64; 2], hide: &[[f64; 4]]) {
        if hide.is_empty() || !self.private_ok {
            return;
        }
        let app = std::os::unix::process::parent_id();
        let behind: Vec<X11Window> = self
            .x
            .list()
            .into_iter()
            .filter(|w| w.viewable && !w.hidden && w.pid != Some(app))
            .collect();
        for r in hide {
            let [x1, y1] = [r[0].floor() as i64, r[1].floor() as i64];
            let [x2, y2] = [(r[0] + r[2]).ceil() as i64, (r[1] + r[3]).ceil() as i64];
            // Where only the desktop's background is behind.
            let mut part = Canvas::black((x2 - x1).max(0) as u32, (y2 - y1).max(0) as u32);
            part.fill([0, 0, part.width as i64, part.height as i64], [64, 64, 64]);
            if behind
                .iter()
                .try_for_each(|w| self.lay_window(&mut part, [x1, y1], w))
                .is_none()
            {
                return;
            }
            let (w, h) = (part.width, part.height);
            canvas.paste(
                &part.rgb,
                w,
                h,
                x1 - at[0],
                y1 - at[1],
                [x1 - at[0], y1 - at[1], w as i64, h as i64],
            );
        }
    }

    /// The part of `w`, frame included, that lies on `part`. None when its pixels cannot be read.
    fn lay_window(&self, part: &mut Canvas, at: [i64; 2], w: &X11Window) -> Option<()> {
        let c = &self.x.conn;
        let geo = c.get_geometry(w.frame).ok()?.reply().ok()?;
        let (fx, fy) = ((w.rect[0] - w.offset[0]) as i64, (w.rect[1] - w.offset[1]) as i64);
        let (x1, y1) = (fx.max(at[0]), fy.max(at[1]));
        let x2 = (fx + geo.width as i64).min(at[0] + part.width as i64);
        let y2 = (fy + geo.height as i64).min(at[1] + part.height as i64);
        if x2 <= x1 || y2 <= y1 {
            return Some(());
        }
        let visual = c.get_window_attributes(w.frame).ok()?.reply().ok()?.visual;
        let pixmap = c.generate_id().ok()?;
        c.composite_name_window_pixmap(w.frame, pixmap).ok()?.check().ok()?;
        let (sx, sy, sw, sh) = ((x1 - fx) as i16, (y1 - fy) as i16, (x2 - x1) as u16, (y2 - y1) as u16);
        let see_through = geo.depth == 32 && c.setup().image_byte_order == ImageOrder::LSB_FIRST;
        let done = if see_through {
            c.get_image(ImageFormat::Z_PIXMAP, pixmap, sx, sy, sw, sh, !0)
                .ok()
                .and_then(|r| r.reply().ok())
                .map(|r| part.lay_over(&r.data, sw as usize * 4, sw as u32, sh as u32, x1 - at[0], y1 - at[1]))
        } else {
            self.x.image(pixmap, visual, sx, sy, sw, sh).ok().map(|rgb| {
                let to = [x1 - at[0], y1 - at[1], sw as i64, sh as i64];
                part.paste(&rgb, sw as u32, sh as u32, to[0], to[1], to);
            })
        };
        let _ = c.free_pixmap(pixmap);
        done
    }

    /// Paste only the target's own window pixmaps onto a black canvas.
    fn private(&mut self, target: TargetBinding, plan: &CapturePlan, display: [f64; 4]) -> Result<Canvas, String> {
        if !self.private_ok {
            return Err("no Composite or Damage".into());
        }
        let keep = plan.keep.as_deref().ok_or("Private mode without a window list")?;
        let owned = self.owned();
        self.track_target(&owned, target)?;
        self.pump()?;
        let sources = windows::private_sources(&owned, target, keep, display)?;
        let size = [plan.region[2].round() as u32, plan.region[3].round() as u32];
        let mut canvas = Canvas::black(size[0], size[1]);
        let mut reads = Vec::new();
        for w in &sources {
            // Not yet repainted since its pixmap was (re)made: its pixels may
            // be another window's. Leave it black.
            if !self.paint.borrow().painted(w.frame) {
                continue;
            }
            let visual = self
                .x
                .conn
                .get_window_attributes(w.frame)
                .map_err(e)?
                .reply()
                .map_err(e)?
                .visual;
            let pixmap = self.x.conn.generate_id().map_err(e)?;
            self.x
                .conn
                .composite_name_window_pixmap(w.frame, pixmap)
                .map_err(e)?
                .check()
                .map_err(e)?;
            let (cw, ch) = (
                w.rect[2].clamp(1, u16::MAX as i32) as u16,
                w.rect[3].clamp(1, u16::MAX as i32) as u16,
            );
            let rgb = self
                .x
                .image(pixmap, visual, w.offset[0] as i16, w.offset[1] as i16, cw, ch);
            let _ = self.x.conn.free_pixmap(pixmap);
            let rgb = rgb?;
            let clip = keep
                .iter()
                .map(|k| pixels::to_canvas(*k, plan.region, size))
                .find(|c| {
                    let r = pixels::to_canvas(w.rect.map(|v| v as f64), plan.region, size);
                    c[0] >= r[0] && c[1] >= r[1] && c[0] + c[2] <= r[0] + r[2] && c[1] + c[3] <= r[1] + r[3]
                })
                .ok_or("window outside the plan")?;
            let dx = (w.rect[0] as f64 - plan.region[0]).round() as i64;
            let dy = (w.rect[1] as f64 - plan.region[1]).round() as i64;
            reads.push((w.frame, (rgb, cw, ch, dx, dy, clip)));
        }
        // A resize or remap between the pump above and a read makes that read
        // a seed copy. Apply what arrived meanwhile; drop those windows.
        self.pump()?;
        let mut written = 0;
        for (rgb, cw, ch, dx, dy, clip) in self.paint.borrow().keep_painted(reads) {
            written += canvas.paste(&rgb, cw as u32, ch as u32, dx, dy, clip);
        }
        if written == 0 {
            return Err("no target pixels".into());
        }
        Ok(canvas)
    }
}

impl X11Capture {
    /// The frame before scaling and JPEG, with the owner it reports.
    pub fn grab_canvas(&mut self, display: u32, plan: &CapturePlan) -> Result<(Canvas, Option<TargetBinding>), String> {
        let bounds = self.display_bounds(display).ok_or("unknown display")?;
        match (plan.keep.is_some(), self.target) {
            (false, _) => Ok((self.full(plan)?, None)),
            // Private mode: built only from the target's windows. Any failure
            // means no frame, never a fallback to the full screen.
            (true, Some(t)) => Ok((self.private(t, plan, bounds)?, Some(t))),
            (true, None) => Err("Private mode without a bound target".into()),
        }
    }
}

impl X11Capture {
    /// Black over the password fields of the app the frame shows.
    fn cover(&mut self, canvas: &mut Canvas, region: [f64; 4]) -> Result<(), String> {
        self.covered.clear();
        let (Some(mask), Some(pid)) = (&self.mask, self.target.map(|t| t.pid).or_else(|| self.x.front())) else {
            return Ok(());
        };
        if pid == std::os::unix::process::parent_id() {
            return Ok(()); // Colleo's own window, which is not in the frame
        }
        self.covered = secure::black_out(canvas, region, &mask.fields(pid, [region[2], region[3]])?.rects);
        Ok(())
    }
}

impl Drop for X11Capture {
    fn drop(&mut self) {
        for (w, damage) in self.redirected.borrow_mut().drain() {
            let _ = self.x.conn.damage_destroy(damage);
            let _ = self
                .x
                .conn
                .composite_unredirect_window(w, composite::Redirect::AUTOMATIC);
        }
        let _ = self.x.conn.flush();
    }
}

impl Capture for X11Capture {
    fn displays(&self) -> Vec<DisplayInfo> {
        self.x
            .monitors()
            .iter()
            .enumerate()
            .map(|(i, m)| DisplayInfo {
                id: i as u32 + 1,
                width_pt: m[2],
                height_pt: m[3],
                scale: 1.0,
                origin: [m[0], m[1]],
            })
            .collect()
    }

    fn display_bounds(&self, display: u32) -> Option<[f64; 4]> {
        self.x.monitors().get(display.checked_sub(1)? as usize).copied()
    }

    fn covered(&self) -> Vec<[f64; 4]> {
        self.covered.clone()
    }

    fn windows(&self) -> Vec<WindowInfo> {
        let owned = self.owned();
        // A target window counts as on screen only once the app has drawn
        // over its whole pixmap after the redirect (Damage). Until then
        // Private mode sends no frame of it; on any X error, none at all.
        let tracked = self.target.is_some_and(|target| {
            self.private_ok && self.track_target(&owned, target).and_then(|_| self.pump()).is_ok()
        });
        let paint = self.paint.borrow();
        windows::private_infos(&owned, self.target, |frame| tracked && paint.painted(frame))
    }

    fn look(&mut self, display: u32, plan: &CapturePlan, size: [u32; 2]) -> Result<Vec<u8>, String> {
        Ok(self.grab_canvas(display, plan)?.0.sized(size).rgb)
    }

    fn grab(&mut self, display: u32, plan: &CapturePlan) -> Result<Frame, String> {
        let (mut canvas, owner) = self.grab_canvas(display, plan)?;
        self.cover(&mut canvas, plan.region)?;
        let canvas = canvas.fit_width(pixels::frame_width());
        Ok(Frame {
            jpeg: canvas.jpeg(pixels::JPEG_QUALITY)?,
            width: canvas.width,
            height: canvas.height,
            owner,
        })
    }
}

// ------------------------------------------------------------------ drive-mode input

/// XTest input for drive mode only: it moves the user's pointer and goes to
/// the focused window. Refuses while the user holds a modifier.
pub struct XTestInput {
    x: X11,
}

impl XTestInput {
    pub fn new(x: X11) -> Result<XTestInput, String> {
        x.conn
            .extension_information(x11rb::protocol::xtest::X11_EXTENSION_NAME)
            .map_err(e)?
            .ok_or("the X server lacks XTest")?;
        Ok(XTestInput { x })
    }

    fn modifier_down(&self, ours: &[u32]) -> Result<bool, String> {
        let keys = self.x.conn.query_keymap().map_err(e)?.reply().map_err(e)?.keys;
        for sym in keysyms::MODIFIERS.into_iter().filter(|s| !ours.contains(s)) {
            for (code, _) in self.x.keycodes_for(sym)? {
                if keys[(code / 8) as usize] & (1 << (code % 8)) != 0 {
                    return Ok(true);
                }
            }
        }
        Ok(false)
    }

    fn fake(&self, kind: u8, detail: u8, x: i16, y: i16) -> Result<(), String> {
        self.x
            .conn
            .xtest_fake_input(kind, detail, 0, self.x.root, x, y, 0)
            .map_err(e)?;
        Ok(())
    }

    fn key(&self, keysym: u32, press: bool) -> Result<(), String> {
        let kind = if press {
            xproto::KEY_PRESS_EVENT
        } else {
            xproto::KEY_RELEASE_EVENT
        };
        if let Some((code, shift)) = self.x.keycodes_for(keysym)?.into_iter().min_by_key(|(_, s)| *s) {
            let shift_code = if shift {
                self.x.keycodes_for(0xffe1)?.first().map(|(c, _)| *c)
            } else {
                None
            };
            if let (Some(s), true) = (shift_code, press) {
                self.fake(xproto::KEY_PRESS_EVENT, s, 0, 0)?;
            }
            self.fake(kind, code, 0, 0)?;
            if let (Some(s), false) = (shift_code, press) {
                self.fake(xproto::KEY_RELEASE_EVENT, s, 0, 0)?;
            }
            return Ok(());
        }
        // Not on the keyboard: borrow an unused keycode for this keysym, as
        // xdotool does, and give it back after the release.
        let (min, per, syms) = self.x.keyboard_map()?;
        let per_n = per.max(1) as usize;
        let spare = syms
            .chunks(per_n)
            .enumerate()
            .rev()
            .find(|(_, c)| c.iter().all(|s| *s == 0))
            .map(|(i, _)| min + i as u8)
            .ok_or("bad_command: no free keycode for this character")?;
        let set = |sym: u32| -> Result<(), String> {
            self.x
                .conn
                .change_keyboard_mapping(1, spare, per, &vec![sym; per_n])
                .map_err(e)?
                .check()
                .map_err(e)
        };
        if press {
            set(keysym)?;
            self.x.conn.sync().map_err(e)?;
            self.fake(kind, spare, 0, 0)?;
        } else {
            self.fake(kind, spare, 0, 0)?;
            self.x.conn.sync().map_err(e)?;
            set(0)?;
        }
        Ok(())
    }
}

impl input::Post for XTestInput {
    fn name(&self) -> &'static str {
        "xtest"
    }

    fn user_holds_modifier(&mut self, ours: &[u32]) -> Result<bool, String> {
        self.modifier_down(ours)
    }

    fn op(&mut self, op: Op) -> Result<(), String> {
        match op {
            Op::Motion { x, y } => {
                self.fake(xproto::MOTION_NOTIFY_EVENT, 0, x.floor() as i16, y.floor() as i16)?;
            }
            Op::Button { button, press } => {
                let kind = if press {
                    xproto::BUTTON_PRESS_EVENT
                } else {
                    xproto::BUTTON_RELEASE_EVENT
                };
                self.fake(kind, keysyms::x_button(button), 0, 0)?;
            }
            Op::Scroll { x_button, count } => {
                for _ in 0..count {
                    self.fake(xproto::BUTTON_PRESS_EVENT, x_button, 0, 0)?;
                    self.fake(xproto::BUTTON_RELEASE_EVENT, x_button, 0, 0)?;
                }
            }
            Op::Key { keysym, press } => self.key(keysym, press)?,
            Op::Sleep { ms } => {
                self.x.conn.flush().map_err(e)?;
                std::thread::sleep(std::time::Duration::from_millis(ms));
            }
        }
        Ok(())
    }

    fn flush(&mut self) -> Result<(), String> {
        self.x.conn.sync().map_err(e)
    }
}

// ------------------------------------------------------------------ monitor

/// Start the XInput2 raw-event monitor on its own connection and thread.
pub fn start_monitor(tx: Sender<monitor::Signal>) -> Result<(), String> {
    let x = X11::connect()?;
    let v = x.conn.xinput_xi_query_version(2, 2).map_err(e)?.reply().map_err(e)?;
    if (v.major_version, v.minor_version) < (2, 0) {
        return Err("the X server lacks XInput 2".into());
    }
    let escape: Vec<u32> = x
        .keycodes_for(keysyms::ESCAPE)?
        .into_iter()
        .map(|(c, _)| c as u32)
        .collect();
    let devices = x
        .conn
        .xinput_xi_query_device(0u16)
        .map_err(e)?
        .reply()
        .map_err(e)?
        .infos;
    let xtest: Vec<u16> = devices
        .iter()
        .filter(|d| monitor::is_xtest_device(&String::from_utf8_lossy(&d.name)))
        .map(|d| d.deviceid)
        .collect();
    let mask = xinput::XIEventMask::RAW_KEY_PRESS
        | xinput::XIEventMask::RAW_KEY_RELEASE
        | xinput::XIEventMask::RAW_BUTTON_PRESS
        | xinput::XIEventMask::RAW_BUTTON_RELEASE
        | xinput::XIEventMask::RAW_MOTION;
    // Raw events are selected on the root for all master devices (id 1).
    x.conn
        .xinput_xi_select_events(
            x.root,
            &[xinput::EventMask {
                deviceid: 1,
                mask: vec![mask],
            }],
        )
        .map_err(e)?
        .check()
        .map_err(e)?;
    std::thread::Builder::new()
        .name("colleo-xi2-monitor".into())
        .spawn(move || {
            let start = Instant::now();
            loop {
                let Ok(event) = x.conn.wait_for_event() else { return };
                let t = start.elapsed().as_secs_f64();
                let raw = match event {
                    Event::XinputRawKeyPress(r) | Event::XinputRawKeyRelease(r) => {
                        Some((r.event_type, r.detail, r.sourceid))
                    }
                    Event::XinputRawButtonPress(r) | Event::XinputRawButtonRelease(r) | Event::XinputRawMotion(r) => {
                        Some((r.event_type, r.detail, r.sourceid))
                    }
                    _ => None,
                };
                if let Some((kind, detail, source)) = raw
                    && let Some(u) = monitor::from_raw(kind, detail, source, &escape, &xtest, t)
                    && tx.send(monitor::Signal::User(u)).is_err()
                {
                    return; // the session ended
                }
            }
        })
        .map_err(|err| format!("monitor thread: {err}"))?;
    Ok(())
}

// ------------------------------------------------------------------ shortcuts

/// Caps Lock and Num Lock do not change a shortcut.
const LOCKS: [u16; 4] = [0, 1 << 1, 1 << 4, 1 << 1 | 1 << 4];

/// Grab `bindings` on the root window from one thread; `pressed` hears each
/// key go down and up. Returns what could not be bound (another program holds
/// the same shortcut).
pub fn grab_shortcuts(bindings: Bindings, pressed: Pressed) -> Vec<String> {
    let x = match X11::connect() {
        Ok(x) => x,
        Err(err) => return vec![format!("shortcuts: {err}")],
    };
    let mut problems = Vec::new();
    let mut bound: Vec<(u8, u16, &'static str)> = Vec::new();
    for (id, s) in bindings {
        let code = s
            .keysym()
            .and_then(|k| x.keycodes_for(k))
            .map(|c| c.first().map(|(c, _)| *c));
        let Ok(Some(code)) = code else {
            problems.push(format!("{}: this keyboard has no such key", s.trigger()));
            continue;
        };
        let grab = |lock: u16| -> Result<(), String> {
            x.conn
                .grab_key(
                    true,
                    x.root,
                    (s.mask() | lock).into(),
                    code,
                    GrabMode::ASYNC,
                    GrabMode::ASYNC,
                )
                .map_err(e)?
                .check()
                .map_err(e)
        };
        if LOCKS.iter().all(|lock| grab(*lock).is_ok()) {
            bound.push((code, s.mask(), id));
        } else {
            for lock in LOCKS {
                let _ = x.conn.ungrab_key(code, x.root, (s.mask() | lock).into());
            }
            problems.push(format!("{}: another program uses this shortcut", s.trigger()));
        }
    }
    if bound.is_empty() {
        return problems;
    }
    let started = std::thread::Builder::new()
        .name("colleo-shortcuts".into())
        .spawn(move || {
            while let Ok(event) = x.conn.wait_for_event() {
                let Event::KeyPress(k) = event else { continue };
                let mods = u16::from(k.state) & (1 | 1 << 2 | 1 << 3 | 1 << 6);
                let Some((code, _, id)) = bound.iter().find(|(c, m, _)| *c == k.detail && *m == mods) else {
                    continue;
                };
                pressed(id, true);
                // Auto-repeat sends releases that are none, so ask for the key.
                let down = || -> Option<bool> {
                    let keys = x.conn.query_keymap().ok()?.reply().ok()?.keys;
                    Some(keys[(code / 8) as usize] & (1 << (code % 8)) != 0)
                };
                while down() == Some(true) {
                    std::thread::sleep(std::time::Duration::from_millis(20));
                }
                pressed(id, false);
                while let Ok(Some(_)) = x.conn.poll_for_event() {} // the repeats
            }
        });
    if let Err(err) = started {
        problems.push(format!("shortcut thread: {err}"));
    }
    problems
}
