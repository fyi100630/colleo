//! The clipboard by way of XWayland, for a Wayland desktop whose portal lends
//! none (before xdg-desktop-portal 1.17, as on Ubuntu 22.04). The compositor
//! keeps the X11 and the Wayland clipboard the same.

use std::sync::mpsc::{Receiver, Sender, channel};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use x11rb::connection::{Connection, RequestConnection};
use x11rb::protocol::Event;
use x11rb::protocol::xfixes::{ConnectionExt as _, SelectionEventMask};
use x11rb::protocol::xproto::{
    AtomEnum, ConnectionExt as _, CreateWindowAux, EventMask, PropMode, Property, SELECTION_NOTIFY_EVENT,
    SelectionNotifyEvent, SelectionRequestEvent, WindowClass,
};
use x11rb::rust_connection::RustConnection;
use x11rb::wrapper::ConnectionExt as _;
use x11rb::{COPY_DEPTH_FROM_PARENT, CURRENT_TIME, NONE};

use crate::portal_dbus::{Board, KEEP, Known, PASTE, lock};

fn e<E: std::fmt::Display>(err: E) -> String {
    format!("x11 clipboard: {err}")
}

#[derive(Clone, Copy)]
struct Atoms {
    clipboard: u32,
    targets: u32,
    incr: u32,
    /// Where the owner puts its list of types, and what was asked of it.
    types: u32,
    data: u32,
}

pub(crate) struct XClip {
    conn: Arc<RustConnection>,
    window: u32,
    atoms: Atoms,
    answers: Mutex<Receiver<Option<Vec<u8>>>>,
}

fn atom(conn: &RustConnection, name: &str) -> Result<u32, String> {
    Ok(conn
        .intern_atom(false, name.as_bytes())
        .map_err(e)?
        .reply()
        .map_err(e)?
        .atom)
}

impl XClip {
    /// `told` hears of every app that fetched what is offered.
    pub fn new(known: Known, told: Sender<()>) -> Result<XClip, String> {
        let (conn, screen) = RustConnection::connect(None).map_err(e)?;
        let root = conn.setup().roots.get(screen).ok_or("x11 clipboard: no screen")?.root;
        let atoms = Atoms {
            clipboard: atom(&conn, "CLIPBOARD")?,
            targets: atom(&conn, "TARGETS")?,
            incr: atom(&conn, "INCR")?,
            types: atom(&conn, "COLLEO_TYPES")?,
            data: atom(&conn, "COLLEO_DATA")?,
        };
        let window = conn.generate_id().map_err(e)?;
        let aux = CreateWindowAux::new().event_mask(EventMask::PROPERTY_CHANGE | EventMask::STRUCTURE_NOTIFY);
        conn.create_window(
            COPY_DEPTH_FROM_PARENT,
            window,
            root,
            0,
            0,
            1,
            1,
            0,
            WindowClass::INPUT_OUTPUT,
            0,
            &aux,
        )
        .map_err(e)?
        .check()
        .map_err(e)?;
        conn.xfixes_query_version(5, 0).map_err(e)?.reply().map_err(e)?;
        conn.xfixes_select_selection_input(window, atoms.clipboard, SelectionEventMask::SET_SELECTION_OWNER)
            .map_err(e)?
            .check()
            .map_err(e)?;
        let owner = conn
            .get_selection_owner(atoms.clipboard)
            .map_err(e)?
            .reply()
            .map_err(e)?;
        *lock(&known.theirs) = Some(Vec::new());
        let conn = Arc::new(conn);
        let (tell, answers) = channel();
        let mut desk = Desk {
            conn: conn.clone(),
            window,
            atoms,
            known,
            told,
            tell,
            coming: None,
        };
        if owner.owner != NONE {
            desk.ask(atoms.targets, atoms.types).map_err(e)?;
        }
        std::thread::Builder::new()
            .name("colleo-x11-clipboard".into())
            .spawn(move || while desk.turn().is_some() {})
            .map_err(|err| format!("clipboard thread: {err}"))?;
        Ok(XClip {
            conn,
            window,
            atoms,
            answers: Mutex::new(answers),
        })
    }
}

impl Board for XClip {
    /// `Known::offer` holds what is served from now on.
    fn put(&self, _types: &[String]) -> Result<(), String> {
        self.conn
            .set_selection_owner(self.window, self.atoms.clipboard, CURRENT_TIME)
            .map_err(e)?
            .check()
            .map_err(e)
    }

    fn read(&self, kind: &str) -> Option<Vec<u8>> {
        let answers = lock(&self.answers);
        while answers.try_recv().is_ok() {}
        let kind = atom(&self.conn, kind).ok()?;
        self.conn
            .convert_selection(self.window, self.atoms.clipboard, kind, self.atoms.data, CURRENT_TIME)
            .ok()?;
        self.conn.flush().ok()?;
        answers.recv_timeout(PASTE + Duration::from_millis(200)).ok()?
    }
}

impl Drop for XClip {
    fn drop(&mut self) {
        // Its thread ends when it hears of this.
        let _ = self.conn.destroy_window(self.window);
        let _ = self.conn.flush();
    }
}

/// The thread's side: serves what is offered, and hears what others copy.
struct Desk {
    conn: Arc<RustConnection>,
    window: u32,
    atoms: Atoms,
    known: Known,
    told: Sender<()>,
    tell: Sender<Option<Vec<u8>>>,
    /// Something big that comes in parts.
    coming: Option<Vec<u8>>,
}

impl Desk {
    fn ask(&self, kind: u32, into: u32) -> Result<(), x11rb::errors::ConnectionError> {
        self.conn
            .convert_selection(self.window, self.atoms.clipboard, kind, into, CURRENT_TIME)?;
        self.conn.flush()
    }

    /// One event; None when it is over.
    fn turn(&mut self) -> Option<()> {
        match self.conn.wait_for_event().ok()? {
            Event::DestroyNotify(d) if d.window == self.window => return None,
            Event::XfixesSelectionNotify(n) if n.selection == self.atoms.clipboard => {
                let own = n.owner == self.window;
                *lock(&self.known.theirs) = (!own).then(Vec::new);
                self.known.changed();
                if !own && n.owner != NONE {
                    self.ask(self.atoms.targets, self.atoms.types).ok()?;
                }
            }
            Event::SelectionRequest(r) => {
                let served = self.serve(&r);
                self.conn.flush().ok()?;
                if served {
                    let _ = self.told.send(());
                }
            }
            Event::SelectionNotify(n) if n.target == self.atoms.targets => {
                if n.property != NONE {
                    let types = self.names();
                    if let Some(theirs) = lock(&self.known.theirs).as_mut() {
                        *theirs = types;
                    }
                }
            }
            Event::SelectionNotify(n) => {
                self.coming = None;
                match (n.property != NONE).then(|| self.take()).flatten() {
                    Some((kind, _)) if kind == self.atoms.incr => self.coming = Some(Vec::new()),
                    got => self.answer(got.map(|(_, data)| data)),
                }
            }
            Event::PropertyNotify(p) if p.atom == self.atoms.data && p.state == Property::NEW_VALUE => {
                if let Some(mut all) = self.coming.take() {
                    match self.take() {
                        Some((_, part)) if part.is_empty() => self.answer(Some(all)),
                        Some((_, part)) if (all.len() + part.len()) as u64 <= KEEP => {
                            all.extend(part);
                            self.coming = Some(all);
                        }
                        _ => self.answer(None),
                    }
                }
            }
            _ => {}
        }
        Some(())
    }

    fn answer(&self, data: Option<Vec<u8>>) {
        let _ = self.tell.send(data);
    }

    /// (its type, the bytes) of what the owner put there.
    fn take(&self) -> Option<(u32, Vec<u8>)> {
        let most = (KEEP / 4) as u32 + 1;
        let got = self
            .conn
            .get_property(true, self.window, self.atoms.data, AtomEnum::ANY, 0, most)
            .ok()?
            .reply()
            .ok()?;
        (got.bytes_after == 0).then_some((got.type_, got.value))
    }

    fn names(&self) -> Vec<String> {
        let list = self
            .conn
            .get_property(true, self.window, self.atoms.types, AtomEnum::ANY, 0, 1024);
        let list: Vec<u32> = list
            .ok()
            .and_then(|c| c.reply().ok())
            .and_then(|r| r.value32().map(|v| v.collect()))
            .unwrap_or_default();
        let asked: Vec<_> = list.iter().filter_map(|a| self.conn.get_atom_name(*a).ok()).collect();
        asked
            .into_iter()
            .filter_map(|c| c.reply().ok())
            .map(|r| String::from_utf8_lossy(&r.name).into_owned())
            .collect()
    }

    /// Answers one app; true when it got the text or picture itself.
    fn serve(&self, r: &SelectionRequestEvent) -> bool {
        let offer = lock(&self.known.offer).clone();
        let types: Vec<u32> = offer.types.iter().filter_map(|t| atom(&self.conn, t).ok()).collect();
        let property = if r.property == NONE { r.target } else { r.property };
        let wanted = types.contains(&r.target);
        let put = if r.target == self.atoms.targets {
            let list: Vec<u32> = [self.atoms.targets].into_iter().chain(types).collect();
            self.conn
                .change_property32(PropMode::REPLACE, r.requestor, property, AtomEnum::ATOM, &list)
        } else if wanted && offer.data.len() + 64 < self.conn.maximum_request_bytes() {
            self.conn
                .change_property8(PropMode::REPLACE, r.requestor, property, r.target, &offer.data)
        } else {
            self.reply(r, NONE);
            return false;
        };
        let put = put.is_ok_and(|c| c.check().is_ok());
        self.reply(r, if put { property } else { NONE });
        put && wanted
    }

    fn reply(&self, r: &SelectionRequestEvent, property: u32) {
        let said = SelectionNotifyEvent {
            response_type: SELECTION_NOTIFY_EVENT,
            sequence: 0,
            time: r.time,
            requestor: r.requestor,
            selection: r.selection,
            target: r.target,
            property,
        };
        let _ = self.conn.send_event(false, r.requestor, EventMask::NO_EVENT, said);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::portal_dbus::Offer;

    fn app(offer: Offer) -> (XClip, Known, Receiver<()>) {
        let known = Known::default();
        *lock(&known.offer) = offer;
        let (told, fetched) = channel();
        (XClip::new(known.clone(), told).unwrap(), known, fetched)
    }

    /// Needs an X server: run by `scripts/e2e.sh`, as `tests/xvfb_e2e.rs` is.
    #[test]
    fn a_clipboard_goes_from_one_app_to_another() {
        if std::env::var("COLLEO_LINUX_E2E").as_deref() != Ok("1") {
            return;
        }
        let soon = Duration::from_secs(2);
        let types = |known: &Known| lock(&known.theirs).clone();
        let (user, of_user, fetched) = app(Offer::text("mine 字"));
        let (colleo, of_colleo, taken) = app(Offer::text("狗 é"));
        user.put(&[]).unwrap();
        std::thread::sleep(Duration::from_millis(200));
        assert_eq!(types(&of_user), None, "it is its own");
        assert!(types(&of_colleo).unwrap().iter().any(|t| t == "UTF8_STRING"));
        assert_eq!(colleo.read("UTF8_STRING").unwrap(), "mine 字".as_bytes());
        fetched.recv_timeout(soon).unwrap();
        assert_eq!(colleo.read("image/png"), None);
        assert!(fetched.try_recv().is_err(), "a type it does not have is no fetch");
        colleo.put(&[]).unwrap();
        std::thread::sleep(Duration::from_millis(200));
        assert_eq!(types(&of_colleo), None);
        assert_eq!(user.read("text/plain;charset=utf-8").unwrap(), "狗 é".as_bytes());
        taken.recv_timeout(soon).unwrap();
    }
}
