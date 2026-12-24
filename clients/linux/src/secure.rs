//! Password fields, blacked out of a frame before it is encoded
//! (SecureFieldMask.swift). Their places only, never their text.
//!
//! A thread of its own reads the AT-SPI tree of the app in front (or the
//! shared app) again and again; a frame takes the last answer for that app and
//! waits for the first one. An app that is on the bus but does not answer
//! holds the frame: nothing is sent. An app that is not on the bus at all (a
//! terminal, some games) cannot be asked, as on the Mac.

use std::sync::{Arc, Condvar, Mutex};
use std::time::{Duration, Instant};

use crate::atspi::{Layout, MAX_DEPTH, MAX_NODES, ObjRef, PAGE, Source, Way, has_state, state};
use crate::pixels::{self, Canvas};

/// How long a frame waits for an answer of its own while there is an earlier one.
const FRESH: Duration = Duration::from_millis(300);
/// How long it waits for the first, and how old an earlier one may be.
pub const WAIT: Duration = Duration::from_millis(1500);
/// How long one look may take. A page too large for it holds the frame.
const LOOK: Duration = Duration::from_millis(1200);

/// How much of it goes to walking the tree before the app is asked to search.
const WALK: Duration = Duration::from_millis(400);

pub const NO_BUS: &str = "Allow Accessibility to share the screen";
pub const FOCUSED: &str = "Screen paused: a password field is focused";
pub const HELD: &str = "Colleo can't check the focused field for a password. Click into the app to continue.";
pub const TOO_LARGE: &str = "This page is too large to check for password fields. Click into a field to continue.";

/// The app that is asked about: `target`, the one in front, or, where the
/// desktop does not say which that is, whichever has the active window.
pub const ACTIVE: u32 = 0;

/// The password fields of one app.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct Fields {
    /// `[x, y, w, h]` in the picture: the screen, or on Wayland the shared window.
    pub rects: Vec<[f64; 4]>,
    /// One of them has the keyboard.
    pub focused: bool,
}

/// Look through the windows of `app`, shown in a picture of `size`. `layout`: as in `atspi::read_tree`.
pub fn look(
    src: &mut dyn Source,
    app: &ObjRef,
    layout: Option<&Layout>,
    size: [f64; 2],
    until: Instant,
) -> Result<Fields, String> {
    if !src.wake(app) {
        return Err(HELD.into()); // a field may be there that it does not tell of yet
    }
    let within = layout.is_none() || src.within_window_only(app);
    let mut out = Fields::default();
    for window in src.children(app).map_err(|_| HELD)? {
        if !shown(src, &window) {
            continue;
        }
        let said = match within {
            true => src.window_extents(&window),
            false => src.screen_extents(&window),
        };
        let [_, _, w, h] = said.unwrap_or_default();
        let title = src.app_name(&window).unwrap_or_default();
        let way = Way::of(layout, within, &title, [w, h], [0.0, 0.0, size[0], size[1]]);
        for field in fields(src, window, until)? {
            let place = if within {
                src.window_extents(&field)
            } else {
                src.screen_extents(&field)
            };
            let Some(place) = place.filter(|p| p[2] > 0 && p[3] > 0) else {
                return Err(FOCUSED.into()); // it is there, and nobody knows where
            };
            out.focused |= src.states(&field).is_ok_and(|s| has_state(&s, state::FOCUSED));
            out.rects
                .push(way_to(src, &way, &field, within).place(place).map(f64::from));
        }
    }
    Ok(out)
}

/// `way`, or the one into the page that `field` is in (`Way::into_page`).
fn way_to(src: &mut dyn Source, way: &Way, field: &ObjRef, within: bool) -> Way {
    let (mut at, mut page) = (field.clone(), None);
    for _ in 0..MAX_DEPTH {
        let Some(up) = src.parent(&at).filter(|p| p.bus == at.bus) else {
            break;
        };
        // A page can have others in it: the outermost counts.
        if src.info(&at).is_ok_and(|i| i.role_name == PAGE) {
            page = Some((at, up.clone()));
        }
        at = up;
    }
    let mut place = |o: &ObjRef| match within {
        true => src.window_extents(o),
        false => src.screen_extents(o),
    };
    match page.map(|(page, panel)| (place(&page), place(&panel))) {
        Some((Some(page), Some(panel))) => way.into_page(page, panel),
        _ => way.clone(),
    }
}

fn shown(src: &mut dyn Source, o: &ObjRef) -> bool {
    src.states(o).is_ok_and(|s| has_state(&s, state::SHOWING)) // a part that went away is not there to be seen
}

/// The visible password fields of one window, level by level. What is too
/// large to walk in time is searched by the app itself (`Collection`), from
/// the window and from each page that another process draws in it.
fn fields(src: &mut dyn Source, window: ObjRef, until: Instant) -> Result<Vec<ObjRef>, String> {
    let walk = Instant::now() + WALK;
    let mut roots = vec![window.clone()];
    let mut found = Vec::new();
    let mut level = vec![window];
    let mut nodes = 0;
    for _ in 0..=MAX_DEPTH {
        let mut next = Vec::new();
        for o in level {
            nodes += 1;
            if nodes > MAX_NODES || Instant::now() > walk.min(until) {
                for root in roots {
                    found.extend(src.passwords(&root).ok_or(TOO_LARGE)?);
                }
                found.sort_by(|a, b| (&a.bus, &a.path).cmp(&(&b.bus, &b.path)));
                found.dedup();
                return Ok(found);
            }
            if !shown(src, &o) {
                continue;
            }
            if src.is_password(&o) {
                found.push(o);
                continue;
            }
            for c in src.children(&o).unwrap_or_default() {
                if c.bus != o.bus {
                    roots.push(c.clone());
                }
                next.push(c);
            }
        }
        level = next;
    }
    Ok(found)
}

type Answer = Result<Fields, String>;

#[derive(Default)]
struct Shared {
    /// The app the frame that waits shows, and the size of what it shows.
    want: Option<(u32, [f64; 2])>,
    /// The last answer: its app and when it was asked.
    seen: Option<((u32, [f64; 2]), Instant, Answer)>,
    over: bool,
}

/// Asks on its own thread, so a slow app never stops the session's loop.
pub struct Mask(Arc<(Mutex<Shared>, Condvar)>);

impl Mask {
    /// `ask`: the password fields of the app with this pid in a picture of this
    /// size, by then or never.
    pub fn new(mut ask: impl FnMut(u32, [f64; 2], Instant) -> Answer + Send + 'static) -> Mask {
        let shared = Arc::new((Mutex::new(Shared::default()), Condvar::new()));
        let mine = shared.clone();
        std::thread::spawn(move || {
            let (state, changed) = &*mine;
            let mut s = state.lock().unwrap_or_else(|e| e.into_inner());
            loop {
                if s.over {
                    return;
                }
                let Some(want) = s.want.take() else {
                    s = changed.wait(s).unwrap_or_else(|e| e.into_inner());
                    continue;
                };
                drop(s);
                let asked = Instant::now();
                let answer = ask(want.0, want.1, asked + LOOK);
                s = state.lock().unwrap_or_else(|e| e.into_inner());
                s.seen = Some((want, asked, answer));
                changed.notify_all();
            }
        });
        Mask(shared)
    }

    /// As it is now; from an app that is slow to say, as it was a moment ago.
    pub fn fields(&self, pid: u32, size: [f64; 2]) -> Answer {
        let (state, changed) = &*self.0;
        let called = Instant::now();
        let mut s = state.lock().unwrap_or_else(|e| e.into_inner());
        s.want = Some((pid, size));
        changed.notify_all();
        loop {
            if let Some((of, asked, answer)) = &s.seen
                && *of == (pid, size)
                && (*asked >= called || called.elapsed() > FRESH && asked.elapsed() < WAIT)
            {
                return answer.clone();
            }
            if called.elapsed() > WAIT {
                return Err(HELD.into());
            }
            s = changed
                .wait_timeout(s, Duration::from_millis(50))
                .unwrap_or_else(|e| e.into_inner())
                .0;
        }
    }
}

impl Drop for Mask {
    fn drop(&mut self) {
        self.0.0.lock().unwrap_or_else(|e| e.into_inner()).over = true;
        self.0.1.notify_all();
    }
}

/// The apps on the bus that belong to `pid`; none: it cannot be asked.
pub fn of(src: &mut dyn Source, pid: u32) -> Result<Vec<ObjRef>, String> {
    let mut apps = src.apps().map_err(|_| HELD.to_string())?;
    apps.retain(|a| match pid {
        ACTIVE => src
            .children(a)
            .unwrap_or_default()
            .iter()
            .any(|w| src.states(w).is_ok_and(|s| has_state(&s, state::ACTIVE))),
        _ => src.pid(&a.bus) == Some(pid),
    });
    Ok(apps)
}

/// Black over `rects`, a little larger than they say. Where that was, as parts of the picture.
pub fn black_out(canvas: &mut Canvas, region: [f64; 4], rects: &[[f64; 4]]) -> Vec<[f64; 4]> {
    let size = [canvas.width, canvas.height];
    let mut covered = Vec::new();
    for [x, y, w, h] in rects {
        let at = pixels::to_canvas([x - 3.0, y - 3.0, w + 6.0, h + 6.0], region, size);
        canvas.fill(at, [0, 0, 0]);
        let part = |v: i64, of: u32| (v as f64 / of as f64).clamp(0.0, 1.0);
        let (x1, y1) = (part(at[0], size[0]), part(at[1], size[1]));
        let (x2, y2) = (part(at[0] + at[2], size[0]), part(at[1] + at[3], size[1]));
        if x2 > x1 && y2 > y1 {
            covered.push([x1, y1, x2 - x1, y2 - y1]);
        }
    }
    covered
}

/// The mask over a real bus. `places`: as for the elements.
pub fn over(mut src: impl Source + Send + 'static, places: Option<crate::ax::Places>) -> Mask {
    Mask::new(move |pid, size, until| {
        let layout = places.as_ref().and_then(|p| p(pid, size));
        let mut all = Fields::default();
        for app in of(&mut src, pid)? {
            let f = look(&mut src, &app, layout.as_ref(), size, until)?;
            all.rects.extend(f.rects);
            all.focused |= f.focused;
        }
        Ok(all)
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::atspi::Placed;
    use crate::atspi::tests::{Alive, FakeBus, obj};

    fn soon() -> Instant {
        Instant::now() + Duration::from_secs(5)
    }

    #[test]
    fn a_password_field_is_found_where_it_is_on_the_screen() {
        let mut bus = FakeBus::fixture();
        let app = of(&mut bus, 10).unwrap().remove(0);
        let f = look(&mut bus, &app, Some(&Layout::screen(vec![])), [0.0; 2], soon()).unwrap();
        assert_eq!(
            (f.rects.as_slice(), f.focused),
            (&[[110.0, 140.0, 200.0, 24.0]][..], false)
        );
        assert!(bus.text_reads.is_empty(), "its text is never read");
        assert!(of(&mut bus, 99).unwrap().is_empty());

        // An app that only knows places in its window, moved by the user.
        bus.gtk4 = true;
        let at = Placed {
            title: "Colleo Fixture".into(),
            rect: [500, 300, 400, 300],
        };
        let all = Layout::screen(vec![at.clone()]);
        let f = look(&mut bus, &app, Some(&all), [0.0; 2], soon()).unwrap();
        assert_eq!(f.rects, [[510.0, 340.0, 200.0, 24.0]]);
        // The picture is that window with a title bar and a shadow, twice as fine.
        let one = Layout::of_one(vec![([480, 260, 440, 360], at)], [880.0, 720.0]).unwrap();
        let f = look(&mut bus, &app, Some(&one), [880.0, 720.0], soon()).unwrap();
        assert_eq!(f.rects, [[60.0, 160.0, 400.0, 48.0]]);
        // X11 has it in pixels, and the app counts in points half as fine.
        let fine = Placed {
            title: "Colleo Fixture".into(),
            rect: [1000, 600, 800, 600],
        };
        let one = Layout::of_one(vec![([960, 520, 880, 720], fine)], [440.0, 360.0]).unwrap();
        let f = look(&mut bus, &app, Some(&one), [440.0, 360.0], soon()).unwrap();
        assert_eq!(f.rects, [[30.0, 80.0, 200.0, 24.0]]);
        // Wayland names no places: only whether one has the keyboard.
        let states = &mut bus.nodes.get_mut(&obj(":1.5", "/pw")).unwrap().0.states;
        states[0] |= 1 << state::FOCUSED;
        let size = [400.0, 300.0];
        let f = look(&mut bus, &app, None, [428.0, 330.0], soon()).unwrap();
        assert_eq!(f.rects, [[24.0, 55.0, 200.0, 24.0]], "past its shadow");
        let f = look(&mut bus, &app, None, size, soon()).unwrap();
        assert!(f.focused);
        assert_eq!(f.rects, [[10.0, 40.0, 200.0, 24.0]], "in its window");
        assert_eq!(look(&mut bus, &app, None, size, Instant::now()), Err(TOO_LARGE.into()));
        bus.asleep = true;
        assert_eq!(look(&mut bus, &app, None, size, soon()), Err(HELD.into()));
        bus.asleep = false;
        // An app that can search itself answers however large it is.
        bus.searches = true;
        assert_eq!(look(&mut bus, &app, None, size, Instant::now()).unwrap(), f);
    }

    #[test]
    fn a_page_on_a_fine_screen_counts_in_pixels_and_its_browser_in_points() {
        // Chrome 154 at 125 percent on Wayland, as it answers.
        let mut bus = FakeBus::default();
        bus.pids.insert(":1.5".into(), 10);
        let o = |path: &str| obj(":1.5", path);
        let root = "/org/a11y/atspi/accessible/root";
        // The fixture's windows start at 100 100.
        let mut add = |path: &str, role: &str, number, name: &str, r: [i32; 4], kids: Vec<_>| {
            bus.add(
                o(path),
                role,
                number,
                name,
                [r[0] + 100, r[1] + 100, r[2], r[3]],
                kids,
                None,
            );
        };
        add(root, "application", 75, "Chrome", [0, 0, 0, 0], vec![o("/w")]);
        add(
            "/w",
            "frame",
            23,
            "Shop",
            [0, 0, 600, 560],
            vec![o("/close"), o("/panel")],
        );
        add("/close", "push button", 43, "Close", [557, 10, 26, 23], vec![]);
        add("/panel", "panel", 39, "", [12, 146, 576, 399], vec![o("/page")]);
        let inside = vec![o("/pw"), o("/pay")];
        add("/page", PAGE, 95, "Shop", [15, 182, 720, 499], inside);
        let password = crate::atspi::ROLE_PASSWORD_TEXT;
        add("/pw", "password text", password, "Password", [25, 242, 655, 40], vec![]);
        add("/pay", "push button", 43, "Pay", [15, 292, 88, 33], vec![]);
        bus.gtk4 = true;
        let size = [600.0, 560.0];
        let app = of(&mut bus, 10).unwrap().remove(0);
        let f = look(&mut bus, &app, None, size, soon()).unwrap();
        assert_eq!(f.rects, [[20.0, 194.0, 524.0, 32.0]]);

        let target = colleo_client_core::privacy::TargetBinding { pid: 10, start_time: 7 };
        let probe = Alive(std::collections::HashMap::from([(10, 7)]));
        let region = [0.0, 0.0, 600.0, 560.0];
        let (_, listed) = crate::atspi::read_tree(&mut bus, target, &probe, region, [600, 560], None).unwrap();
        let at = |name: &str| listed.iter().find(|l| l.title.as_deref() == Some(name)).unwrap().rect;
        assert_eq!(at("Pay"), [12, 234, 70, 26]);
        assert_eq!(at("Close"), [557, 10, 26, 23], "not in the page");
    }

    #[test]
    fn each_frame_waits_for_an_answer_about_its_own_app() {
        let (tx, asked) = std::sync::mpsc::channel();
        let mask = Mask::new(move |pid, _, _| {
            let _ = tx.send(pid);
            std::thread::sleep(Duration::from_millis(30));
            if pid == 7 {
                return Err(HELD.into());
            }
            Ok(Fields {
                rects: vec![[pid as f64, 0.0, 1.0, 1.0]],
                focused: false,
            })
        });
        assert_eq!(mask.fields(5, [9.0; 2]).unwrap().rects[0][0], 5.0);
        assert!(mask.fields(5, [9.0; 2]).is_ok());
        assert_eq!(mask.fields(7, [9.0; 2]), Err(HELD.into()));
        assert_eq!(mask.fields(6, [9.0; 2]).unwrap().rects[0][0], 6.0);
        assert_eq!(asked.try_iter().collect::<Vec<_>>(), [5, 5, 7, 6]);
    }
}
