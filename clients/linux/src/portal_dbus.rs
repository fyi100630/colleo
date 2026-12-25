//! Wayland backends over xdg-desktop-portal (Linux only): ScreenCast capture
//! (frames from PipeWire), RemoteDesktop input for drive mode, and the
//! GlobalShortcuts stop shortcut.
//!
//! Never run on real Linux by its author: cross-checked from macOS. Needs a
//! portal backend (GNOME, KDE, wlroots, Hyprland) and, for frames, the
//! `pipewire` feature.

use std::collections::HashMap;
use std::io::{Read, Write};
use std::rc::Rc;
use std::sync::atomic::{AtomicU32, Ordering};
use std::sync::mpsc::{Receiver, Sender, channel};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use colleo_client_core::backend::{Capture, Frame};
use colleo_client_core::privacy::{CapturePlan, TargetBinding, WindowInfo};
use colleo_client_core::protocol::DisplayInfo;
use zbus::blocking::Connection;
use zbus::proxy::CacheProperties;
use zbus::zvariant::{ObjectPath, OwnedFd, OwnedObjectPath, OwnedValue, Value};

use crate::hotkeys::{self, Bindings, Pressed};
use crate::input::{self, Op};
use crate::keysyms;
use crate::monitor;
use crate::pixels::{self, Canvas, PixelFormat};
use crate::portal::{self, DESTINATION, OBJECT, Stream};
use crate::remembered::Remembered;
use crate::secure::{self, Mask};

fn e<E: std::fmt::Display>(err: E) -> String {
    format!("portal: {err}")
}

type Options<'a> = HashMap<&'a str, Value<'a>>;

/// One portal session on the session bus (closed when dropped).
pub struct Portal {
    conn: Connection,
    tokens: u32,
    app_id: String,
    registered: Result<(), String>,
}

/// A portal method call itself (not the user's answer) must not hang.
const CALL_TIMEOUT: Duration = Duration::from_secs(10);
/// How long a Response may take: the user may be looking at a picker.
const RESPONSE_TIMEOUT: Duration = Duration::from_secs(120);

impl Portal {
    pub fn connect() -> Result<Portal, String> {
        let conn = zbus::blocking::connection::Builder::session()
            .map_err(e)?
            .method_timeout(CALL_TIMEOUT)
            .build()
            .map_err(e)?;
        // A host app names itself, so the desktop's dialogs say who asks and
        // GlobalShortcuts works at all: GNOME refuses it with "An app id is
        // required" (public #906). It must be the connection's first portal
        // call, and it is best-effort: older portals have no Registry
        // (monitor::bind_error).
        let app_id = monitor::app_id(std::env::var("COLLEO_APP_ID").ok());
        let registered = conn
            .call_method(
                Some(DESTINATION),
                OBJECT,
                Some("org.freedesktop.host.portal.Registry"),
                "Register",
                &(app_id.as_str(), Options::new()),
            )
            .map(|_| ())
            .map_err(e);
        Ok(Portal {
            conn,
            tokens: 0,
            app_id,
            registered,
        })
    }

    fn token(&mut self) -> String {
        self.tokens += 1;
        format!("colleo_{}_{}", std::process::id(), self.tokens)
    }

    /// Call a portal method that answers through a Request object, and wait
    /// for its Response (the user may be looking at a dialog).
    fn request<B>(
        &self,
        iface: &str,
        method: &str,
        token: &str,
        body: &B,
    ) -> Result<HashMap<String, OwnedValue>, String>
    where
        B: serde::Serialize + zbus::zvariant::DynamicType,
    {
        let unique = self
            .conn
            .unique_name()
            .ok_or("no unique name on the session bus")?
            .to_string();
        let path = portal::request_path(&unique, token);
        let proxy = zbus::blocking::proxy::Builder::<zbus::blocking::Proxy>::new(&self.conn)
            .destination(DESTINATION)
            .map_err(e)?
            .path(path)
            .map_err(e)?
            .interface("org.freedesktop.portal.Request")
            .map_err(e)?
            .cache_properties(CacheProperties::No)
            .build()
            .map_err(e)?;
        // Subscribe before the call so the Response can not be missed; wait
        // for it on a helper thread so a portal that never answers times out.
        let mut responses = proxy.receive_signal("Response").map_err(e)?;
        let (answer, answered) = std::sync::mpsc::channel();
        std::thread::Builder::new()
            .name("colleo-portal-response".into())
            .spawn(move || {
                let _ = answer.send(responses.next());
            })
            .map_err(|err| format!("portal thread: {err}"))?;
        self.conn
            .call_method(Some(DESTINATION), OBJECT, Some(iface), method, body)
            .map_err(e)?;
        let msg = match answered.recv_timeout(RESPONSE_TIMEOUT) {
            Ok(Some(msg)) => msg,
            Ok(None) => return Err("the portal went away".into()),
            Err(_) => {
                return Err(format!(
                    "the portal did not answer {method} within {} s",
                    RESPONSE_TIMEOUT.as_secs()
                ));
            }
        };
        let (code, results): (u32, HashMap<String, OwnedValue>) = msg.body().deserialize().map_err(e)?;
        portal::response(code)?;
        Ok(results)
    }

    fn session_handle(results: &HashMap<String, OwnedValue>) -> Result<OwnedObjectPath, String> {
        let v = results.get("session_handle").ok_or("no session handle")?;
        let s: String = match &**v {
            Value::Str(s) => s.to_string(),
            Value::ObjectPath(p) => p.to_string(),
            _ => return Err("bad session handle".into()),
        };
        OwnedObjectPath::try_from(s).map_err(e)
    }

    fn create_session(&mut self, iface: &str) -> Result<OwnedObjectPath, String> {
        let token = self.token();
        let session_token = self.token();
        let mut o = Options::new();
        o.insert("handle_token", Value::from(token.as_str()));
        o.insert("session_handle_token", Value::from(session_token.as_str()));
        let r = self.request(iface, "CreateSession", &token, &(o,))?;
        let session = Self::session_handle(&r)?;
        lock(&SESSIONS).push(session.clone());
        Ok(session)
    }

    /// The monitors as GNOME lays them out; none from another desktop.
    fn monitors(&self) -> Vec<portal::Monitor> {
        type Spec = (String, String, String, String);
        type Mode = (String, i32, i32, f64, f64, Vec<f64>, HashMap<String, OwnedValue>);
        type Physical = (Spec, Vec<Mode>, HashMap<String, OwnedValue>);
        type Logical = (i32, i32, f64, u32, bool, Vec<Spec>, HashMap<String, OwnedValue>);
        type State = (u32, Vec<Physical>, Vec<Logical>, HashMap<String, OwnedValue>);
        const DISPLAYS: &str = "org.gnome.Mutter.DisplayConfig";
        let path = "/org/gnome/Mutter/DisplayConfig";
        let asked = self
            .conn
            .call_method(Some(DISPLAYS), path, Some(DISPLAYS), "GetCurrentState", &());
        let state = asked.ok().and_then(|m| m.body().deserialize::<State>().ok());
        let Some((_, physical, logical, props)) = state else {
            return Vec::new();
        };
        // 2: laid out in pixels, so nothing is to be turned into points.
        if props.get("layout-mode").and_then(|v| u32::try_from(v).ok()) == Some(2) {
            return Vec::new();
        }
        let current = |m: &&Mode| matches!(m.6.get("is-current").map(|v| &**v), Some(Value::Bool(true)));
        let size = |(x, y, scale, transform, _, of, _): Logical| {
            let (_, modes, _) = physical.iter().find(|p| Some(&p.0) == of.first())?;
            let mode = modes.iter().find(current)?;
            let (w, h) = (f64::from(mode.1) / scale, f64::from(mode.2) / scale);
            // Odd ones are turned by a quarter.
            let size = if transform % 2 == 1 { [h, w] } else { [w, h] };
            let place = [x, y];
            Some(portal::Monitor { place, size, scale })
        };
        logical.into_iter().filter_map(size).collect()
    }

    /// Start a screencast (and, for drive mode, remote input in the same
    /// session). Shows the compositor's picker, unless `remembered` holds the
    /// user's choice from before.
    pub fn start(mut self, private: bool, remote: bool, remembered: &Remembered) -> Result<PortalSession, String> {
        const SC: &str = "org.freedesktop.portal.ScreenCast";
        const RD: &str = "org.freedesktop.portal.RemoteDesktop";
        let session = self.create_session(if remote { RD } else { SC })?;
        let handle = ObjectPath::from(&session);
        // The dialog gets a switch to remember the choice. Older desktops ignore this.
        let before = remembered.token();
        let remember = |o: &mut Options| {
            o.insert("persist_mode", Value::from(portal::PERSIST_UNTIL_REVOKED));
            if let Some(token) = &before {
                o.insert("restore_token", Value::from(token.clone()));
            }
        };
        if remote {
            let token = self.token();
            let mut o = Options::new();
            o.insert("handle_token", Value::from(token.as_str()));
            o.insert("types", Value::from(portal::DEVICE_KEYBOARD | portal::DEVICE_POINTER));
            remember(&mut o); // here for the screen too: the portal refuses it below
            self.request(RD, "SelectDevices", &token, &(&handle, o))?;
            // For characters no key has (`clipboard`). Older desktops lack it.
            let _ = self.conn.call_method(
                Some(DESTINATION),
                OBJECT,
                Some(CLIPBOARD),
                "RequestClipboard",
                &(&handle, Options::new()),
            );
        }
        let token = self.token();
        let mut o = Options::new();
        o.insert("handle_token", Value::from(token.as_str()));
        o.insert("types", Value::from(portal::source_type(private)));
        o.insert("multiple", Value::from(false));
        o.insert("cursor_mode", Value::from(portal::CURSOR_EMBEDDED));
        if !remote {
            remember(&mut o);
        }
        if self.request(SC, "SelectSources", &token, &(&handle, o)).is_err() {
            // Some backends do not offer an embedded cursor: ask without it.
            let token = self.token();
            let mut o = Options::new();
            o.insert("handle_token", Value::from(token.as_str()));
            o.insert("types", Value::from(portal::source_type(private)));
            o.insert("multiple", Value::from(false));
            self.request(SC, "SelectSources", &token, &(&handle, o))?;
        }
        let token = self.token();
        let mut o = Options::new();
        o.insert("handle_token", Value::from(token.as_str()));
        let results = self.request(if remote { RD } else { SC }, "Start", &token, &(&handle, "", o))?;
        let streams = results.get("streams").map(|v| parse_streams(v)).unwrap_or_default();
        let mut stream = streams.into_iter().next().ok_or("the portal started no stream")?;
        if private && let Some(size) = stream.size {
            let monitors = self.monitors();
            stream.finer = portal::finer(size, &monitors);
            stream.size = Some(portal::logical(size, &monitors));
        }
        if !private {
            stream.per_point = portal::per_point(&stream, &self.monitors());
        }
        // GNOME's dialog has a switch for this, off at first: without it every
        // click would fail later.
        let devices = results.get("devices").and_then(|v| u32::try_from(v).ok()).unwrap_or(0);
        let clipboard = matches!(results.get("clipboard_enabled").map(|v| &**v), Some(Value::Bool(true)));
        let may_post = devices & (portal::DEVICE_KEYBOARD | portal::DEVICE_POINTER) != 0;
        // Shared without input: remembering that would refuse Drive for good, without a question.
        let next = results
            .get("restore_token")
            .and_then(|v| String::try_from(v.clone()).ok());
        let wrong = private && stream.source_type.is_some_and(|t| t != portal::SOURCE_WINDOW);
        remembered.keep(next.filter(|_| (may_post || !remote) && !wrong));
        if private && stream.source_type.is_some_and(|t| t != portal::SOURCE_WINDOW) {
            return Err("Private mode needs a window, and a whole screen was picked".into());
        }
        let fd: OwnedFd = self
            .conn
            .call_method(
                Some(DESTINATION),
                OBJECT,
                Some(SC),
                "OpenPipeWireRemote",
                &(&handle, Options::new()),
            )
            .map_err(e)?
            .body()
            .deserialize()
            .map_err(e)?;
        Ok(PortalSession {
            conn: self.conn,
            handle: session,
            stream,
            may_post,
            clipboard,
            fd: Some(fd),
        })
    }
}

fn parse_streams(v: &Value) -> Vec<Stream> {
    let v = if let Value::Value(inner) = v { &**inner } else { v };
    let Value::Array(items) = v else { return Vec::new() };
    let mut out = Vec::new();
    for item in items.iter() {
        let item = if let Value::Value(inner) = item { &**inner } else { item };
        let Value::Structure(s) = item else { continue };
        let (Some(Value::U32(node)), Some(Value::Dict(props))) = (s.fields().first(), s.fields().get(1)) else {
            continue;
        };
        let mut stream = Stream {
            node: *node,
            ..Default::default()
        };
        for (k, val) in props.iter() {
            let val = if let Value::Value(inner) = val { &**inner } else { val };
            let pair = |v: &Value| match v {
                Value::Structure(p) => match p.fields() {
                    [Value::I32(a), Value::I32(b)] => Some([*a, *b]),
                    _ => None,
                },
                _ => None,
            };
            match (k, val) {
                (Value::Str(k), v) if k.as_str() == "position" => stream.position = pair(v),
                (Value::Str(k), v) if k.as_str() == "size" => stream.size = pair(v),
                (Value::Str(k), Value::U32(t)) if k.as_str() == "source_type" => stream.source_type = Some(*t),
                (Value::Str(k), Value::U64(n)) if k.as_str() == "pipewire-serial" => stream.serial = Some(*n),
                _ => {}
            }
        }
        out.push(stream);
    }
    out
}

/// BindShortcuts results: `shortcuts` is `a(sa{sv})`; each id with its
/// `trigger_description` (empty when the compositor gives none).
fn parse_shortcuts(v: &Value) -> Vec<(String, String)> {
    let v = if let Value::Value(inner) = v { &**inner } else { v };
    let Value::Array(items) = v else { return Vec::new() };
    let mut out = Vec::new();
    for item in items.iter() {
        let item = if let Value::Value(inner) = item { &**inner } else { item };
        let Value::Structure(s) = item else { continue };
        let (Some(Value::Str(id)), Some(Value::Dict(props))) = (s.fields().first(), s.fields().get(1)) else {
            continue;
        };
        let mut trigger = String::new();
        for (k, val) in props.iter() {
            let val = if let Value::Value(inner) = val { &**inner } else { val };
            if let (Value::Str(k), Value::Str(t)) = (k, val)
                && k.as_str() == "trigger_description"
            {
                trigger = t.to_string();
            }
        }
        out.push((id.to_string(), trigger));
    }
    out
}

/// A started screencast (and remote desktop) session.
pub struct PortalSession {
    conn: Connection,
    handle: OwnedObjectPath,
    pub stream: Stream,
    /// The user also let Colleo use the pointer and the keyboard.
    pub may_post: bool,
    /// The desktop lends the clipboard to this session.
    clipboard: bool,
    /// The PipeWire remote; taken by the frame source.
    pub fd: Option<OwnedFd>,
}

impl PortalSession {
    fn notify<B>(&self, method: &str, body: &B) -> Result<(), String>
    where
        B: serde::Serialize + zbus::zvariant::DynamicType,
    {
        self.conn
            .call_method(
                Some(DESTINATION),
                OBJECT,
                Some("org.freedesktop.portal.RemoteDesktop"),
                method,
                body,
            )
            .map(|_| ())
            .map_err(e)
    }
}

impl Drop for PortalSession {
    fn drop(&mut self) {
        let _ = self.conn.call_method(
            Some(DESTINATION),
            &self.handle,
            Some("org.freedesktop.portal.Session"),
            "Close",
            &(),
        );
    }
}

// ------------------------------------------------------------------ frames

/// The newest frame PipeWire delivered.
#[derive(Debug, Clone)]
pub struct RawFrame {
    pub width: u32,
    pub height: u32,
    /// The size of the buffer it was cut from (`portal::crop`).
    pub canvas: [u32; 2],
    pub stride: usize,
    pub format: PixelFormat,
    pub data: Vec<u8>,
}

pub trait FrameSource {
    fn latest(&self) -> Option<RawFrame>;
    /// Its size and its canvas's, without a copy of the picture.
    fn size(&self) -> Option<([u32; 2], [u32; 2])>;
}

/// Capture over a portal stream.
pub struct PortalCapture {
    session: Rc<PortalSession>,
    frames: Box<dyn FrameSource>,
    /// Private mode: the app instance the user picked the window for.
    target: Option<TargetBinding>,
    mask: Option<Mask>,
    covered: Vec<[f64; 4]>,
}

impl PortalCapture {
    pub fn new(
        session: Rc<PortalSession>,
        frames: Box<dyn FrameSource>,
        target: Option<TargetBinding>,
        mask: Option<Mask>,
    ) -> Self {
        PortalCapture {
            session,
            frames,
            target,
            mask,
            covered: Vec::new(),
        }
    }

    fn frame_size(&self) -> Option<[u32; 2]> {
        self.frames.size().map(|(frame, _)| frame)
    }

    fn bounds(&self) -> Option<[f64; 4]> {
        self.bounds_of(self.frames.size())
    }

    /// The stream as large as what it shows now.
    fn shown(&self, size: Option<([u32; 2], [u32; 2])>) -> Stream {
        let stream = &self.session.stream;
        size.map_or_else(|| stream.clone(), |(frame, canvas)| stream.cropped(frame, canvas))
    }

    fn bounds_of(&self, size: Option<([u32; 2], [u32; 2])>) -> Option<[f64; 4]> {
        let b = self.shown(size).bounds(size.map(|(frame, _)| frame))?;
        // A window stream is its own display: origin at 0,0.
        Some(if self.target.is_some() {
            [0.0, 0.0, b[2], b[3]]
        } else {
            b
        })
    }

    /// The part of the newest picture that `plan` names.
    fn part(&self, plan: &CapturePlan) -> Result<Canvas, String> {
        let f = self.frames.latest().ok_or("no frame from the compositor yet")?;
        let size = ([f.width, f.height], f.canvas);
        let bounds = self.bounds_of(Some(size)).ok_or("unknown stream size")?;
        // The plan's region in buffer pixels (HiDPI buffers are larger than points).
        let region = [
            plan.region[0] - bounds[0],
            plan.region[1] - bounds[1],
            plan.region[2],
            plan.region[3],
        ];
        let r = pixels::to_canvas(region, [0.0, 0.0, bounds[2], bounds[3]], [f.width, f.height]);
        // Only its rows are read: a look at a small part stays quick.
        let top = r[1].clamp(0, f.height as i64);
        let rows = ((r[1] + r[3]).clamp(top, f.height as i64) - top) as u32;
        let data = f.data.get(top as usize * f.stride..).ok_or("short image")?;
        let rgb = pixels::to_rgb(data, f.width, rows, f.stride, f.format)?;
        let mut canvas = Canvas::black(r[2].max(1) as u32, r[3].max(1) as u32);
        canvas.paste(&rgb, f.width, rows, -r[0], top - r[1], [0, 0, r[2], r[3]]);
        Ok(canvas)
    }
}

impl Capture for PortalCapture {
    fn displays(&self) -> Vec<DisplayInfo> {
        let Some(b) = self.bounds() else { return Vec::new() };
        let scale = self.frame_size().map(|f| f[0] as f64 / b[2]).unwrap_or(1.0);
        vec![DisplayInfo {
            id: 1,
            width_pt: b[2],
            height_pt: b[3],
            scale,
            origin: [b[0], b[1]],
        }]
    }

    fn display_bounds(&self, display: u32) -> Option<[f64; 4]> {
        (display == 1).then(|| self.bounds()).flatten()
    }

    fn windows(&self) -> Vec<WindowInfo> {
        match self.target {
            Some(t) => portal::private_window(&self.shown(self.frames.size()), t, self.frame_size()),
            None => Vec::new(),
        }
    }

    fn covered(&self) -> Vec<[f64; 4]> {
        self.covered.clone()
    }

    fn look(&mut self, _display: u32, plan: &CapturePlan, size: [u32; 2]) -> Result<Vec<u8>, String> {
        Ok(self.part(plan)?.sized(size).rgb)
    }

    fn grab(&mut self, _display: u32, plan: &CapturePlan) -> Result<Frame, String> {
        let mut canvas = self.part(plan)?;
        let owner = match (plan.keep.is_some(), self.target) {
            (false, _) => None,
            // The compositor streams only the picked window.
            (true, Some(t)) if self.session.stream.source_type == Some(portal::SOURCE_WINDOW) => Some(t),
            (true, _) => return Err("Private mode without a window stream".into()),
        };
        if let Some(mask) = &self.mask {
            let [_, _, w, h] = self.bounds().ok_or("unknown stream size")?;
            let fields = mask.fields(self.target.map_or(secure::ACTIVE, |t| t.pid), [w, h])?;
            // A window stream shows its window from the corner; on a whole
            // screen nobody says where a window is, so the frame is held.
            if self.target.is_none() && fields.focused {
                return Err(secure::FOCUSED.into());
            }
            let rects = if self.target.is_some() {
                fields.rects
            } else {
                Vec::new()
            };
            self.covered = secure::black_out(&mut canvas, plan.region, &rects);
        }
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

/// RemoteDesktop portal input for drive mode (the user allowed it in the
/// compositor's dialog).
pub struct RemoteInput {
    session: Rc<PortalSession>,
    clipboard: Option<Clipboard>,
    /// Where the pointer was last sent, and the buttons held there.
    last: Option<[f64; 2]>,
    down: u32,
}

impl RemoteInput {
    pub fn new(session: Rc<PortalSession>) -> Self {
        let clipboard = if session.clipboard {
            Clipboard::new(&session).ok()
        } else {
            Clipboard::by_x11().ok()
        };
        RemoteInput {
            session,
            clipboard,
            last: None,
            down: 0,
        }
    }
}

impl input::Post for RemoteInput {
    fn name(&self) -> &'static str {
        "portal-remote-desktop"
    }

    /// A compositor posts only keys its layout has and drops the others
    /// without a word, so Chinese or an accent is pasted. The user's own
    /// clipboard is put back afterwards.
    fn insert(&mut self, text: &str) -> Result<bool, String> {
        const NO: &str = "this desktop types only what its keyboard layout has";
        let clip = self.clipboard.take().ok_or(NO)?;
        let done = clip.lend(text, || {
            for (keysym, press) in [(0xffe3, true), (0x76, true), (0x76, false), (0xffe3, false)] {
                self.op(Op::Key { keysym, press })?;
            }
            Ok(())
        });
        self.clipboard = Some(clip);
        done.map(|()| true)
    }

    fn op(&mut self, op: Op) -> Result<(), String> {
        let s = &self.session;
        let handle = ObjectPath::from(&s.handle);
        match op {
            Op::Motion { x, y } => {
                let (put, rest) = s.stream.pointer(x, y);
                // Not in two steps with a button down: it would draw both.
                let drag = self.last.filter(|_| self.down > 0 && s.stream.per_point.is_some());
                let rest = match drag {
                    Some(from) => Some([x - from[0], y - from[1]]),
                    None => {
                        let body = (&handle, Options::new(), s.stream.node, put[0], put[1]);
                        s.notify("NotifyPointerMotionAbsolute", &body)?;
                        rest
                    }
                };
                if let Some([dx, dy]) = rest {
                    s.notify("NotifyPointerMotion", &(&handle, Options::new(), dx, dy))?;
                }
                self.last = Some([x, y]);
            }
            Op::Button { button, press } => {
                let body = (&handle, Options::new(), keysyms::evdev_button(button), press as u32);
                s.notify("NotifyPointerButton", &body)?;
                self.down = if press {
                    self.down + 1
                } else {
                    self.down.saturating_sub(1)
                };
            }
            Op::Scroll { x_button, count } => {
                let axis: u32 = if x_button >= 6 { 1 } else { 0 };
                let steps = if x_button == 4 || x_button == 6 {
                    -(count as i32)
                } else {
                    count as i32
                };
                s.notify("NotifyPointerAxisDiscrete", &(&handle, Options::new(), axis, steps))?
            }
            Op::Key { keysym, press } => s.notify(
                "NotifyKeyboardKeysym",
                &(&handle, Options::new(), keysym as i32, press as u32),
            )?,
            Op::Sleep { ms } => std::thread::sleep(std::time::Duration::from_millis(ms)),
        }
        Ok(())
    }
}

// ------------------------------------------------------------------ clipboard

const CLIPBOARD: &str = "org.freedesktop.portal.Clipboard";
const TEXT: [&str; 4] = ["text/plain;charset=utf-8", "UTF8_STRING", "text/plain", "STRING"];
/// How long an app may take to fetch what it pastes. When this ends too soon
/// the user's own clipboard is back, and that is what a slow app would paste.
pub(crate) const PASTE: Duration = Duration::from_secs(3);
/// How long one that always read is waited for, on a busy computer.
const LATE: Duration = Duration::from_millis(1500);
/// How long the desktop's own readers get the first time, when nobody knows yet how many there are.
const FIRST: Duration = Duration::from_millis(600);
/// Between the app's fetch and the user's own clipboard coming back.
const AFTER: Duration = Duration::from_millis(250);
/// A bigger clipboard of the user is not kept.
pub(crate) const KEEP: u64 = 16 << 20;

/// What the clipboard offers: the same bytes under each type.
#[derive(Clone, Default)]
pub(crate) struct Offer {
    pub types: Vec<String>,
    pub data: Vec<u8>,
}

/// What is known of the clipboard, by whatever way it is reached.
#[derive(Clone, Default)]
pub(crate) struct Known {
    pub offer: Arc<Mutex<Offer>>,
    /// The types of what another app copied; None while the clipboard is ours.
    pub theirs: Arc<Mutex<Option<Vec<String>>>>,
    /// How often it changed hands.
    changes: Arc<AtomicU32>,
}

impl Known {
    pub fn changed(&self) {
        self.changes.fetch_add(1, Ordering::SeqCst);
    }
}

/// A way to the clipboard.
pub(crate) trait Board {
    /// Offer these types from now on.
    fn put(&self, types: &[String]) -> Result<(), String>;
    /// What the user had copied, as this type.
    fn read(&self, kind: &str) -> Option<Vec<u8>>;
}

impl Offer {
    pub fn text(text: &str) -> Offer {
        Offer {
            types: TEXT.map(String::from).to_vec(),
            data: text.as_bytes().to_vec(),
        }
    }
}

/// A pipe from the desktop, which may be a non-blocking one: waits for the
/// other side, but not for ever.
struct Patient(std::fs::File);

impl Patient {
    fn wait<T>(mut turn: impl FnMut() -> std::io::Result<T>) -> std::io::Result<T> {
        let start = std::time::Instant::now();
        loop {
            match turn() {
                Err(err) if err.kind() == std::io::ErrorKind::WouldBlock && start.elapsed() < PASTE => {
                    std::thread::sleep(Duration::from_millis(3));
                }
                other => return other,
            }
        }
    }
}

impl Read for Patient {
    fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
        Patient::wait(|| self.0.read(buf))
    }
}

impl Write for Patient {
    fn write(&mut self, buf: &[u8]) -> std::io::Result<usize> {
        Patient::wait(|| self.0.write(buf))
    }

    fn flush(&mut self) -> std::io::Result<()> {
        self.0.flush()
    }
}

/// The clipboard of a remote desktop session.
struct PortalBoard {
    conn: Connection,
    handle: OwnedObjectPath,
}

struct Clipboard {
    board: Box<dyn Board>,
    known: Known,
    fetched: Receiver<()>,
    /// How many programs read whatever is offered, at once: GNOME keeps a copy,
    /// and so do clipboard histories. None of them is the app that pastes.
    readers: std::cell::Cell<Option<usize>>,
}

/// Wait until everybody who reads at once has read; answers how many that were.
fn all_read(fetched: &Receiver<()>, expected: Option<usize>, first: Duration, late: Duration) -> usize {
    const QUIET: Duration = Duration::from_millis(80);
    let start = Instant::now();
    let mut n = 0;
    loop {
        let wait = match expected {
            None => first.saturating_sub(start.elapsed()).max(QUIET),
            Some(e) if n < e => late.saturating_sub(start.elapsed()),
            Some(_) => QUIET,
        };
        match fetched.recv_timeout(wait) {
            Ok(()) => n += 1,
            Err(_) => return n,
        }
    }
}

impl Board for PortalBoard {
    fn put(&self, types: &[String]) -> Result<(), String> {
        let types: Vec<&str> = types.iter().map(String::as_str).collect();
        let o = HashMap::from([("mime_types", Value::from(types))]);
        self.conn
            .call_method(
                Some(DESTINATION),
                OBJECT,
                Some(CLIPBOARD),
                "SetSelection",
                &(ObjectPath::from(&self.handle), o),
            )
            .map(|_| ())
            .map_err(e)
    }

    fn read(&self, kind: &str) -> Option<Vec<u8>> {
        let fd: OwnedFd = self
            .conn
            .call_method(
                Some(DESTINATION),
                OBJECT,
                Some(CLIPBOARD),
                "SelectionRead",
                &(ObjectPath::from(&self.handle), kind),
            )
            .ok()?
            .body()
            .deserialize()
            .ok()?;
        // The app that owns it writes, and may never do so.
        let (tx, rx) = channel();
        std::thread::spawn(move || {
            let mut data = Vec::new();
            let from = std::fs::File::from(std::os::fd::OwnedFd::from(fd));
            if Patient(from).take(KEEP + 1).read_to_end(&mut data).is_ok() {
                let _ = tx.send(data);
            }
        });
        rx.recv_timeout(PASTE).ok()
    }
}

impl Clipboard {
    fn new(session: &PortalSession) -> Result<Clipboard, String> {
        let (conn, handle) = (session.conn.clone(), session.handle.clone());
        let proxy = zbus::blocking::proxy::Builder::<zbus::blocking::Proxy>::new(&conn)
            .destination(DESTINATION)
            .map_err(e)?
            .path(OBJECT)
            .map_err(e)?
            .interface(CLIPBOARD)
            .map_err(e)?
            .cache_properties(CacheProperties::No)
            .build()
            .map_err(e)?;
        let owners = proxy.receive_signal("SelectionOwnerChanged").map_err(e)?;
        let transfers = proxy.receive_signal("SelectionTransfer").map_err(e)?;
        let known = Known::default();
        let (told, fetched) = channel();
        let (heard, ours) = (known.clone(), handle.clone());
        let thread = |name: &str| std::thread::Builder::new().name(name.into());
        thread("colleo-clipboard-owner")
            .spawn(move || {
                for msg in owners {
                    if let Ok((h, o)) = msg
                        .body()
                        .deserialize::<(OwnedObjectPath, HashMap<String, OwnedValue>)>()
                        && h == ours
                    {
                        let own = matches!(o.get("session_is_owner").map(|v| &**v), Some(Value::Bool(true)));
                        *lock(&heard.theirs) =
                            (!own).then(|| o.get("mime_types").map(|v| strings(v)).unwrap_or_default());
                        heard.changed();
                    }
                }
            })
            .map_err(|err| format!("clipboard thread: {err}"))?;
        let (serve, given, ours) = (conn.clone(), known.offer.clone(), handle.clone());
        thread("colleo-clipboard")
            .spawn(move || {
                for msg in transfers {
                    let Ok((h, _type, serial)) = msg.body().deserialize::<(OwnedObjectPath, String, u32)>() else {
                        continue;
                    };
                    if h != ours {
                        continue;
                    }
                    let path = ObjectPath::from(&h);
                    let call = |method: &str, ok: Option<bool>| match ok {
                        None => serve.call_method(Some(DESTINATION), OBJECT, Some(CLIPBOARD), method, &(&path, serial)),
                        Some(ok) => {
                            serve.call_method(Some(DESTINATION), OBJECT, Some(CLIPBOARD), method, &(&path, serial, ok))
                        }
                    };
                    let wrote = call("SelectionWrite", None)
                        .and_then(|m| m.body().deserialize::<OwnedFd>())
                        .map_err(e)
                        .and_then(|fd| {
                            let mut to = Patient(std::fs::File::from(std::os::fd::OwnedFd::from(fd)));
                            let data = lock(&given).data.clone();
                            to.write_all(&data).map_err(e)
                        });
                    let _ = call("SelectionWriteDone", Some(wrote.is_ok()));
                    if wrote.is_ok() {
                        let _ = told.send(());
                    }
                }
            })
            .map_err(|err| format!("clipboard thread: {err}"))?;
        Ok(Clipboard {
            board: Box::new(PortalBoard { conn, handle }),
            known,
            fetched,
            readers: Default::default(),
        })
    }

    /// A desktop whose portal lends no clipboard shares the one of XWayland.
    fn by_x11() -> Result<Clipboard, String> {
        let known = Known::default();
        let (told, fetched) = channel();
        Ok(Clipboard {
            board: Box::new(crate::xclip::XClip::new(known.clone(), told)?),
            known,
            fetched,
            readers: Default::default(),
        })
    }

    /// Offer it, and let the desktop's own readers have it first.
    fn set(&self, offer: Offer) -> Result<(), String> {
        while self.fetched.try_recv().is_ok() {}
        let text = offer.types.iter().any(|t| t == TEXT[0]);
        self.put(offer)?;
        if text {
            // One that stopped reading is waited for once.
            self.readers
                .set(Some(all_read(&self.fetched, self.readers.get(), FIRST, LATE)));
        }
        Ok(())
    }

    fn put(&self, offer: Offer) -> Result<(), String> {
        *lock(&self.known.offer) = offer.clone();
        self.board.put(&offer.types)
    }

    /// What the user had copied: its text, else its picture.
    fn read(&self) -> Option<Offer> {
        let types = lock(&self.known.theirs).clone()?;
        let kind = TEXT
            .into_iter()
            .chain(["image/png"])
            .find(|t| types.iter().any(|x| x == t))?;
        let data = self.board.read(kind).filter(|d| d.len() as u64 <= KEEP)?;
        let types = match kind {
            "image/png" => vec![kind.into()],
            _ => Offer::text("").types,
        };
        Some(Offer { types, data })
    }

    /// Offer `text`; answers what the user had. When they copied something a
    /// moment before, the clipboard goes to that app instead, and its text would
    /// be pasted: then once more, with what is there now.
    fn offer(&self, text: &str) -> Result<Option<Offer>, String> {
        let ours = || lock(&self.known.theirs).is_none() && !lock(&self.known.offer).types.is_empty();
        if !ours() {
            std::thread::sleep(Duration::from_millis(150)); // word of a copy just made
        }
        for _ in 0..4 {
            let mine = ours();
            let before = if mine {
                Some(lock(&self.known.offer).clone())
            } else {
                self.read()
            };
            let was = self.known.changes.load(Ordering::SeqCst);
            self.set(Offer::text(text))?;
            // The app in front hears of the new clipboard a moment later.
            std::thread::sleep(Duration::from_millis(80));
            let until = Instant::now() + Duration::from_millis(300);
            let told = || self.known.changes.load(Ordering::SeqCst) != was;
            while !told() && lock(&self.known.theirs).is_some() && Instant::now() < until {
                std::thread::sleep(Duration::from_millis(10));
            }
            // Not every desktop tells whose it is now.
            if !told() || lock(&self.known.theirs).is_none() {
                return Ok(before);
            }
        }
        Err("another app keeps the clipboard".into())
    }

    /// Offer `text`, `paste` it, and give the user's own back.
    fn lend(&self, text: &str, paste: impl FnOnce() -> Result<(), String>) -> Result<(), String> {
        let before = self.offer(text)?;
        while self.fetched.try_recv().is_ok() {}
        let pasted = paste().and_then(|()| {
            self.fetched
                .recv_timeout(PASTE)
                .map_err(|_| "the app did not take the pasted text".to_string())
        });
        std::thread::sleep(AFTER);
        self.set(before.unwrap_or_default())?;
        pasted
    }
}

pub(crate) fn lock<T>(m: &Mutex<T>) -> std::sync::MutexGuard<'_, T> {
    m.lock().unwrap_or_else(|e| e.into_inner())
}

/// The strings of an `as`, also the structure `(as)` some desktops send.
fn strings(v: &Value) -> Vec<String> {
    match v {
        Value::Value(inner) => strings(inner),
        Value::Structure(s) => s.fields().first().map(strings).unwrap_or_default(),
        Value::Array(items) => items
            .iter()
            .filter_map(|x| match x {
                Value::Str(s) => Some(s.to_string()),
                _ => None,
            })
            .collect(),
        _ => Vec::new(),
    }
}

// ------------------------------------------------------------------ stop shortcut

/// Whether the shortcuts end with the service of that name: the portal itself,
/// or the desktop's part of it. The GTK one only shows dialogs.
fn carries_shortcuts(name: &str) -> bool {
    name == DESTINATION
        || name
            .strip_prefix("org.freedesktop.impl.portal.desktop.")
            .is_some_and(|desktop| desktop != "gtk")
}

/// This program's portal sessions.
static SESSIONS: Mutex<Vec<OwnedObjectPath>> = Mutex::new(Vec::new());

/// When only the portal crashed, the desktop's part of it keeps our sessions:
/// it would go on sharing the screen, and keep the keys from the next session.
fn close_what_is_left(conn: &Connection) {
    let names = zbus::blocking::fdo::DBusProxy::new(conn).and_then(|bus| Ok(bus.list_names()?));
    for name in names.unwrap_or_default() {
        if name.as_str() != DESTINATION && carries_shortcuts(name.as_str()) {
            for session in lock(&SESSIONS).iter() {
                let _ = conn.call_method(
                    Some(name.as_str()),
                    session,
                    Some("org.freedesktop.impl.portal.Session"),
                    "Close",
                    &(),
                );
            }
        }
    }
}

/// A service that crashes or is replaced takes the shortcuts with it and tells
/// nobody: no signal comes any more, the stop one included. Then `tx` is dropped.
fn watch_services(conn: &Connection, tx: std::sync::Arc<Mutex<Option<Sender<monitor::Signal>>>>) -> Result<(), String> {
    let (conn, bus) = (conn.clone(), zbus::blocking::fdo::DBusProxy::new(conn).map_err(e)?);
    let changes = bus.receive_name_owner_changed().map_err(e)?;
    std::thread::Builder::new()
        .name("colleo-shortcut-watch".into())
        .spawn(move || {
            let gone = changes.into_iter().find_map(|change| {
                let a = change.args().ok()?;
                (a.old_owner().is_some() && carries_shortcuts(a.name().as_str())).then(|| a.name().to_string())
            });
            lock(&tx).take();
            if gone.as_deref() == Some(DESTINATION) {
                close_what_is_left(&conn);
            }
        })
        .map(|_| ())
        .map_err(|err| format!("shortcut thread: {err}"))
}

/// The stop shortcut and the app's own in one portal session, so the desktop
/// asks the user once. `tx` hears the stop one from a thread, `pressed` the
/// app's go down and up. Answers the keys the desktop bound, by id. Fails when
/// the portal backend lacks it or the stop shortcut got no keys.
pub fn start_shortcuts(
    tx: Sender<monitor::Signal>,
    extra: Bindings,
    pressed: Pressed,
) -> Result<HashMap<String, String>, String> {
    const GS: &str = "org.freedesktop.portal.GlobalShortcuts";
    let mut p = Portal::connect()?;
    let session = p.create_session(GS)?;
    let token = p.token();
    let mut o = Options::new();
    o.insert("handle_token", Value::from(token.as_str()));
    let mut props: HashMap<&str, Value> = HashMap::new();
    props.insert("description", Value::from("Stop Colleo (everything it is doing)"));
    props.insert("preferred_trigger", Value::from(monitor::STOP_SHORTCUT_TRIGGER));
    let mut shortcuts = vec![(
        monitor::portal_id(monitor::STOP_SHORTCUT_ID, monitor::STOP_SHORTCUT_TRIGGER),
        props,
    )];
    let triggers: Vec<(&str, String)> = extra.iter().map(|(id, s)| (*id, s.trigger())).collect();
    for (id, trigger) in &triggers {
        let what = match *id {
            hotkeys::TALK => "Hold to talk to Colleo",
            hotkeys::WALKIE => "Hold to talk to your team",
            hotkeys::CALL => "Start or end a call with Colleo",
            hotkeys::STOP => "Stop Colleo, your own keys",
            _ => "Open Colleo",
        };
        let props = HashMap::from([
            ("description", Value::from(what)),
            ("preferred_trigger", Value::from(trigger.as_str())),
        ]);
        shortcuts.push((monitor::portal_id(id, trigger), props));
    }
    let results = p
        .request(
            GS,
            "BindShortcuts",
            &token,
            &(ObjectPath::from(&session), shortcuts, "", o),
        )
        .map_err(|err| monitor::bind_error(err, &p.app_id, &p.registered))?;
    // Only a shortcut the compositor bound to real keys can stop the agent.
    let bound: Vec<(String, String)> = results
        .get("shortcuts")
        .map(|v| parse_shortcuts(v))
        .unwrap_or_default()
        .into_iter()
        .map(|(id, keys)| (monitor::own_id(&id).to_string(), keys))
        .collect();
    monitor::bound_trigger(&bound).map_err(|err| monitor::bind_error(err, &p.app_id, &p.registered))?;
    let proxy = zbus::blocking::proxy::Builder::<zbus::blocking::Proxy>::new(&p.conn)
        .destination(DESTINATION)
        .map_err(e)?
        .path(OBJECT)
        .map_err(e)?
        .interface(GS)
        .map_err(e)?
        .cache_properties(CacheProperties::No)
        .build()
        .map_err(e)?;
    // The one sender: without it, whoever listens knows that nothing can stop the agent any more.
    let tx = std::sync::Arc::new(Mutex::new(Some(tx)));
    watch_services(&p.conn, tx.clone())?;
    let activated = proxy.receive_signal("Activated").map_err(e)?;
    let released = proxy.receive_signal("Deactivated").map_err(e)?;
    let (up, ours) = (pressed.clone(), session.clone());
    let held = std::sync::Arc::new(std::sync::Mutex::new(hotkeys::Held::default()));
    let let_go = held.clone();
    std::thread::Builder::new()
        .name("colleo-shortcut-up".into())
        .spawn(move || {
            for msg in released {
                if let Ok((handle, id, _ts, _o)) = msg
                    .body()
                    .deserialize::<(OwnedObjectPath, String, u64, HashMap<String, OwnedValue>)>()
                    && handle == ours
                    && monitor::shortcut_activated(monitor::own_id(&id)).is_none()
                {
                    let id = monitor::own_id(&id);
                    lock(&let_go).release(id);
                    up(id, false);
                }
            }
        })
        .map_err(|err| format!("shortcut thread: {err}"))?;
    std::thread::Builder::new()
        .name("colleo-stop-shortcut".into())
        .spawn(move || {
            let _keep = (p, session.clone());
            for msg in activated {
                let Ok((handle, id, _ts, _o)) = msg
                    .body()
                    .deserialize::<(OwnedObjectPath, String, u64, HashMap<String, OwnedValue>)>()
                else {
                    continue;
                };
                if handle != session {
                    continue;
                }
                let id = monitor::own_id(&id);
                match monitor::shortcut_activated(id) {
                    Some(ev) => {
                        if !lock(&tx).as_ref().is_some_and(|tx| tx.send(ev).is_ok()) {
                            return;
                        }
                    }
                    None => {
                        if lock(&held).press(id, Instant::now()) {
                            pressed(id, true);
                        }
                    }
                }
            }
        })
        .map_err(|err| format!("shortcut thread: {err}"))?;
    Ok(bound.into_iter().collect())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn streams(props: HashMap<&'static str, Value<'static>>) -> Vec<Stream> {
        parse_streams(&Value::Value(Box::new(Value::from(vec![(99u32, props)]))))
    }

    #[test]
    fn a_stream_keeps_its_pipewire_serial() {
        let props = HashMap::from([
            ("source_type", Value::from(portal::SOURCE_MONITOR)),
            ("pipewire-serial", Value::from(4242u64)),
        ]);
        let want = Stream {
            node: 99,
            source_type: Some(portal::SOURCE_MONITOR),
            serial: Some(4242),
            ..Default::default()
        };
        assert_eq!(streams(props), vec![want]);
    }

    #[test]
    fn the_shortcuts_end_with_the_desktops_own_service() {
        for name in [
            DESTINATION,
            "org.freedesktop.impl.portal.desktop.gnome",
            "org.freedesktop.impl.portal.desktop.kde",
        ] {
            assert!(carries_shortcuts(name), "{name}");
        }
        for name in [
            "org.freedesktop.impl.portal.desktop.gtk",
            "org.freedesktop.impl.portal.Secret",
            "org.gnome.Shell",
        ] {
            assert!(!carries_shortcuts(name), "{name}");
        }
    }

    #[test]
    fn those_who_read_at_once_are_not_the_app_that_pastes() {
        let ms = Duration::from_millis;
        let late = |after: &'static [u64]| {
            let (tx, rx) = channel();
            std::thread::spawn(move || {
                for t in after {
                    std::thread::sleep(ms(*t));
                    let _ = tx.send(());
                }
                std::thread::sleep(ms(900));
            });
            rx
        };
        assert_eq!(
            all_read(&late(&[5, 150]), None, ms(300), ms(800)),
            2,
            "counted at first"
        );
        assert_eq!(
            all_read(&late(&[400]), Some(1), ms(100), ms(800)),
            1,
            "a slow one is waited for"
        );
        assert_eq!(all_read(&late(&[]), None, ms(100), ms(800)), 0);
        let start = Instant::now();
        assert_eq!(all_read(&late(&[]), Some(0), ms(300), ms(800)), 0);
        assert!(start.elapsed() < ms(300), "nobody to wait for");
    }

    #[test]
    fn a_stream_without_a_serial_still_parses() {
        let props = HashMap::from([("size", Value::from((1920i32, 1080i32)))]);
        let want = Stream {
            node: 99,
            size: Some([1920, 1080]),
            ..Default::default()
        };
        assert_eq!(streams(props), vec![want]);
    }
}
