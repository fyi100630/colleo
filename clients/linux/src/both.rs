//! What Background sees when it works on Colleo's own screen (`own`): the
//! user's screen as long as nothing is open there, or when the model asks to
//! look, else its own. The two never mix: in global points its own screen lies
//! far to the right of every screen of the user, so a click that was planned
//! on a picture of the user's can not land on the other one.

use std::cell::Cell;
use std::rc::Rc;
use std::time::{Duration, Instant};

use colleo_client_core::backend::{Capture, Frame, Input};
use colleo_client_core::plan::PlannedEvent;
use colleo_client_core::privacy::{CapturePlan, TargetBinding, WindowInfo};
use colleo_client_core::protocol::{DisplayInfo, Mode};

/// Where Colleo's own screen begins.
pub const OWN: f64 = 100_000.0;

/// The name to `open` for a look at the user's screen.
pub const USERS: &str = "user screen";

pub const ONLY_LOOKS: &str = "users_screen: that is the user's screen, and Background only looks at it";
pub const A_SNAP: &str = "users_screen_only: that app is a snap package, which runs only on the user's screen";
pub const ONLY_ONCE: &str = "runs_only_once: the user has that app open on their screen, and it runs only once";
pub const TRIED: &str = "opened_before: it was started a moment ago and showed no window";
pub const NO_WINDOW: &str = "no_window_yet: it was started, but has shown no window so far";
pub const NOTHING_OPEN: &str = "users_screen: no app is open on Colleo's own screen yet";

/// Shared by the picture, the input and `open`.
#[derive(Clone)]
pub struct Side {
    /// Whether an app is open on Colleo's own screen.
    pub busy: Rc<dyn Fn() -> bool>,
    /// The model asked for a look at the user's screen.
    pub look: Rc<Cell<bool>>,
    /// Which one the last picture shows.
    pub own: Rc<Cell<bool>>,
}

impl Side {
    pub fn new(busy: impl Fn() -> bool + 'static) -> Side {
        Side {
            busy: Rc::new(busy),
            look: Rc::default(),
            own: Rc::new(Cell::new(true)),
        }
    }
}

pub type Tell = Box<dyn Fn(Option<&str>)>;

pub struct Both {
    own: Box<dyn Capture>,
    /// None: the user shares no screen.
    theirs: Option<Box<dyn Capture>>,
    side: Side,
    /// The last picture of the user's screen, for a moment, or why there is none.
    last: Option<(Instant, [f64; 4], Result<Frame, String>)>,
    /// Hears why the user's screen can not be shown, and when it can again.
    tell: Tell,
    told: Option<String>,
}

const KEPT: Duration = Duration::from_millis(300);
/// An app that does not answer costs a second and more each time it is asked.
const HELD: Duration = Duration::from_secs(2);

impl Both {
    pub fn new(own: Box<dyn Capture>, theirs: Option<Box<dyn Capture>>, side: Side, tell: Tell) -> Both {
        Both {
            own,
            theirs,
            side,
            last: None,
            tell,
            told: None,
        }
    }

    /// Whether the user's screen can be shown now. A focused password field, or
    /// a page too large to look for one, holds its picture back; that must not
    /// keep Colleo from working on its own.
    fn sees_theirs(&mut self) -> bool {
        let Some(theirs) = &mut self.theirs else { return false };
        let long = |r: &Result<Frame, String>| if r.is_ok() { KEPT } else { HELD };
        if self.last.as_ref().is_none_or(|(at, _, r)| at.elapsed() > long(r)) {
            theirs.refresh();
            let area = theirs.displays().first().and_then(|d| theirs.display_bounds(d.id));
            let region = area.unwrap_or_default();
            let plan = CapturePlan {
                region,
                keep: None,
                windows: None,
            };
            let id = theirs.displays().first().map_or(1, |d| d.id);
            self.last = Some((Instant::now(), region, theirs.grab(id, &plan)));
        }
        let why = self.last.as_ref().and_then(|(_, _, r)| r.as_ref().err().cloned());
        if why != self.told {
            (self.tell)(why.as_deref());
            self.told = why;
        }
        self.told.is_none()
    }

    fn on(&self) -> &dyn Capture {
        match &self.theirs {
            Some(theirs) if !self.side.own.get() => theirs.as_ref(),
            _ => self.own.as_ref(),
        }
    }

    fn on_mut(&mut self) -> &mut dyn Capture {
        match &mut self.theirs {
            Some(theirs) if !self.side.own.get() => theirs.as_mut(),
            _ => self.own.as_mut(),
        }
    }

    fn by(&self) -> f64 {
        if self.users() { 0.0 } else { OWN }
    }

    fn plan(&self, plan: &CapturePlan) -> CapturePlan {
        let back = |[x, y, w, h]: [f64; 4]| [x - self.by(), y, w, h];
        CapturePlan {
            region: back(plan.region),
            keep: plan.keep.as_ref().map(|k| k.iter().copied().map(back).collect()),
            ..plan.clone()
        }
    }
}

impl Capture for Both {
    fn refresh(&mut self) {
        let own = (self.side.busy)() && !self.side.look.get();
        let own = own || !self.sees_theirs();
        self.side.own.set(own);
        if own {
            self.own.refresh();
        }
    }

    fn displays(&self) -> Vec<DisplayInfo> {
        let mut all = self.on().displays();
        for d in &mut all {
            d.origin[0] += self.by();
        }
        all
    }

    fn display_bounds(&self, display: u32) -> Option<[f64; 4]> {
        let [x, y, w, h] = self.on().display_bounds(display)?;
        Some([x + self.by(), y, w, h])
    }

    fn windows(&self) -> Vec<WindowInfo> {
        let mut all = self.on().windows();
        for w in &mut all {
            w.rect[0] += self.by();
        }
        all
    }

    fn grab(&mut self, display: u32, plan: &CapturePlan) -> Result<Frame, String> {
        let plan = self.plan(plan);
        if self.users()
            && let Some((_, region, frame)) = &self.last
            && (*region, &None) == (plan.region, &plan.keep)
        {
            return frame.clone();
        }
        self.on_mut().grab(display, &plan)
    }

    fn look(&mut self, display: u32, plan: &CapturePlan, size: [u32; 2]) -> Result<Vec<u8>, String> {
        let plan = self.plan(plan);
        self.on_mut().look(display, &plan, size)
    }

    fn covered(&self) -> Vec<[f64; 4]> {
        self.on().covered()
    }

    fn users(&self) -> bool {
        self.theirs.is_some() && !self.side.own.get()
    }
}

/// Input for Colleo's own screen only.
pub struct OwnInput<I: Input> {
    pub input: I,
    pub side: Side,
}

impl<I: Input> Input for OwnInput<I> {
    fn name(&self) -> &'static str {
        "own-screen"
    }

    fn post(
        &mut self,
        events: &[PlannedEvent],
        mode: Mode,
        _target: Option<TargetBinding>,
    ) -> Result<&'static str, String> {
        if mode != Mode::Background {
            return Err("bad_command: Colleo's own screen is for Background".into());
        }
        let mut there = Vec::with_capacity(events.len());
        for e in events {
            there.push(match e {
                PlannedEvent::MouseMove { x, .. } if *x < OWN => return Err(ONLY_LOOKS.into()),
                PlannedEvent::MouseMove { x, y } => PlannedEvent::MouseMove { x: x - OWN, y: *y },
                e => e.clone(),
            });
        }
        let lets_go = |e: &PlannedEvent| matches!(e, PlannedEvent::KeyUp { .. } | PlannedEvent::MouseUp { .. });
        if !events.iter().all(lets_go) && !(self.side.busy)() {
            return Err(NOTHING_OPEN.into());
        }
        // Drive's own way: the pointer and the keyboard there are nobody else's.
        self.input.post(&there, Mode::Drive, None)
    }

    fn held(&self) -> Vec<String> {
        self.input.held()
    }

    fn release_all(&mut self) -> Result<Vec<String>, String> {
        self.input.release_all()
    }

    fn let_go(&mut self) -> Result<Vec<String>, String> {
        self.input.let_go()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::cell::RefCell;

    struct Screen([f64; 4], Rc<RefCell<Vec<[f64; 4]>>>, Rc<Cell<bool>>);

    impl Capture for Screen {
        fn displays(&self) -> Vec<DisplayInfo> {
            let [x, y, w, h] = self.0;
            vec![DisplayInfo {
                id: 1,
                width_pt: w,
                height_pt: h,
                scale: 1.0,
                origin: [x, y],
            }]
        }
        fn display_bounds(&self, _: u32) -> Option<[f64; 4]> {
            Some(self.0)
        }
        fn windows(&self) -> Vec<WindowInfo> {
            Vec::new()
        }
        fn grab(&mut self, _: u32, plan: &CapturePlan) -> Result<Frame, String> {
            self.1.borrow_mut().push(plan.region);
            if self.2.get() {
                return Err("held".into());
            }
            Ok(Frame {
                jpeg: Vec::new(),
                width: 1,
                height: 1,
                owner: None,
            })
        }
    }

    #[test]
    fn it_looks_at_the_user_until_an_app_is_open_and_when_asked_to() {
        let (open, grabbed) = (Rc::new(Cell::new(false)), Rc::new(RefCell::new(Vec::new())));
        let busy = open.clone();
        let side = Side::new(move || busy.get());
        let (said, held) = (Rc::new(RefCell::new(Vec::new())), Rc::new(Cell::new(false)));
        let heard = said.clone();
        let mut both = Both::new(
            Box::new(Screen([0.0, 0.0, 1440.0, 900.0], grabbed.clone(), Rc::default())),
            Some(Box::new(Screen(
                [0.0, 0.0, 1920.0, 1080.0],
                Rc::default(),
                held.clone(),
            ))),
            side.clone(),
            Box::new(move |why| heard.borrow_mut().push(why.map(str::to_string))),
        );
        both.refresh();
        assert!(both.users());
        assert_eq!(both.display_bounds(1), Some([0.0, 0.0, 1920.0, 1080.0]));
        open.set(true);
        both.refresh();
        let own = both.display_bounds(1).unwrap();
        assert!(!both.users() && own == [OWN, 0.0, 1440.0, 900.0]);
        let plan = CapturePlan {
            region: own,
            keep: None,
            windows: None,
        };
        let _ = both.grab(1, &plan);
        assert_eq!(grabbed.borrow().as_slice(), [[0.0, 0.0, 1440.0, 900.0]]);
        side.look.set(true);
        both.refresh();
        assert!(both.users());
        // A password field has the keyboard there: its own screen is still worked on.
        held.set(true);
        both.last = None;
        both.refresh();
        assert!(!both.users() && both.display_bounds(1).unwrap()[0] == OWN);
        held.set(false);
        both.last = None;
        both.refresh();
        assert!(both.users());
        assert_eq!(said.borrow().as_slice(), [Some("held".to_string()), None]);
        both.theirs = None;
        both.refresh();
        assert!(!both.users(), "nothing is shared");
    }

    #[derive(Default)]
    struct Sent(Rc<RefCell<Vec<PlannedEvent>>>);

    impl Input for Sent {
        fn name(&self) -> &'static str {
            "test"
        }
        fn post(&mut self, e: &[PlannedEvent], mode: Mode, _: Option<TargetBinding>) -> Result<&'static str, String> {
            assert_eq!(mode, Mode::Drive);
            self.0.borrow_mut().extend(e.iter().cloned());
            Ok("test")
        }
    }

    #[test]
    fn nothing_planned_on_the_users_screen_is_ever_sent() {
        let (sent, open) = (Rc::default(), Rc::new(Cell::new(true)));
        let busy = open.clone();
        let mut input = OwnInput {
            input: Sent(Rc::clone(&sent)),
            side: Side::new(move || busy.get()),
        };
        let to = |x| [PlannedEvent::MouseMove { x, y: 5.0 }];
        assert_eq!(input.post(&to(700.0), Mode::Background, None), Err(ONLY_LOOKS.into()));
        assert!(input.post(&to(OWN + 7.0), Mode::Drive, None).is_err());
        assert!(sent.borrow().is_empty());
        input.post(&to(OWN + 7.0), Mode::Background, None).unwrap();
        assert_eq!(sent.borrow().as_slice(), to(7.0));
        open.set(false);
        let key = [PlannedEvent::KeyDown { key: "a".into() }];
        assert_eq!(input.post(&key, Mode::Background, None), Err(NOTHING_OPEN.into()));
        let up = [PlannedEvent::KeyUp { key: "a".into() }];
        assert!(
            input.post(&up, Mode::Background, None).is_ok(),
            "letting go always works"
        );
    }
}
