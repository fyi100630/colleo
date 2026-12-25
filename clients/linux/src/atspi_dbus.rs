//! The AT-SPI bus over zbus (Linux only): the registry's applications, the
//! pid behind each connection, and per-object Accessible, Component, Text,
//! Action and EditableText calls. The walk rules live in `atspi`.
//!
//! Never run on real Linux by its author: cross-checked from macOS; the Xvfb
//! end-to-end test exercises it against at-spi2-core and a GTK app.

use std::collections::HashMap;
use std::time::{Duration, Instant};

use serde::Serialize;
use serde::de::DeserializeOwned;
use zbus::blocking::Connection;
use zbus::zvariant::{DynamicType, OwnedObjectPath, OwnedValue, Type, Value};

use crate::atspi::{NodeInfo, ObjRef, Source, has_state, press_action_index, state};

const REGISTRY: &str = "org.a11y.atspi.Registry";
const ROOT: &str = "/org/a11y/atspi/accessible/root";
const ACCESSIBLE: &str = "org.a11y.atspi.Accessible";
const COLLECTION: &str = "org.a11y.atspi.Collection";
const COMPONENT: &str = "org.a11y.atspi.Component";
const TEXT: &str = "org.a11y.atspi.Text";
const EDITABLE: &str = "org.a11y.atspi.EditableText";
const ACTION: &str = "org.a11y.atspi.Action";
/// Actions read of one element. Real ones have a few; an app can claim any number.
const MAX_ACTIONS: usize = 64;
const APPLICATION: &str = "org.a11y.atspi.Application";
/// ATSPI_COORD_TYPE_SCREEN.
const COORD_SCREEN: u32 = 0;
/// ATSPI_COORD_TYPE_WINDOW.
const COORD_WINDOW: u32 = 1;
/// A busy application must not stall the client.
const CALL_TIMEOUT: Duration = Duration::from_millis(1500);
/// The accessibility bus starts with the first question on Colleo's own screen.
const START_TIMEOUT: Duration = Duration::from_secs(10);

/// How long an app that was just asked for its tree may take to show it,
/// and after how long without one it counts as an app that has none.
const WAKE: Duration = Duration::from_secs(1);
const MUTE: Duration = Duration::from_secs(6);

fn e<E: std::fmt::Display>(err: E) -> String {
    format!("at-spi: {err}")
}

pub struct DbusSource {
    conn: Connection,
    /// The apps asked for their tree (`wake`), and since when one shows none.
    woken: HashMap<String, Option<Instant>>,
}

impl DbusSource {
    /// Connect to the accessibility bus (its address comes from the session
    /// bus), turning toolkit accessibility on for apps that wait for it.
    /// Called only for Private mode (an element table of the bound target);
    /// full-screen sessions never connect, so they never switch it on.
    pub fn connect() -> Result<DbusSource, String> {
        DbusSource::over(Connection::session().map_err(e)?)
    }

    /// Of the apps on Colleo's own screen, which have a session bus of their own.
    pub fn at(bus: &str) -> Result<DbusSource, String> {
        let session = zbus::blocking::connection::Builder::address(bus)
            .map_err(e)?
            .method_timeout(START_TIMEOUT)
            .build()
            .map_err(e)?;
        DbusSource::over(session)
    }

    fn over(session: Connection) -> Result<DbusSource, String> {
        // org.a11y.Status.IsEnabled = true: GTK4 and Qt only expose their
        // trees once an assistive technology is announced. Best effort.
        let _ = session.call_method(
            Some("org.a11y.Bus"),
            "/org/a11y/bus",
            Some("org.freedesktop.DBus.Properties"),
            "Set",
            &("org.a11y.Status", "IsEnabled", Value::from(true)),
        );
        let address: String = session
            .call_method(
                Some("org.a11y.Bus"),
                "/org/a11y/bus",
                Some("org.a11y.Bus"),
                "GetAddress",
                &(),
            )
            .map_err(e)?
            .body()
            .deserialize()
            .map_err(e)?;
        let conn = zbus::blocking::connection::Builder::address(address.as_str())
            .map_err(e)?
            .method_timeout(CALL_TIMEOUT)
            .build()
            .map_err(e)?;
        Ok(DbusSource {
            conn,
            woken: Default::default(),
        })
    }

    fn call<B, R>(&self, dest: &str, path: &str, iface: &str, method: &str, body: &B) -> Result<R, String>
    where
        B: Serialize + DynamicType,
        R: DeserializeOwned + Type,
    {
        self.conn
            .call_method(Some(dest), path, Some(iface), method, body)
            .map_err(e)?
            .body()
            .deserialize::<R>()
            .map_err(e)
    }

    fn prop<T>(&self, dest: &str, path: &str, iface: &str, name: &str) -> Result<T, String>
    where
        T: TryFrom<OwnedValue>,
        T::Error: std::fmt::Display,
    {
        let v: OwnedValue = self.call(dest, path, "org.freedesktop.DBus.Properties", "Get", &(iface, name))?;
        T::try_from(v).map_err(e)
    }

    /// What the app itself finds under `o`: in all of `states`, in any of `roles`.
    fn matches(&self, o: &ObjRef, states: i32, roles: [i32; 4]) -> Option<Vec<ObjRef>> {
        const ALL: i32 = 1;
        const CANONICAL: u32 = 1;
        let states = [states, 0];
        let attributes: std::collections::HashMap<&str, &str> = Default::default();
        let any: [&str; 0] = [];
        const ANY: i32 = 2;
        let rule = (&states[..], ALL, attributes, ALL, &roles[..], ANY, &any[..], ALL, false);
        let found: Result<Vec<(String, OwnedObjectPath)>, _> = self.call(
            &o.bus,
            &o.path,
            COLLECTION,
            "GetMatches",
            &(rule, CANONICAL, 0i32, true),
        );
        let as_ref = |(bus, path): (String, OwnedObjectPath)| ObjRef {
            bus,
            path: path.as_str().to_string(),
        };
        Some(found.ok()?.into_iter().map(as_ref).collect())
    }

    fn extents(&self, o: &ObjRef, coords: u32) -> Option<[i32; 4]> {
        let place = self.call::<_, (i32, i32, i32, i32)>(&o.bus, &o.path, COMPONENT, "GetExtents", &(coords,));
        place.ok().map(<[i32; 4]>::from)
    }

    /// Whether what is in the windows of `app` answers.
    fn tells(&mut self, app: &ObjRef) -> bool {
        let windows = self.children(app).unwrap_or_default();
        windows.iter().all(|w| {
            let shown = self.states(w).is_ok_and(|s| has_state(&s, state::SHOWING));
            let inside = if shown {
                self.children(w).unwrap_or_default()
            } else {
                Vec::new()
            };
            inside.first().is_none_or(|c| self.states(c).is_ok())
        })
    }

    /// Application names for `--private`, with each application's pid.
    pub fn app_names(&mut self) -> Vec<(u32, String)> {
        let mut out = Vec::new();
        for app in self.apps().unwrap_or_default() {
            if let (Some(pid), Some(name)) = (
                self.pid(&app.bus),
                self.prop::<String>(&app.bus, &app.path, ACCESSIBLE, "Name").ok(),
            ) {
                out.push((pid, name));
            }
        }
        out
    }
}

impl Source for DbusSource {
    fn apps(&mut self) -> Result<Vec<ObjRef>, String> {
        let kids: Vec<(String, OwnedObjectPath)> = self.call(REGISTRY, ROOT, ACCESSIBLE, "GetChildren", &())?;
        Ok(kids
            .into_iter()
            .map(|(bus, path)| ObjRef {
                bus,
                path: path.as_str().to_string(),
            })
            .collect())
    }

    fn pid(&mut self, bus: &str) -> Option<u32> {
        self.call(
            "org.freedesktop.DBus",
            "/org/freedesktop/DBus",
            "org.freedesktop.DBus",
            "GetConnectionUnixProcessID",
            &(bus,),
        )
        .ok()
    }

    fn info(&mut self, o: &ObjRef) -> Result<NodeInfo, String> {
        let (b, p) = (o.bus.as_str(), o.path.as_str());
        let interfaces: Vec<String> = self.call(b, p, ACCESSIBLE, "GetInterfaces", &())?;
        let extents = if interfaces.iter().any(|i| i == COMPONENT) {
            self.extents(o, COORD_SCREEN)
        } else {
            None
        };
        Ok(NodeInfo {
            role: self.call(b, p, ACCESSIBLE, "GetRole", &())?,
            role_name: self.call(b, p, ACCESSIBLE, "GetRoleName", &())?,
            name: self.prop(b, p, ACCESSIBLE, "Name").unwrap_or_default(),
            description: self.prop(b, p, ACCESSIBLE, "Description").unwrap_or_default(),
            states: self.call(b, p, ACCESSIBLE, "GetState", &())?,
            interfaces,
            extents,
        })
    }

    /// Chrome and the apps made with it answer with an empty window until
    /// someone asks for attributes, which only a screen reader or a tool like
    /// this one does. Asked once for each app, and again when it went back to that.
    fn wake(&mut self, app: &ObjRef) -> bool {
        let before = self.woken.get(&app.bus).copied();
        if before.is_none() || !self.tells(app) {
            let attributes: Result<HashMap<String, String>, _> =
                self.call(&app.bus, &app.path, ACCESSIBLE, "GetAttributes", &());
            let since = before.flatten().unwrap_or_else(Instant::now);
            let until = Instant::now() + WAKE;
            while !self.tells(app) {
                if attributes.is_err() || since.elapsed() > MUTE {
                    return true; // there is nothing to wake
                }
                if Instant::now() > until {
                    self.woken.insert(app.bus.clone(), Some(since));
                    return false;
                }
                std::thread::sleep(Duration::from_millis(40));
            }
        }
        self.woken.insert(app.bus.clone(), None);
        true
    }

    fn within_window_only(&mut self, app: &ObjRef) -> bool {
        let of = |name| {
            self.prop::<String>(&app.bus, &app.path, APPLICATION, name)
                .unwrap_or_default()
        };
        of("ToolkitName").eq_ignore_ascii_case("gtk") && of("Version").starts_with("4.")
    }

    fn states(&mut self, o: &ObjRef) -> Result<Vec<u32>, String> {
        self.call(&o.bus, &o.path, ACCESSIBLE, "GetState", &())
    }

    fn is_password(&mut self, o: &ObjRef) -> bool {
        self.call::<_, u32>(&o.bus, &o.path, ACCESSIBLE, "GetRole", &()) == Ok(crate::atspi::ROLE_PASSWORD_TEXT)
    }

    fn passwords(&mut self, o: &ObjRef) -> Option<Vec<ObjRef>> {
        let mut roles = [0i32; 4];
        roles[crate::atspi::ROLE_PASSWORD_TEXT as usize / 32] = 1 << (crate::atspi::ROLE_PASSWORD_TEXT % 32);
        self.matches(o, 1 << state::SHOWING, roles)
    }

    fn focused(&mut self, o: &ObjRef) -> Option<Vec<ObjRef>> {
        self.matches(o, 1 << state::SHOWING | 1 << state::FOCUSED, [0; 4])
    }

    fn parent(&mut self, o: &ObjRef) -> Option<ObjRef> {
        let v: OwnedValue = self
            .call(
                &o.bus,
                &o.path,
                "org.freedesktop.DBus.Properties",
                "Get",
                &(ACCESSIBLE, "Parent"),
            )
            .ok()?;
        let (bus, path) = <(String, OwnedObjectPath)>::try_from(v).ok()?;
        Some(ObjRef {
            bus,
            path: path.as_str().to_string(),
        })
    }

    fn app_name(&mut self, o: &ObjRef) -> Option<String> {
        self.prop(&o.bus, &o.path, ACCESSIBLE, "Name").ok()
    }

    fn screen_extents(&mut self, o: &ObjRef) -> Option<[i32; 4]> {
        self.extents(o, COORD_SCREEN)
    }

    fn window_extents(&mut self, o: &ObjRef) -> Option<[i32; 4]> {
        self.extents(o, COORD_WINDOW)
    }

    fn children(&mut self, o: &ObjRef) -> Result<Vec<ObjRef>, String> {
        let kids: Vec<(String, OwnedObjectPath)> = self.call(&o.bus, &o.path, ACCESSIBLE, "GetChildren", &())?;
        Ok(kids
            .into_iter()
            .map(|(bus, path)| ObjRef {
                bus,
                path: path.as_str().to_string(),
            })
            .collect())
    }

    fn text(&mut self, o: &ObjRef, max: i32) -> Option<String> {
        self.call(&o.bus, &o.path, TEXT, "GetText", &(0i32, max)).ok()
    }

    fn do_action(&mut self, o: &ObjRef, preferred: &[&str]) -> Result<(), String> {
        // Never GetActions: in at-spi2-atk 2.38 (Ubuntu 22.04) it writes a bad
        // reply, and D-Bus then ends the app that was asked, with its work.
        let count: i32 = self.prop(&o.bus, &o.path, ACTION, "NActions")?;
        let count = usize::try_from(count).unwrap_or(0).min(MAX_ACTIONS);
        if count == 0 {
            return Err("bad_command: the element has no action".into());
        }
        // GetName(i) is the untranslated name that `preferred` holds (#1142).
        let named = |i: i32, method: &str| -> Option<String> { self.call(&o.bus, &o.path, ACTION, method, &(i,)).ok() };
        let untranslated = |i: i32| named(i, "GetName").or_else(|| named(i, "GetLocalizedName"));
        // Only a known press-like action: the first action of an unknown
        // element could do anything (delete, expand, open a menu).
        let index = press_action_index(count, &[], untranslated, preferred)
            .ok_or("bad_command: the element has no press action (click, press, activate, toggle, jump or open)")?;
        let ok: bool = self.call(&o.bus, &o.path, ACTION, "DoAction", &(index,))?;
        if ok {
            Ok(())
        } else {
            Err("bad_command: the action was refused".into())
        }
    }

    fn grab_focus(&mut self, o: &ObjRef) -> Result<(), String> {
        let ok: bool = self.call(&o.bus, &o.path, COMPONENT, "GrabFocus", &())?;
        if ok {
            Ok(())
        } else {
            Err("bad_command: focus was refused".into())
        }
    }

    fn insert_text(&mut self, o: &ObjRef, text: &str) -> Result<(), String> {
        // What is selected gives way to the text, as when it is typed.
        let marked: i32 = self.call(&o.bus, &o.path, TEXT, "GetNSelections", &()).unwrap_or(0);
        let (from, to): (i32, i32) = match marked {
            0 => (0, 0),
            _ => self
                .call(&o.bus, &o.path, TEXT, "GetSelection", &(0i32,))
                .unwrap_or((0, 0)),
        };
        let gone = to > from
            && self
                .call(&o.bus, &o.path, EDITABLE, "DeleteText", &(from, to))
                .unwrap_or(false);
        let caret: i32 = self.prop(&o.bus, &o.path, TEXT, "CaretOffset").unwrap_or(-1);
        let position = if gone {
            from
        } else if caret >= 0 {
            caret
        } else {
            self.prop(&o.bus, &o.path, TEXT, "CharacterCount").unwrap_or(0)
        };
        let length = text.chars().count() as i32;
        let ok: bool = self.call(&o.bus, &o.path, EDITABLE, "InsertText", &(position, text, length))?;
        if ok {
            Ok(())
        } else {
            Err("bad_command: the field refused the text".into())
        }
    }
}
