//! AT-SPI accessibles to the core's normalized nodes, and the walk over one
//! application's tree.
//!
//! The walk is pure over [`Source`]: the real source talks D-Bus
//! (`atspi_dbus`, Linux only), tests use a scripted one. Rules it keeps:
//!
//! - Only the application whose D-Bus connection pid is the bound target
//!   (and whose /proc start time matches) is walked. Other applications'
//!   trees are never read: for them only the pid of the connection is asked.
//! - Password text is never read: no Text call is made on it, and nothing
//!   under it is walked or listed.
//! - Hidden subtrees (no SHOWING state) are skipped, and the walk is capped.

use std::collections::HashMap;
use std::time::Instant;

use colleo_client_core::backend::Focus;
use colleo_client_core::privacy::{self, AxNode, ProcessProbe, TargetBinding};

/// AT-SPI role name (Accessible.GetRoleName) to a normalized role. The second
/// value is true for protected text, which is never listed.
pub fn role(name: &str) -> (&'static str, bool) {
    match name {
        "password text" => ("field", true),
        "push button" | "toggle button" | "button" => ("button", false),
        "text" | "entry" | "editbar" => ("field", false),
        "terminal" => ("terminal", false), // not a text field for the focus floor: Return runs a command
        "link" => ("link", false),
        "page tab" => ("tab", false),
        "menu item" | "check menu item" | "radio menu item" => ("menuitem", false),
        "table cell" => ("cell", false),
        "list item" | "table row" | "tree item" => ("row", false),
        "check box" => ("checkbox", false),
        "radio button" => ("radio", false),
        "combo box" => ("combobox", false),
        "slider" | "spin button" => ("slider", false),
        "label" | "static" | "paragraph" | "heading" | "caption" => ("text", false),
        "image" | "icon" => ("image", false),
        "frame" | "window" | "dialog" => ("window", false),
        _ => ("group", false),
    }
}

/// ATSPI_ROLE_PASSWORD_TEXT in AtspiRole (the numeric role, checked as well
/// as the name so a translated role name can not hide a password field).
pub const ROLE_PASSWORD_TEXT: u32 = 40;

/// AtspiRole values of a dialog, an alert and a file chooser: containers
/// whose title and text are the context of the buttons in them (checked as
/// well as the role names, which can be translated).
pub const ROLE_ALERT: u32 = 2;
pub const ROLE_DIALOG: u32 = 16;
pub const ROLE_FILE_CHOOSER: u32 = 19;

/// A dialog, alert or file chooser, by numeric role or role name. Web
/// dialogs (role="dialog", role="alertdialog") map to these in browsers.
pub fn is_dialog(role: u32, role_name: &str) -> bool {
    matches!(role, ROLE_ALERT | ROLE_DIALOG | ROLE_FILE_CHOOSER) || is_dialog_name(role_name)
}

fn is_dialog_name(role_name: &str) -> bool {
    matches!(role_name, "dialog" | "alert" | "file chooser")
}

/// AtspiStateType bits used here.
pub mod state {
    pub const ACTIVE: u32 = 1;
    pub const ENABLED: u32 = 8;
    pub const FOCUSED: u32 = 12;
    pub const SENSITIVE: u32 = 24;
    pub const SHOWING: u32 = 25;
    pub const VISIBLE: u32 = 30;
}

/// Whether `bit` is set in an AT-SPI state set (`au`, 32 states per word).
pub fn has_state(states: &[u32], bit: u32) -> bool {
    states
        .get((bit / 32) as usize)
        .is_some_and(|w| w & (1 << (bit % 32)) != 0)
}

#[derive(Debug, Clone, Default)]
pub struct Accessible {
    pub role_name: String,
    pub name: String,
    pub description: String,
    /// Text interface contents; never read for protected text.
    pub text: Option<String>,
    /// STATE_ENABLED / STATE_SENSITIVE.
    pub enabled: bool,
    /// Component.GetExtents mapped to frame pixels by the backend.
    pub rect: [i64; 4],
    /// A dialog, alert or file chooser by its numeric role (`is_dialog`);
    /// the role name is checked in `to_ax` too.
    pub dialog: bool,
    pub children: Vec<Accessible>,
}

/// Every accessible of one application shares its process, so the backend
/// passes the application's binding (D-Bus connection pid plus /proc start
/// time); the tree of any other application is never walked.
pub fn to_ax(a: &Accessible, app: TargetBinding) -> AxNode {
    let (role, secure) = role(&a.role_name);
    AxNode {
        role: role.to_string(),
        title: some(&a.name),
        label: some(&a.description),
        placeholder: None,
        id: None,
        value: if secure { None } else { a.text.clone() },
        enabled: a.enabled,
        secure,
        owner: Some(app),
        rect: a.rect,
        dialog: !secure && (a.dialog || is_dialog_name(&a.role_name)),
        children: if secure {
            Vec::new()
        } else {
            a.children.iter().map(|c| to_ax(c, app)).collect()
        },
    }
}

fn some(s: &str) -> Option<String> {
    (!s.trim().is_empty()).then(|| s.to_string())
}

// ------------------------------------------------------------------ the walk

/// An accessible object: D-Bus unique name of its application plus object path.
#[derive(Debug, Clone, PartialEq, Eq, Hash)]
pub struct ObjRef {
    pub bus: String,
    pub path: String,
}

/// What one Accessible call batch returns for a node.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct NodeInfo {
    pub role: u32,
    pub role_name: String,
    pub name: String,
    pub description: String,
    pub states: Vec<u32>,
    pub interfaces: Vec<String>,
    /// Component.GetExtents in screen coordinates, when it has Component.
    pub extents: Option<[i32; 4]>,
}

impl NodeInfo {
    pub fn secure(&self) -> bool {
        self.role == ROLE_PASSWORD_TEXT || role(&self.role_name).1
    }
    pub fn has(&self, iface: &str) -> bool {
        self.interfaces
            .iter()
            .any(|i| i == iface || i.rsplit('.').next() == Some(iface))
    }
}

/// The D-Bus side of AT-SPI. The walk calls `text` only for nodes that are
/// not password text.
pub trait Source {
    /// Applications registered with the AT-SPI registry (their root objects).
    fn apps(&mut self) -> Result<Vec<ObjRef>, String>;
    /// Unix pid of the D-Bus connection that owns `bus`.
    fn pid(&mut self, bus: &str) -> Option<u32>;
    fn info(&mut self, obj: &ObjRef) -> Result<NodeInfo, String>;
    fn children(&mut self, obj: &ObjRef) -> Result<Vec<ObjRef>, String>;
    /// Text interface contents, at most `max` characters.
    fn text(&mut self, obj: &ObjRef, max: i32) -> Option<String>;
    /// Application name (the root accessible's Name), for `--private`.
    fn app_name(&mut self, app: &ObjRef) -> Option<String> {
        self.info(app).ok().map(|i| i.name)
    }
    /// Action.DoAction on the first action named in `preferred`. An element
    /// with none of them is refused: action 0 could be anything.
    fn do_action(&mut self, obj: &ObjRef, preferred: &[&str]) -> Result<(), String>;
    fn grab_focus(&mut self, obj: &ObjRef) -> Result<(), String>;
    /// EditableText.InsertText at the caret (the end when there is none).
    fn insert_text(&mut self, obj: &ObjRef, text: &str) -> Result<(), String>;
    /// Have an app that keeps its tree to itself until it is asked show it.
    /// False: it has windows and still says nothing of what is in them.
    fn wake(&mut self, _app: &ObjRef) -> bool {
        true
    }
    /// The app cannot say where on the screen its elements are (GTK 4 answers
    /// 0 0 for each), only where in their window.
    fn within_window_only(&mut self, _app: &ObjRef) -> bool {
        false
    }
    fn states(&mut self, obj: &ObjRef) -> Result<Vec<u32>, String> {
        self.info(obj).map(|i| i.states)
    }
    fn is_password(&mut self, obj: &ObjRef) -> bool {
        self.info(obj).is_ok_and(|i| i.secure())
    }
    /// What has the keyboard under `obj`, found by the app itself; None: it cannot search.
    fn focused(&mut self, _obj: &ObjRef) -> Option<Vec<ObjRef>> {
        None
    }
    fn parent(&mut self, _obj: &ObjRef) -> Option<ObjRef> {
        None
    }
    /// The visible password fields under `obj`, found by the app itself; None: it cannot search.
    fn passwords(&mut self, _obj: &ObjRef) -> Option<Vec<ObjRef>> {
        None
    }
    fn screen_extents(&mut self, obj: &ObjRef) -> Option<[i32; 4]> {
        self.info(obj).ok()?.extents
    }
    /// Component.GetExtents in window coordinates.
    fn window_extents(&mut self, _obj: &ObjRef) -> Option<[i32; 4]> {
        None
    }
}

/// A window of the target as the display server places it, without its shadow.
#[derive(Debug, Clone, PartialEq)]
pub struct Placed {
    pub title: String,
    pub rect: [i32; 4],
}

/// The windows of a process, and how the picture shows them: `from` is the
/// place of its corner in the coordinates of `placed`, `scale` its pixels per
/// one of theirs. The whole screen starts at 0 0; on Wayland the picture is one
/// window, and only an app that still speaks X11 knows places on the screen.
#[derive(Debug, Clone, PartialEq)]
pub struct Layout {
    pub placed: Vec<Placed>,
    pub from: [i32; 2],
    pub scale: f64,
}

impl Layout {
    pub fn screen(placed: Vec<Placed>) -> Layout {
        Layout {
            placed,
            from: [0, 0],
            scale: 1.0,
        }
    }

    /// The layout of a picture of `size` that shows the one of `windows` that
    /// fits it best. Each comes with its outer place, frame and shadow included.
    pub fn of_one(windows: Vec<([i32; 4], Placed)>, size: [f64; 2]) -> Option<Layout> {
        let scale = |r: &[i32; 4], i: usize| size[i] / f64::from(r[i + 2].max(1));
        // The same shape first; of two such, the one of the same size.
        let off = |r: &[i32; 4]| (scale(r, 0) - scale(r, 1)).abs() + 0.1 * (scale(r, 0) - 1.0).abs();
        let shown = windows
            .iter()
            .map(|(r, _)| *r)
            .min_by(|a, b| off(a).total_cmp(&off(b)))?;
        Some(Layout {
            from: [shown[0], shown[1]],
            scale: scale(&shown, 0),
            placed: windows.into_iter().map(|(_, p)| p).collect(),
        })
    }
}

/// The one of `placed` that an app calls `title` and gives `size`: the one with
/// that title nearest in size, else any nearest in size.
fn window<'a>(placed: &'a [Placed], title: &str, size: [i32; 2]) -> Option<&'a Placed> {
    let off = |p: &&Placed| (p.rect[2] - size[0]).abs() + (p.rect[3] - size[1]).abs();
    let named = placed.iter().filter(|p| p.title == title).min_by_key(off);
    named.or_else(|| placed.iter().min_by_key(off))
}

/// The way from the places an app gives in one of its windows to the picture.
#[derive(Debug, Clone, PartialEq)]
pub struct Way {
    /// Pixels per one of the app's: on a fine screen GTK 3 and Chrome count in
    /// points, while X11 has its windows in pixels.
    unit: f64,
    origin: [i32; 2],
    from: [i32; 2],
    scale: f64,
}

impl Way {
    /// For the window called `title` that the app says has `size`. `within`: it
    /// gives places in that window. Without a layout (Wayland names no
    /// positions) the window is centered in the `region` the picture shows.
    pub fn of(layout: Option<&Layout>, within: bool, title: &str, size: [i32; 2], region: [f64; 4]) -> Way {
        // One larger than the screen is cut at its far end.
        let middle = |i: usize| (region[i] + ((region[i + 2] - f64::from(size[i])) / 2.0).max(0.0)).round() as i32;
        let found = layout.and_then(|l| window(&l.placed, title, size));
        let unit = found.map_or(1, |p| (f64::from(p.rect[2]) / f64::from(size[0].max(1))).round() as i32);
        let origin = match found {
            _ if !within => [0, 0],
            Some(p) => [p.rect[0], p.rect[1]],
            None => [middle(0), middle(1)],
        };
        Way {
            unit: f64::from(unit.clamp(1, 4)),
            origin,
            from: layout.map_or([0, 0], |l| l.from),
            scale: layout.map_or(1.0, |l| l.scale),
        }
    }

    pub fn place(&self, [x, y, w, h]: [i32; 4]) -> [i32; 4] {
        let s = |v: i32, by: i32| ((f64::from(v) * self.unit + f64::from(by)) * self.scale).round() as i32;
        let at = |v: i32, i: usize| s(v, self.origin[i] - self.from[i]);
        [at(x, 0), at(y, 1), s(w, 0), s(h, 0)]
    }

    /// The way for what is in a page. On a fine screen Chrome gives the places
    /// of its own buttons in points and those in a page in pixels; the `page`
    /// fills the panel it is in, and so tells how many go into one.
    pub fn into_page(&self, page: [i32; 4], panel: [i32; 4]) -> Way {
        let [across, down] = [2, 3].map(|i| f64::from(page[i]) / f64::from(panel[i].max(1)));
        let finer = across > 1.05 && (across - down).abs() < 0.02 * across;
        Way {
            unit: if finer { self.unit / across } else { self.unit },
            ..self.clone()
        }
    }
}

/// The role of a page in a browser.
pub const PAGE: &str = "document web";
pub const MAX_NODES: usize = 3000;
pub const MAX_DEPTH: usize = 48;
pub const MAX_TEXT: i32 = 500;
/// Actions tried in order for `press #N`.
pub const PRESS_ACTIONS: [&str; 6] = ["click", "press", "activate", "toggle", "jump", "open"];

/// Index of the first `preferred` action of an element with `count`
/// actions, matched on each action's untranslated name (Action.GetName).
/// GetActions and GetLocalizedName give the desktop language's name
/// ("Klicken" in German, "clicar" in Portuguese), which never matches the
/// English list. `untranslated(i)` is None when GetName fails; that index
/// then falls back to its name from GetActions, `localized[i]`.
pub fn press_action_index(
    count: usize,
    localized: &[String],
    mut untranslated: impl FnMut(i32) -> Option<String>,
    preferred: &[&str],
) -> Option<i32> {
    let names: Vec<String> = (0..count)
        .map(|i| {
            untranslated(i as i32)
                .or_else(|| localized.get(i).cloned())
                .unwrap_or_default()
                .to_lowercase()
        })
        .collect();
    preferred
        .iter()
        .find_map(|p| names.iter().position(|n| n == p))
        .map(|i| i as i32)
}

/// One listed element and the object it came from (for acting on it).
#[derive(Debug, Clone, PartialEq)]
pub struct Listed {
    pub role: String,
    pub title: Option<String>,
    pub label: Option<String>,
    pub rect: [i64; 4],
    pub focused: bool,
    pub obj: ObjRef,
}

/// Screen extents to pixels of a frame that shows `region` at `frame` size.
pub fn to_frame(e: [i32; 4], region: [f64; 4], frame: [u32; 2]) -> [i64; 4] {
    let sx = frame[0] as f64 / region[2];
    let sy = frame[1] as f64 / region[3];
    [
        ((e[0] as f64 - region[0]) * sx).round() as i64,
        ((e[1] as f64 - region[1]) * sy).round() as i64,
        (e[2] as f64 * sx).round() as i64,
        (e[3] as f64 * sy).round() as i64,
    ]
}

/// The bound target's application roots: only connections whose pid is the
/// target and whose process start time still matches.
pub fn target_apps(
    src: &mut dyn Source,
    target: TargetBinding,
    probe: &dyn ProcessProbe,
) -> Result<Vec<ObjRef>, String> {
    let mut out = Vec::new();
    for app in src.apps()? {
        if src.pid(&app.bus) == Some(target.pid) && probe.start_time(target.pid) == Some(target.start_time) {
            out.push(app);
        }
    }
    Ok(out)
}

struct Walk<'a> {
    src: &'a mut dyn Source,
    target: TargetBinding,
    probe: &'a dyn ProcessProbe,
    /// Every bus name met so far, and whether it is the target's.
    buses: HashMap<String, bool>,
    region: [f64; 4],
    frame: [u32; 2],
    nodes: usize,
    listed: Vec<Listed>,
    layout: Option<Layout>,
    /// From the places in the window being read to the picture.
    way: Option<Way>,
    /// What is read is in a page.
    paged: bool,
    within: bool,
}

impl Walk<'_> {
    /// A child can live on another connection (an embedded plug, a
    /// misbehaving toolkit): it is walked only when that connection's pid
    /// is the target too.
    fn owned_by_target(&mut self, bus: &str) -> bool {
        if let Some(ok) = self.buses.get(bus) {
            return *ok;
        }
        let ok = self.src.pid(bus) == Some(self.target.pid)
            && self.probe.start_time(self.target.pid) == Some(self.target.start_time);
        self.buses.insert(bus.to_string(), ok);
        ok
    }

    /// `around`: where the app says the one it is in has its place.
    fn node(&mut self, obj: &ObjRef, depth: usize, around: Option<[i32; 4]>) -> Option<Accessible> {
        if depth > MAX_DEPTH || self.nodes >= MAX_NODES {
            return None;
        }
        self.nodes += 1;
        let mut info = self.src.info(obj).ok()?;
        if self.within && info.extents.is_some() {
            info.extents = Some(self.src.window_extents(obj).unwrap_or_default());
        }
        if depth == 1 {
            let [_, _, w, h] = info.extents.unwrap_or_default();
            let way = Way::of(self.layout.as_ref(), self.within, &info.name, [w, h], self.region);
            self.way = Some(way);
        }
        // The application root has no SHOWING state; below it, hidden
        // subtrees (other tabs, closed menus) are skipped.
        if depth > 0 && !has_state(&info.states, state::SHOWING) {
            return None;
        }
        let said = info.extents;
        let outside = (self.way.clone(), self.paged);
        if !self.paged && info.role_name == PAGE {
            self.paged = true;
            if let (Some(way), Some(page), Some(panel)) = (&self.way, said, around) {
                self.way = Some(way.into_page(page, panel));
            }
        }
        if let Some(way) = &self.way {
            info.extents = info.extents.map(|e| way.place(e));
        }
        let secure = info.secure();
        let rect = info
            .extents
            .map(|e| to_frame(e, self.region, self.frame))
            .unwrap_or([0, 0, 0, 0]);
        let role_name = if secure {
            "password text".to_string()
        } else {
            info.role_name.clone()
        };
        let (norm, _) = role(&role_name);
        // Password text: no Text call, no children, never listed.
        let text = if !secure && matches!(norm, "field" | "terminal") && info.has("Text") {
            self.src.text(obj, MAX_TEXT)
        } else {
            None
        };
        let enabled = has_state(&info.states, state::ENABLED) || has_state(&info.states, state::SENSITIVE);
        let mut a = Accessible {
            role_name,
            name: info.name.clone(),
            description: info.description.clone(),
            text,
            enabled,
            rect,
            dialog: !secure && is_dialog(info.role, &info.role_name),
            children: Vec::new(),
        };
        if secure {
            return Some(a);
        }
        self.listed.push(Listed {
            role: norm.to_string(),
            title: some(&a.name),
            label: some(&a.description),
            rect,
            focused: has_state(&info.states, state::FOCUSED),
            obj: obj.clone(),
        });
        for child in self.src.children(obj).unwrap_or_default() {
            if child.bus != obj.bus && !self.owned_by_target(&child.bus) {
                continue;
            }
            if let Some(c) = self.node(&child, depth + 1, said) {
                a.children.push(c);
            }
        }
        if self.paged && !outside.1 {
            (self.way, self.paged) = outside;
        }
        Some(a)
    }
}

/// Walk the target's applications into nodes (rects in frame pixels), and
/// the objects behind every listable node.
pub fn read_tree(
    src: &mut dyn Source,
    target: TargetBinding,
    probe: &dyn ProcessProbe,
    region: [f64; 4],
    frame: [u32; 2],
    layout: Option<Layout>,
) -> Result<(Vec<AxNode>, Vec<Listed>), String> {
    let apps = target_apps(src, target, probe)?;
    let buses = apps.iter().map(|a| (a.bus.clone(), true)).collect();
    let mut w = Walk {
        src,
        target,
        probe,
        buses,
        region,
        frame,
        nodes: 0,
        listed: Vec::new(),
        layout,
        way: None,
        paged: false,
        within: false,
    };
    let mut roots = Vec::new();
    for app in &apps {
        w.src.wake(app);
        // Wayland tells its apps nothing of where their windows are, so none can say it.
        w.within = w.layout.is_none() || w.src.within_window_only(app);
        if let Some(a) = w.node(app, 0, None) {
            roots.push(to_ax(&a, target));
        }
    }
    Ok((roots, w.listed))
}

/// Longest name of a focused element, in characters (as on macOS).
const NAME_LIMIT: usize = 120;
/// How far up its name and its dialog are looked for.
const ANCESTORS: usize = 12;
/// Nodes read under a dialog for its text.
const DIALOG_NODES: usize = 80;

/// What has the keyboard in the target: `known`, else what the app finds itself,
/// else a walk that ends at `until`. A password field is only named as one.
pub fn focus(
    src: &mut dyn Source,
    target: TargetBinding,
    probe: &dyn ProcessProbe,
    known: Option<ObjRef>,
    until: Instant,
) -> Option<Focus> {
    let apps = target_apps(src, target, probe).ok()?;
    let obj = known.or_else(|| apps.iter().find_map(|app| find_focused(src, app, until)))?;
    let info = src.info(&obj).ok()?;
    if info.secure() {
        return Some(Focus {
            role: "AXSecureTextField".into(),
            ..Default::default()
        });
    }
    let short = |s: &str| s.trim().chars().take(NAME_LIMIT).collect::<String>();
    let own = |i: &NodeInfo| {
        short(if i.name.trim().is_empty() {
            &i.description
        } else {
            &i.name
        })
    };
    let mut out = Focus {
        role: role(&info.role_name).0.into(),
        title: own(&info),
        context: String::new(),
    };
    let mut at = obj;
    for _ in 0..ANCESTORS {
        let Some(up) = src.parent(&at).filter(|p| p.bus == at.bus) else {
            break;
        };
        let Ok(info) = src.info(&up) else { break };
        if info.role_name == "application" {
            break;
        }
        let dialog = is_dialog(info.role, &info.role_name);
        if out.title.is_empty() && !dialog && role(&info.role_name).0 != "window" {
            out.title = own(&info);
        }
        if dialog && out.context.is_empty() {
            let mut left = DIALOG_NODES;
            if let Some(d) = dialog_nodes(src, &up, &mut left) {
                out.context = privacy::dialog_text(&to_ax(&d, target), target);
            }
        }
        if !out.title.is_empty() && !out.context.is_empty() {
            break;
        }
        at = up;
    }
    Some(out)
}

/// A dialog and what is in it, for its text. Nothing of a password field.
fn dialog_nodes(src: &mut dyn Source, obj: &ObjRef, left: &mut usize) -> Option<Accessible> {
    *left = left.checked_sub(1)?;
    let info = src.info(obj).ok()?;
    if !has_state(&info.states, state::SHOWING) || info.secure() {
        return None;
    }
    let kids = src.children(obj).unwrap_or_default();
    Some(Accessible {
        role_name: info.role_name,
        name: info.name,
        description: info.description,
        children: kids
            .iter()
            .filter(|k| k.bus == obj.bus)
            .filter_map(|k| dialog_nodes(src, k, left))
            .collect(),
        ..Default::default()
    })
}

fn find_focused(src: &mut dyn Source, app: &ObjRef, until: Instant) -> Option<ObjRef> {
    if let Some(found) = src.focused(app) {
        return found.into_iter().next_back();
    }
    let mut stack = src.children(app).ok()?;
    let mut found = None;
    while let Some(o) = stack.pop() {
        if Instant::now() > until {
            break;
        }
        let Ok(states) = src.states(&o) else { continue };
        if has_state(&states, state::FOCUSED) {
            found = Some(o.clone()); // and maybe something in it
            stack.clear();
        }
        if has_state(&states, state::SHOWING) {
            stack.extend(
                src.children(&o)
                    .unwrap_or_default()
                    .into_iter()
                    .filter(|k| k.bus == o.bus),
            );
        }
    }
    found
}

/// The listed object an element of the table refers to (same role, title,
/// label and rect as the last walk saw).
pub fn find<'a>(
    listed: &'a [Listed],
    role: &str,
    title: Option<&String>,
    label: Option<&String>,
    rect: [i64; 4],
) -> Option<&'a Listed> {
    listed
        .iter()
        .find(|l| l.role == role && l.title.as_ref() == title && l.label.as_ref() == label && l.rect == rect)
}

#[cfg(test)]
pub mod tests {
    use super::*;
    use colleo_client_core::privacy::element_table;
    use std::collections::HashMap;

    #[test]
    fn a_press_is_found_whatever_the_desktop_language() {
        // #1142: GTK under LANG=de_DE names a button's action "Klicken" in
        // GetActions; GetName(0) still says "click".
        let localized = vec!["Klicken".to_string()];
        let untranslated = |i: i32| (i == 0).then(|| "click".to_string());
        assert_eq!(press_action_index(1, &localized, untranslated, &PRESS_ACTIONS), Some(0));

        // A check box under pt_BR: "alternar" is "toggle", and the
        // preferred order still holds across indexes.
        let localized = vec!["alternar".to_string(), "clicar".to_string()];
        let names = ["toggle", "click"];
        let untranslated = |i: i32| names.get(i as usize).map(|n| n.to_string());
        assert_eq!(press_action_index(2, &localized, untranslated, &PRESS_ACTIONS), Some(1));
    }

    #[test]
    fn an_unknown_action_is_never_pressed_in_any_language() {
        // "Löschen" is "delete": no press-like name, so nothing is chosen,
        // even though it is action 0.
        let localized = vec!["Löschen".to_string()];
        let untranslated = |_: i32| Some("delete".to_string());
        assert_eq!(press_action_index(1, &localized, untranslated, &PRESS_ACTIONS), None);
        assert_eq!(press_action_index(0, &[], |_: i32| None, &PRESS_ACTIONS), None);
    }

    #[test]
    fn a_failed_get_name_falls_back_to_the_listed_name() {
        // An English desktop's listed names are the untranslated ones.
        let localized = vec!["expand".to_string(), "Press".to_string()];
        assert_eq!(
            press_action_index(2, &localized, |_: i32| None, &PRESS_ACTIONS),
            Some(1)
        );
    }

    #[test]
    fn a_terminal_is_not_a_text_field() {
        // The brain treats "field" as a text field that keeps focus; Return
        // in a terminal runs a command, so it gets its own role.
        assert_eq!(role("terminal"), ("terminal", false));
        assert_eq!(role("entry"), ("field", false));
    }

    #[test]
    fn protected_text_is_never_listed() {
        let app = TargetBinding { pid: 3, start_time: 4 };
        let acc = |role: &str, name: &str, rect| Accessible {
            role_name: role.into(),
            name: name.into(),
            enabled: true,
            rect,
            ..Default::default()
        };
        let mut pw = acc("password text", "Password", [0, 30, 100, 20]);
        pw.text = Some("secret".into());
        let mut win = acc("frame", "Login", [0, 0, 300, 200]);
        win.children = vec![
            acc("entry", "User", [0, 0, 100, 20]),
            pw,
            acc("push button", "Log in", [0, 60, 80, 20]),
        ];
        let node = to_ax(&win, app);
        assert!(node.children[1].secure && node.children[1].value.is_none());
        let (table, _) = element_table(&[node], app, [300, 200]);
        let names: Vec<_> = table.iter().map(|e| e.title.clone().unwrap()).collect();
        assert_eq!(names, ["User", "Log in"]);
        assert_eq!(role("spin button"), ("slider", false));
        assert_eq!(role("unknown thing"), ("group", false));
    }

    #[test]
    fn a_button_in_a_dialog_or_alert_carries_its_text() {
        let app = TargetBinding { pid: 3, start_time: 4 };
        let acc = |role: &str, name: &str, rect| Accessible {
            role_name: role.into(),
            name: name.into(),
            enabled: true,
            rect,
            ..Default::default()
        };
        for (role_name, numeric) in [
            ("dialog", false),
            ("alert", false),
            ("file chooser", false),
            ("Dialogfenster", true),
        ] {
            let mut d = acc(role_name, "Delete report?", [0, 0, 300, 200]);
            d.dialog = numeric; // a translated role name: the walk sets it from the numeric role
            d.children = vec![
                acc("label", "This cannot be undone.", [10, 10, 200, 20]),
                acc("push button", "OK", [10, 100, 80, 20]),
            ];
            let mut win = acc("frame", "Reports", [0, 0, 300, 200]);
            win.children = vec![acc("push button", "New", [200, 150, 80, 20]), d];
            let (table, _) = element_table(&[to_ax(&win, app)], app, [300, 200]);
            let by = |t: &str| {
                table
                    .iter()
                    .find(|e| e.title.as_deref() == Some(t))
                    .unwrap()
                    .dialog
                    .clone()
            };
            assert_eq!(
                by("OK").as_deref(),
                Some("Delete report? This cannot be undone."),
                "{role_name}"
            );
            assert_eq!(by("New"), None, "{role_name}: outside the dialog");
        }
        assert!(is_dialog(ROLE_DIALOG, "Dialog") && is_dialog(ROLE_ALERT, "") && is_dialog(ROLE_FILE_CHOOSER, ""));
        assert!(!is_dialog(23, "frame") && !is_dialog(39, "panel"));
    }

    /// A scripted AT-SPI bus: two applications, one of them the target.
    #[derive(Default)]
    pub struct FakeBus {
        pub pids: HashMap<String, u32>,
        pub nodes: HashMap<ObjRef, (NodeInfo, Vec<ObjRef>, Option<String>)>,
        pub text_reads: Vec<ObjRef>,
        pub info_reads: Vec<ObjRef>,
        pub acted: Vec<(String, ObjRef)>,
        /// As GTK 4: 0 0 on the screen, the fixture's places within its window at 100 100.
        pub gtk4: bool,
        /// As Chrome before anyone asked for its tree.
        pub asleep: bool,
        /// Answers `passwords`.
        pub searches: bool,
    }

    pub fn obj(bus: &str, path: &str) -> ObjRef {
        ObjRef {
            bus: bus.into(),
            path: path.into(),
        }
    }

    pub fn showing() -> Vec<u32> {
        vec![
            (1 << state::ENABLED) | (1 << state::SENSITIVE) | (1 << state::SHOWING) | (1 << state::VISIBLE),
            0,
        ]
    }

    impl FakeBus {
        #[allow(clippy::too_many_arguments)]
        pub fn add(
            &mut self,
            o: ObjRef,
            role_name: &str,
            role: u32,
            name: &str,
            ext: [i32; 4],
            kids: Vec<ObjRef>,
            text: Option<&str>,
        ) {
            let mut interfaces = vec![
                "org.a11y.atspi.Accessible".to_string(),
                "org.a11y.atspi.Component".to_string(),
            ];
            if text.is_some() {
                interfaces.push("org.a11y.atspi.Text".into());
                interfaces.push("org.a11y.atspi.EditableText".into());
            }
            let info = NodeInfo {
                role,
                role_name: role_name.into(),
                name: name.into(),
                description: String::new(),
                states: if role_name == "application" {
                    vec![0, 0]
                } else {
                    showing()
                },
                interfaces,
                extents: Some(ext),
            };
            self.nodes.insert(o, (info, kids, text.map(str::to_string)));
        }

        /// Target app `:1.5` (pid 10): window > [Name entry, password, Go button, hidden panel > secret button,
        /// a plug embedded from the other app, a plug on the target's second connection `:1.7`].
        /// Other app `:1.9` (pid 20): one button.
        pub fn fixture() -> FakeBus {
            let mut b = FakeBus::default();
            b.pids.insert(":1.5".into(), 10);
            b.pids.insert(":1.7".into(), 10);
            b.pids.insert(":1.9".into(), 20);
            let root = "/org/a11y/atspi/accessible/root";
            b.add(
                obj(":1.5", root),
                "application",
                75,
                "gtk_fixture",
                [0, 0, 0, 0],
                vec![obj(":1.5", "/w")],
                None,
            );
            b.add(
                obj(":1.5", "/w"),
                "frame",
                23,
                "Colleo Fixture",
                [100, 100, 400, 300],
                vec![
                    obj(":1.5", "/name"),
                    obj(":1.5", "/pw"),
                    obj(":1.5", "/go"),
                    obj(":1.5", "/hidden"),
                    obj(":1.9", "/b"),
                    obj(":1.7", "/plug"),
                ],
                None,
            );
            b.add(
                obj(":1.7", "/plug"),
                "push button",
                43,
                "Plug",
                [110, 210, 80, 30],
                vec![],
                None,
            );
            b.add(
                obj(":1.5", "/name"),
                "text",
                61,
                "Name",
                [110, 110, 200, 24],
                vec![],
                Some("Ada"),
            );
            b.add(
                obj(":1.5", "/pw"),
                "password text",
                ROLE_PASSWORD_TEXT,
                "Password",
                [110, 140, 200, 24],
                vec![obj(":1.5", "/pw/inner")],
                Some("hunter2"),
            );
            b.add(
                obj(":1.5", "/pw/inner"),
                "label",
                29,
                "inner",
                [110, 140, 10, 10],
                vec![],
                None,
            );
            b.add(
                obj(":1.5", "/go"),
                "push button",
                43,
                "Go",
                [110, 170, 80, 30],
                vec![],
                None,
            );
            b.add(
                obj(":1.5", "/hidden"),
                "panel",
                39,
                "Hidden",
                [0, 0, 10, 10],
                vec![obj(":1.5", "/secret")],
                None,
            );
            b.nodes.get_mut(&obj(":1.5", "/hidden")).unwrap().0.states = vec![1 << state::ENABLED, 0];
            b.add(
                obj(":1.5", "/secret"),
                "push button",
                43,
                "Secret",
                [0, 0, 10, 10],
                vec![],
                None,
            );
            b.add(
                obj(":1.9", root),
                "application",
                75,
                "other",
                [0, 0, 0, 0],
                vec![obj(":1.9", "/b")],
                None,
            );
            b.add(
                obj(":1.9", "/b"),
                "push button",
                43,
                "Other app",
                [0, 0, 50, 20],
                vec![],
                None,
            );
            b
        }
    }

    impl Source for FakeBus {
        fn parent(&mut self, obj: &ObjRef) -> Option<ObjRef> {
            self.nodes
                .iter()
                .find(|(_, (_, kids, _))| kids.contains(obj))
                .map(|(o, _)| o.clone())
        }
        fn passwords(&mut self, _obj: &ObjRef) -> Option<Vec<ObjRef>> {
            self.searches.then(|| {
                let secret = |(_, (i, ..)): &(&ObjRef, &(NodeInfo, Vec<ObjRef>, Option<String>))| i.secure();
                self.nodes.iter().filter(secret).map(|(o, _)| o.clone()).collect()
            })
        }

        fn wake(&mut self, _app: &ObjRef) -> bool {
            !self.asleep
        }
        fn within_window_only(&mut self, _app: &ObjRef) -> bool {
            self.gtk4
        }
        fn window_extents(&mut self, o: &ObjRef) -> Option<[i32; 4]> {
            let [x, y, w, h] = self.nodes.get(o)?.0.extents?;
            Some([x - 100, y - 100, w, h])
        }
        fn apps(&mut self) -> Result<Vec<ObjRef>, String> {
            let root = "/org/a11y/atspi/accessible/root";
            let mut apps: Vec<ObjRef> = self
                .pids
                .keys()
                .map(|b| obj(b, root))
                .filter(|o| self.nodes.contains_key(o))
                .collect();
            apps.sort_by(|a, b| a.bus.cmp(&b.bus));
            Ok(apps)
        }
        fn pid(&mut self, bus: &str) -> Option<u32> {
            self.pids.get(bus).copied()
        }
        fn info(&mut self, o: &ObjRef) -> Result<NodeInfo, String> {
            self.info_reads.push(o.clone());
            self.nodes.get(o).map(|n| n.0.clone()).ok_or("gone".into())
        }
        fn children(&mut self, o: &ObjRef) -> Result<Vec<ObjRef>, String> {
            self.nodes.get(o).map(|n| n.1.clone()).ok_or("gone".into())
        }
        fn text(&mut self, o: &ObjRef, _max: i32) -> Option<String> {
            self.text_reads.push(o.clone());
            self.nodes.get(o).and_then(|n| n.2.clone())
        }
        fn do_action(&mut self, o: &ObjRef, _preferred: &[&str]) -> Result<(), String> {
            self.acted.push(("press".into(), o.clone()));
            Ok(())
        }
        fn grab_focus(&mut self, o: &ObjRef) -> Result<(), String> {
            self.acted.push(("focus".into(), o.clone()));
            Ok(())
        }
        fn insert_text(&mut self, o: &ObjRef, text: &str) -> Result<(), String> {
            self.acted.push((format!("insert {text}"), o.clone()));
            Ok(())
        }
    }

    pub struct Alive(pub HashMap<u32, u64>);
    impl ProcessProbe for Alive {
        fn start_time(&self, pid: u32) -> Option<u64> {
            self.0.get(&pid).copied()
        }
    }

    #[test]
    fn walks_only_the_target_and_never_reads_password_text() {
        let mut bus = FakeBus::fixture();
        let target = TargetBinding { pid: 10, start_time: 7 };
        let probe = Alive(HashMap::from([(10, 7), (20, 9)]));
        // Frame shows global [100,100,400,300] at 800x600 (scale 2).
        let (roots, listed) = read_tree(
            &mut bus,
            target,
            &probe,
            [100.0, 100.0, 400.0, 300.0],
            [800, 600],
            Some(Layout::screen(vec![])),
        )
        .unwrap();
        assert!(
            bus.info_reads.iter().all(|o| o.bus != ":1.9"),
            "the other app's objects are never read, even embedded"
        );
        assert!(
            bus.info_reads.contains(&obj(":1.7", "/plug")),
            "the target's own second connection is read"
        );
        assert_eq!(
            bus.text_reads,
            vec![obj(":1.5", "/name")],
            "password text is never read"
        );
        assert!(
            !bus.info_reads.contains(&obj(":1.5", "/pw/inner")),
            "nothing under a password field is walked"
        );
        assert!(
            !bus.info_reads.contains(&obj(":1.5", "/secret")),
            "hidden subtrees are skipped"
        );
        let (table, _) = colleo_client_core::privacy::element_table(&roots, target, [800, 600]);
        let rows: Vec<_> = table
            .iter()
            .map(|e| {
                (
                    e.role.as_str(),
                    e.title.clone().unwrap(),
                    e.value.clone(),
                    [e.x, e.y, e.w, e.h],
                )
            })
            .collect();
        assert_eq!(
            rows,
            vec![
                ("field", "Name".to_string(), Some("Ada".to_string()), [20, 20, 400, 48]),
                ("button", "Go".to_string(), None, [20, 140, 160, 60]),
                ("button", "Plug".to_string(), None, [20, 220, 160, 60]),
            ]
        );
        let go = find(&listed, "button", Some(&"Go".to_string()), None, [20, 140, 160, 60]).unwrap();
        assert_eq!(go.obj, obj(":1.5", "/go"));
        assert!(find(&listed, "field", Some(&"Password".to_string()), None, [20, 80, 400, 48]).is_none());

        // A reused pid (other start time) reads nothing at all.
        let mut bus = FakeBus::fixture();
        let reused = TargetBinding {
            pid: 10,
            start_time: 99,
        };
        let (roots, listed) = read_tree(
            &mut bus,
            reused,
            &probe,
            [0.0, 0.0, 10.0, 10.0],
            [10, 10],
            Some(Layout::screen(vec![])),
        )
        .unwrap();
        assert!(roots.is_empty() && listed.is_empty() && bus.info_reads.is_empty());
    }

    #[test]
    fn the_walk_marks_a_dialog_by_its_numeric_role() {
        // A translated role name: the numeric role still makes it a dialog.
        let mut bus = FakeBus::fixture();
        bus.add(
            obj(":1.5", "/dlg"),
            "Dialogfenster",
            ROLE_DIALOG,
            "Delete report?",
            [150, 150, 200, 100],
            vec![obj(":1.5", "/dlg/msg"), obj(":1.5", "/dlg/ok")],
            None,
        );
        bus.add(
            obj(":1.5", "/dlg/msg"),
            "label",
            29,
            "This cannot be undone.",
            [160, 160, 150, 20],
            vec![],
            None,
        );
        bus.add(
            obj(":1.5", "/dlg/ok"),
            "push button",
            43,
            "OK",
            [160, 200, 60, 20],
            vec![],
            None,
        );
        bus.nodes
            .get_mut(&obj(":1.5", "/w"))
            .unwrap()
            .1
            .push(obj(":1.5", "/dlg"));
        let target = TargetBinding { pid: 10, start_time: 7 };
        let probe = Alive(HashMap::from([(10, 7)]));
        let (roots, _) = read_tree(
            &mut bus,
            target,
            &probe,
            [100.0, 100.0, 400.0, 300.0],
            [400, 300],
            Some(Layout::screen(vec![])),
        )
        .unwrap();
        let (table, _) = element_table(&roots, target, [400, 300]);
        let dialog = |t: &str| {
            table
                .iter()
                .find(|e| e.title.as_deref() == Some(t))
                .unwrap()
                .dialog
                .clone()
        };
        assert_eq!(dialog("OK").as_deref(), Some("Delete report? This cannot be undone."));
        assert_eq!(dialog("Go"), None);
    }

    #[test]
    fn states_and_mapping() {
        assert!(has_state(&showing(), state::SHOWING));
        assert!(!has_state(&[0, 0], state::ENABLED));
        assert!(!has_state(&[], state::ENABLED));
        assert!(has_state(&[0, 1], 32));
        assert_eq!(
            to_frame([150, 150, 10, 10], [100.0, 100.0, 200.0, 200.0], [400, 400]),
            [100, 100, 20, 20]
        );
        let info = NodeInfo {
            role: ROLE_PASSWORD_TEXT,
            role_name: "Passworttext".into(),
            ..Default::default()
        };
        assert!(info.secure(), "the numeric role wins over a translated name");
    }

    #[test]
    fn an_app_that_only_knows_places_in_its_window_gets_the_window_s_place() {
        let target = TargetBinding { pid: 10, start_time: 7 };
        let probe = Alive(HashMap::from([(10, 7)]));
        let at = |title: &str, rect| Placed {
            title: title.into(),
            rect,
        };
        let two = vec![
            at("Another", [0, 0, 400, 300]),
            at("Colleo Fixture", [900, 500, 402, 300]),
        ];
        // The frame shows 10 px around the window (its shadow).
        let framed = |p: &Placed| {
            (
                [p.rect[0] - 10, p.rect[1] - 10, p.rect[2] + 18, p.rect[3] + 20],
                p.clone(),
            )
        };
        let one = Layout::of_one(two.iter().map(framed).collect(), [420.0, 320.0]);
        assert_eq!(
            one.as_ref().map(|l| l.from),
            Some([890, 490]),
            "the window of that size"
        );
        assert_eq!(Layout::of_one(vec![], [420.0, 320.0]), None);
        for (layout, region) in [
            (Some(Layout::screen(two)), [890.0, 490.0, 420.0, 320.0]),
            (one, [0.0, 0.0, 420.0, 320.0]),  // Wayland, an app that speaks X11
            (None, [0.0, 0.0, 420.0, 320.0]), // Wayland: no list
        ] {
            let mut bus = FakeBus::fixture();
            bus.gtk4 = true;
            let (roots, _) = read_tree(&mut bus, target, &probe, region, [420, 320], layout).unwrap();
            let (table, _) = element_table(&roots, target, [420, 320]);
            let go = table.iter().find(|e| e.title.as_deref() == Some("Go")).unwrap();
            assert_eq!([go.x, go.y, go.w, go.h], [20, 80, 80, 30]);
        }
    }

    #[test]
    fn the_focused_element_has_its_name_and_the_dialog_around_it() {
        let target = TargetBinding { pid: 10, start_time: 7 };
        let alive = Alive(HashMap::from([(10, 7)]));
        let look = |b: &mut FakeBus| {
            focus(
                b,
                target,
                &alive,
                None,
                Instant::now() + std::time::Duration::from_secs(1),
            )
        };
        let mut b = FakeBus::fixture();
        assert_eq!(look(&mut b), None, "nothing has the keyboard");
        let own = |b: &mut FakeBus, path: &str| {
            let states = &mut b.nodes.get_mut(&obj(":1.5", path)).unwrap().0.states;
            states[0] ^= 1 << state::FOCUSED;
        };
        own(&mut b, "/go");
        let go = look(&mut b).unwrap();
        assert_eq!(
            (go.role.as_str(), go.title.as_str(), go.context.as_str()),
            ("button", "Go", "")
        );
        let window = &mut b.nodes.get_mut(&obj(":1.5", "/w")).unwrap().0;
        (window.role, window.name) = (ROLE_DIALOG, "Delete the report?".into());
        assert_eq!(look(&mut b).unwrap().context, "Delete the report?");
        own(&mut b, "/go");
        own(&mut b, "/pw");
        let pw = look(&mut b).unwrap();
        assert_eq!((pw.role.as_str(), pw.title.as_str()), ("AXSecureTextField", ""));
        assert!(b.text_reads.is_empty());
        // Another app's focused element is none of its business.
        own(&mut b, "/pw");
        b.nodes.get_mut(&obj(":1.9", "/b")).unwrap().0.states[0] |= 1 << state::FOCUSED;
        assert_eq!(look(&mut b), None);
    }
}
