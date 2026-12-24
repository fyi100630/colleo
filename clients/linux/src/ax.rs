//! The core's `Accessibility` over AT-SPI: read the bound target's tree, and
//! act on its elements without the pointer (Action, Component.GrabFocus,
//! EditableText). Generic over the D-Bus seam so it is tested on any OS.

use std::time::{Duration, Instant};

use colleo_client_core::backend::{Accessibility, AxAction, Focus};
use colleo_client_core::privacy::{AxNode, ProcessProbe, TargetBinding};
use colleo_client_core::protocol::AxElement;

use crate::atspi::{self, Layout, Listed, ObjRef, PRESS_ACTIONS, Placed, Source, has_state, state};

/// The windows of a process in a picture of that size. None: the display server
/// says nothing about them (a Wayland window).
pub type Places = Box<dyn Fn(u32, [f64; 2]) -> Option<Layout> + Send>;

pub struct AtspiAx<S: Source> {
    pub src: S,
    probe: Box<dyn ProcessProbe>,
    places: Option<Places>,
    /// Objects behind the last tree read (the session re-reads right before acting).
    listed: Vec<Listed>,
    last_target: Option<TargetBinding>,
    /// `listed` was just read, so it says what has the keyboard.
    fresh: bool,
    held: Vec<Held>,
}

/// How long looking for the focused element may take.
const FOCUS_LOOK: Duration = Duration::from_millis(250);

/// An element that a drawing follows.
struct Held {
    name: String,
    target: TargetBinding,
    obj: ObjRef,
    /// Where it was on the screen, and what the app said about its place then.
    rect: [f64; 4],
    said: [i32; 4],
    /// The app only knows places in its window: that window, and where it was.
    window: Option<Placed>,
}

impl<S: Source> AtspiAx<S> {
    pub fn new(src: S, probe: Box<dyn ProcessProbe>, places: Option<Places>) -> Self {
        AtspiAx {
            src,
            probe,
            places,
            listed: Vec::new(),
            last_target: None,
            fresh: false,
            held: Vec::new(),
        }
    }

    /// The target's window that is this one: the same title, else the nearest in size.
    fn window(&self, pid: u32, near: &dyn Fn(&Placed) -> i32) -> Option<Placed> {
        let layout = self.places.as_ref()?(pid, [1.0, 1.0])?;
        layout.placed.into_iter().min_by_key(near)
    }

    fn place_of(&mut self, h: &Held) -> Option<[f64; 4]> {
        if self.probe.start_time(h.target.pid) != Some(h.target.start_time) {
            return None;
        }
        let showing = has_state(&self.src.states(&h.obj).ok()?, state::SHOWING);
        let (said, by) = match &h.window {
            None => (self.src.screen_extents(&h.obj)?, [0, 0]),
            Some(was) => {
                let size = |p: &Placed| (p.rect[2] - was.rect[2]).abs() + (p.rect[3] - was.rect[3]).abs();
                let now = self.window(h.target.pid, &|p| {
                    size(p) + if p.title == was.title { 0 } else { 100_000 }
                })?;
                let by = [now.rect[0] - was.rect[0], now.rect[1] - was.rect[1]];
                (self.src.window_extents(&h.obj)?, by)
            }
        };
        // Pixels per one of the app's own.
        let unit = match h.rect[2] / f64::from(h.said[2].max(1)) {
            u if (0.9..1.1).contains(&u) => 1.0,
            u => u.clamp(0.25, 4.0),
        };
        let moved = |i: usize| f64::from(said[i] - h.said[i]) * unit;
        (showing && said[2] > 0 && said[3] > 0).then(|| {
            [
                h.rect[0] + moved(0) + f64::from(by[0]),
                h.rect[1] + moved(1) + f64::from(by[1]),
                h.rect[2] + moved(2),
                h.rect[3] + moved(3),
            ]
        })
    }
}

impl<S: Source> Accessibility for AtspiAx<S> {
    fn tree(&mut self, target: TargetBinding, region: [f64; 4], frame: [u32; 2]) -> Result<Vec<AxNode>, String> {
        let size = [region[2], region[3]];
        let layout = self.places.as_ref().and_then(|p| p(target.pid, size));
        let (roots, listed) = atspi::read_tree(&mut self.src, target, self.probe.as_ref(), region, frame, layout)?;
        self.listed = listed;
        self.last_target = Some(target);
        self.fresh = true;
        Ok(roots)
    }

    fn focus(&mut self, target: TargetBinding) -> Option<Focus> {
        let read = std::mem::take(&mut self.fresh) && self.last_target == Some(target);
        let known = self
            .listed
            .iter()
            .rev()
            .find(|l| read && l.focused)
            .map(|l| l.obj.clone());
        let until = Instant::now() + FOCUS_LOOK;
        atspi::focus(&mut self.src, target, self.probe.as_ref(), known, until)
    }

    fn act(&mut self, target: TargetBinding, element: &AxElement, action: &AxAction) -> Result<&'static str, String> {
        if self.last_target != Some(target) || self.probe.start_time(target.pid) != Some(target.start_time) {
            return Err("stale_target".into());
        }
        let rect = [element.x, element.y, element.w, element.h];
        let found = atspi::find(
            &self.listed,
            &element.role,
            element.title.as_ref(),
            element.label.as_ref(),
            rect,
        )
        .ok_or("stale_target")?
        .obj
        .clone();
        match action {
            AxAction::Press => self.src.do_action(&found, &PRESS_ACTIONS).map(|_| "ax-press"),
            AxAction::Focus => self.src.grab_focus(&found).map(|_| "ax-focus"),
            AxAction::Insert(text) => self.src.insert_text(&found, text).map(|_| "ax-insert"),
        }
    }

    fn hold(&mut self, name: &str, target: TargetBinding, element: &AxElement, rect: [f64; 4]) {
        let at = [element.x, element.y, element.w, element.h];
        let (title, label) = (element.title.as_ref(), element.label.as_ref());
        let Some(found) = atspi::find(&self.listed, &element.role, title, label, at) else {
            return;
        };
        let obj = found.obj.clone();
        let within = self.src.apps().unwrap_or_default().into_iter().any(|a| {
            // The application's own object answers for its toolkit.
            a.bus == obj.bus && self.src.within_window_only(&a)
        });
        let (said, window) = if within {
            let (x, y) = ((rect[0] + rect[2] / 2.0) as i32, (rect[1] + rect[3] / 2.0) as i32);
            let holds = |p: &Placed| {
                let r = p.rect;
                i32::from(!(x >= r[0] && y >= r[1] && x < r[0] + r[2] && y < r[1] + r[3]))
            };
            let window = self.window(target.pid, &holds);
            (self.src.window_extents(&obj), window)
        } else {
            (self.src.screen_extents(&obj), None)
        };
        let (Some(said), false) = (said, within && window.is_none()) else {
            return;
        };
        self.held.retain(|h| h.name != name);
        self.held.push(Held {
            name: name.into(),
            target,
            obj,
            rect,
            said,
            window,
        });
    }

    fn held(&mut self, names: &[String]) -> Vec<(String, Option<[f64; 4]>)> {
        self.held.retain(|h| names.contains(&h.name));
        let held = std::mem::take(&mut self.held);
        let places = held.iter().map(|h| (h.name.clone(), self.place_of(h))).collect();
        self.held = held;
        places
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::atspi::tests::{Alive, FakeBus, obj};
    use colleo_client_core::privacy::element_table;
    use std::collections::HashMap;

    #[test]
    fn acts_on_the_listed_object_and_refuses_stale_ones() {
        let target = TargetBinding { pid: 10, start_time: 7 };
        let mut ax = AtspiAx::new(
            FakeBus::fixture(),
            Box::new(Alive(HashMap::from([(10, 7)]))),
            Some(Box::new(|_, _| Some(Layout::screen(vec![])))),
        );
        let region = [100.0, 100.0, 400.0, 300.0];
        let roots = ax.tree(target, region, [400, 300]).unwrap();
        let (table, _) = element_table(&roots, target, [400, 300]);
        let go = table.iter().find(|e| e.title.as_deref() == Some("Go")).unwrap().clone();
        let name = table
            .iter()
            .find(|e| e.title.as_deref() == Some("Name"))
            .unwrap()
            .clone();
        assert_eq!(ax.act(target, &go, &AxAction::Press), Ok("ax-press"));
        assert_eq!(ax.act(target, &name, &AxAction::Focus), Ok("ax-focus"));
        assert_eq!(ax.act(target, &name, &AxAction::Insert("hi".into())), Ok("ax-insert"));
        assert_eq!(
            ax.src.acted,
            vec![
                ("press".into(), obj(":1.5", "/go")),
                ("focus".into(), obj(":1.5", "/name")),
                ("insert hi".into(), obj(":1.5", "/name"))
            ]
        );
        let mut moved = go.clone();
        moved.x += 5;
        assert_eq!(ax.act(target, &moved, &AxAction::Press), Err("stale_target".into()));
        let other = TargetBinding { pid: 20, start_time: 9 };
        assert_eq!(ax.act(other, &go, &AxAction::Press), Err("stale_target".into()));
        // A password field is never in the table, so it can not be typed into.
        let pw = AxElement {
            role: "field".into(),
            title: Some("Password".into()),
            x: 10,
            y: 40,
            w: 200,
            h: 24,
            ..Default::default()
        };
        assert_eq!(
            ax.act(target, &pw, &AxAction::Insert("x".into())),
            Err("stale_target".into())
        );
    }

    #[test]
    fn a_drawing_follows_its_element_until_that_is_gone() {
        let target = TargetBinding { pid: 10, start_time: 7 };
        let at = |x: i32| Placed {
            title: "Window".into(),
            rect: [x, 100, 400, 300],
        };
        for gtk4 in [false, true] {
            let x = std::sync::Arc::new(std::sync::atomic::AtomicI32::new(100));
            let window = x.clone();
            let bus = FakeBus {
                gtk4,
                ..FakeBus::fixture()
            };
            let places: Places = Box::new(move |_, _| {
                Some(Layout::screen(vec![at(
                    window.load(std::sync::atomic::Ordering::SeqCst)
                )]))
            });
            let mut ax = AtspiAx::new(bus, Box::new(Alive(HashMap::from([(10, 7)]))), Some(places));
            let roots = ax.tree(target, [100.0, 100.0, 400.0, 300.0], [400, 300]).unwrap();
            let (table, _) = element_table(&roots, target, [400, 300]);
            let go = table.iter().find(|e| e.title.as_deref() == Some("Go")).unwrap();
            let rect = [go.x as f64 + 100.0, go.y as f64 + 100.0, go.w as f64, go.h as f64];
            ax.hold("c1", target, go, rect);
            let names = ["c1".to_string(), "c2".to_string()];
            assert_eq!(ax.held(&names), vec![("c1".to_string(), Some(rect))], "gtk4: {gtk4}");
            // GTK 4 only tells the place in the window, so the window's own move counts.
            if gtk4 {
                x.store(130, std::sync::atomic::Ordering::SeqCst);
            } else {
                ax.src
                    .nodes
                    .get_mut(&obj(":1.5", "/go"))
                    .unwrap()
                    .0
                    .extents
                    .as_mut()
                    .unwrap()[0] += 30;
            }
            let moved = [rect[0] + 30.0, rect[1], rect[2], rect[3]];
            assert_eq!(ax.held(&names), vec![("c1".to_string(), Some(moved))], "gtk4: {gtk4}");
            ax.src.nodes.remove(&obj(":1.5", "/go"));
            assert_eq!(ax.held(&names), vec![("c1".to_string(), None)]);
            assert_eq!(ax.held(&[]), vec![]);
            assert_eq!(ax.held(&names), vec![], "forgotten");
        }
    }
}
