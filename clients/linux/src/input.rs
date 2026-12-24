//! Planned events to Linux input operations, and the background-mode rule.
//!
//! Background mode never touches the pointer or the keyboard: on Linux it
//! acts only through AT-SPI on the bound target's elements (`press #N`,
//! `type #N`, `focus #N`; the session turns `click X Y` on a control into its
//! press), so other pointer and key input is refused there. Drive mode
//! posts system input through XTest (X11) or the RemoteDesktop portal
//! (Wayland); both use the operations below.

use colleo_client_core::backend::Input;
use colleo_client_core::lines::Button;
use colleo_client_core::plan::{Held, PlannedEvent};
use colleo_client_core::privacy::TargetBinding;
use colleo_client_core::protocol::Mode;

use crate::keysyms;
use crate::typing::InputMethod;

#[derive(Debug, Clone, PartialEq)]
pub enum Op {
    /// Absolute pointer position in global points (X11 root pixels).
    Motion {
        x: f64,
        y: f64,
    },
    Button {
        button: Button,
        press: bool,
    },
    /// X button 4 to 7, `count` clicks.
    Scroll {
        x_button: u8,
        count: u32,
    },
    Key {
        keysym: u32,
        press: bool,
    },
    Sleep {
        ms: u64,
    },
}

pub fn ops(events: &[PlannedEvent]) -> Result<Vec<Op>, String> {
    let mut out = Vec::new();
    for e in events {
        match e {
            PlannedEvent::MouseMove { x, y } => out.push(Op::Motion { x: *x, y: *y }),
            PlannedEvent::MouseDown { button } => out.push(Op::Button {
                button: *button,
                press: true,
            }),
            PlannedEvent::MouseUp { button } => out.push(Op::Button {
                button: *button,
                press: false,
            }),
            PlannedEvent::Scroll { dx, dy } => {
                for (b, n) in keysyms::scroll_buttons(*dx, *dy) {
                    out.push(Op::Scroll { x_button: b, count: n });
                }
            }
            PlannedEvent::KeyDown { key } => out.push(Op::Key {
                keysym: keysyms::keysym(key)?,
                press: true,
            }),
            PlannedEvent::KeyUp { key } => out.push(Op::Key {
                keysym: keysyms::keysym(key)?,
                press: false,
            }),
            PlannedEvent::Unicode { text } => {
                for c in text.chars() {
                    let keysym = keysyms::char_keysym(c).ok_or("bad_command: control character in text")?;
                    out.push(Op::Key { keysym, press: true });
                    out.push(Op::Key { keysym, press: false });
                }
            }
            PlannedEvent::Sleep { ms } => out.push(Op::Sleep { ms: *ms }),
        }
    }
    Ok(out)
}

pub const BACKGROUND_REFUSAL: &str = "bad_command: background mode on Linux acts on elements only (press #N, type #N, focus #N); pointer and keys need drive mode";

/// Background and dry-run input: posts nothing. Drive mode gets a real backend.
pub struct ElementsOnly;

impl Input for ElementsOnly {
    fn name(&self) -> &'static str {
        "at-spi"
    }
    fn post(
        &mut self,
        _events: &[PlannedEvent],
        mode: Mode,
        _target: Option<TargetBinding>,
    ) -> Result<&'static str, String> {
        match mode {
            Mode::Background => Err(BACKGROUND_REFUSAL.into()),
            Mode::Drive => Err("bad_command: drive mode was not set up for this session".into()),
            Mode::DryRun | Mode::Guide => Err("bad_command: this mode posts nothing".into()),
        }
    }
}

/// A way to post system input: XTest or the RemoteDesktop portal.
pub trait Post {
    fn name(&self) -> &'static str;
    fn op(&mut self, op: Op) -> Result<(), String>;
    fn flush(&mut self) -> Result<(), String> {
        Ok(())
    }
    /// Characters no key of the keyboard has, put in another way. False: they
    /// go as keys like the others.
    fn insert(&mut self, _text: &str) -> Result<bool, String> {
        Ok(false)
    }
    /// Whether the user holds a modifier key; `ours` are held from here.
    fn user_holds_modifier(&mut self, _ours: &[u32]) -> Result<bool, String> {
        Ok(false)
    }
}

/// `text` in runs a US keyboard has keys for (true) and others. What stands
/// between two others on one line goes with them: every run of theirs is a
/// paste, and an app that is slow with one would mix up what follows.
fn runs(text: &str) -> Vec<(bool, String)> {
    let mut out: Vec<(bool, String)> = Vec::new();
    let mut add = |plain, part: &str| match out.last_mut() {
        _ if part.is_empty() => {}
        Some((p, run)) if *p == plain => run.push_str(part),
        _ => out.push((plain, part.into())),
    };
    for line in text.split_inclusive(['\n', '\r', '\t']) {
        let first = line.find(|c: char| !c.is_ascii()).unwrap_or(line.len());
        let end = line
            .char_indices()
            .rfind(|(_, c)| !c.is_ascii())
            .map_or(first, |(i, c)| i + c.len_utf8());
        add(true, &line[..first]);
        add(false, &line[first..end]);
        add(true, &line[end..]);
    }
    out
}

/// Drive-mode input that knows what it holds down, so that a stop, a takeover,
/// a failed post and the end of the session let go of it.
pub struct SystemInput<P: Post> {
    out: P,
    held: Held,
    /// The user's own input, from a paired phone: keys they hold are no reason to refuse.
    pub theirs: bool,
    /// An input method for Chinese or Japanese rests while text is typed.
    method: InputMethod,
    /// Wayland does not say what lies over a window, so an app's window has to
    /// be the one in front before the pointer goes there.
    pub front: Option<Front>,
}

/// Whether the active window is that app's.
pub type Front = Box<dyn FnMut(TargetBinding) -> bool>;

pub const NOT_IN_FRONT: &str =
    "the app's window is not in front, and this desktop lets only the user bring it there: ask them to click it";

/// What an app needs to see the pointer arrive before the button goes down, and to be done with one
/// click before the next. Without it a GTK 3 app under X11 misses the second click about every other time.
const ARRIVE_MS: u64 = 10;
const CLICKED_MS: u64 = 25;

impl<P: Post> SystemInput<P> {
    pub fn new(out: P) -> Self {
        SystemInput {
            out,
            held: Held::default(),
            theirs: false,
            method: InputMethod::default(),
            front: None,
        }
    }

    fn send(&mut self, events: &[PlannedEvent]) -> Result<(), String> {
        for (i, e) in events.iter().enumerate() {
            if let PlannedEvent::Unicode { text } = e {
                self.write(text)?;
                continue;
            }
            let before = i.checked_sub(1).map(|i| &events[i]);
            if matches!(
                (before, e),
                (Some(PlannedEvent::MouseMove { .. }), PlannedEvent::MouseDown { .. })
            ) {
                self.out.op(Op::Sleep { ms: ARRIVE_MS })?;
            }
            for op in ops(std::slice::from_ref(e))? {
                self.out.op(op)?;
            }
            self.held.apply(e);
        }
        self.out.flush()
    }

    fn write(&mut self, text: &str) -> Result<(), String> {
        for (plain, run) in runs(text) {
            if plain || !self.out.insert(&run)? {
                for op in ops(&[PlannedEvent::Unicode { text: run }])? {
                    let up = match op {
                        Op::Key { keysym, .. } => Some(Op::Key { keysym, press: false }),
                        _ => None,
                    };
                    if let Err(e) = self.out.op(op) {
                        // It may have gone down all the same: a letter left down repeats for ever.
                        if let Some(up) = up {
                            let _ = self.out.op(up);
                        }
                        return Err(e);
                    }
                }
            }
        }
        Ok(())
    }

    fn drop_held(&mut self, events: Vec<PlannedEvent>) -> Result<Vec<String>, String> {
        let names = self.held.names();
        // One that fails does not keep the others down.
        let mut failed = Ok(());
        for e in events {
            failed = self.send(&[e]).and(failed);
        }
        self.held.clear();
        failed.map(|()| names)
    }
}

impl<P: Post> Input for SystemInput<P> {
    fn name(&self) -> &'static str {
        self.out.name()
    }

    fn post(
        &mut self,
        events: &[PlannedEvent],
        mode: Mode,
        target: Option<TargetBinding>,
    ) -> Result<&'static str, String> {
        if mode != Mode::Drive {
            return ElementsOnly.post(events, mode, target);
        }
        ops(events)?; // nothing is posted when one of them can not be
        if let (Some(front), Some(app)) = (&mut self.front, target)
            && !front(app)
        {
            return Err(NOT_IN_FRONT.into());
        }
        if !self.theirs {
            let ours: Vec<u32> = self
                .held
                .keys()
                .iter()
                .filter_map(|k| keysyms::keysym(k).ok())
                .collect();
            if self.out.user_holds_modifier(&ours)? {
                return Err("bad_command: the user holds a modifier key".into());
            }
        }
        // A phone's text brings its own rest (`HandsBackend::plain`).
        let writes = !self.theirs && events.iter().any(|e| matches!(e, PlannedEvent::Unicode { .. }));
        if writes {
            self.method.rest(true);
        }
        let mut sent = self.send(events);
        if sent.is_ok()
            && matches!(
                events,
                [.., PlannedEvent::MouseDown { .. }, PlannedEvent::MouseUp { .. }]
            )
        {
            sent = self.out.op(Op::Sleep { ms: CLICKED_MS });
        }
        if writes {
            self.method.rest(false);
        }
        if let Err(e) = sent {
            let _ = self.let_go();
            return Err(e);
        }
        Ok("hid-events")
    }

    fn held(&self) -> Vec<String> {
        self.held.names()
    }

    fn release_all(&mut self) -> Result<Vec<String>, String> {
        self.drop_held(self.held.release_events())
    }

    fn let_go(&mut self) -> Result<Vec<String>, String> {
        self.drop_held(self.held.let_go_events())
    }
}

impl<P: Post> Drop for SystemInput<P> {
    fn drop(&mut self) {
        if !self.held.is_empty() {
            let _ = self.let_go();
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn scroll_commands_keep_the_page_direction() {
        // Public #322: `scroll X Y DX DY` is in screenshot pixels, DY > 0
        // down. 120 px (the brain's NOTCH_PX) are one click.
        use colleo_client_core::lines::parse;
        use colleo_client_core::plan::{Mapping, plan};

        let map = Mapping {
            region: [0.0, 0.0, 128.0, 96.0],
            frame: [128, 96],
        };
        let scroll = |s: &str| ops(&plan(&parse(s).unwrap(), &map).unwrap()).unwrap();
        assert_eq!(
            scroll("scroll 64 48 0 360")[1..],
            [Op::Scroll { x_button: 5, count: 3 }]
        );
        assert_eq!(
            scroll("scroll 64 48 80 -120")[1..],
            [
                Op::Scroll { x_button: 4, count: 1 },
                Op::Scroll { x_button: 7, count: 1 },
            ]
        );
        assert_eq!(scroll("scroll 64 48 0 3")[1..], [Op::Scroll { x_button: 5, count: 1 }]);
        assert_eq!(
            scroll("scroll 64 48 -80000 0")[1..],
            [Op::Scroll {
                x_button: 6,
                count: 100
            }]
        );
    }

    #[test]
    fn events_to_ops() {
        let ev = vec![
            PlannedEvent::MouseMove { x: 10.5, y: 20.5 },
            PlannedEvent::MouseDown { button: Button::Left },
            PlannedEvent::MouseUp { button: Button::Left },
            PlannedEvent::Scroll { dx: 0, dy: -6 },
            PlannedEvent::KeyDown { key: "ctrl".into() },
            PlannedEvent::KeyUp { key: "ctrl".into() },
            PlannedEvent::Unicode { text: "é\n".into() },
            PlannedEvent::Sleep { ms: 5 },
        ];
        let o = ops(&ev).unwrap();
        assert_eq!(o[0], Op::Motion { x: 10.5, y: 20.5 });
        assert_eq!(o[3], Op::Scroll { x_button: 5, count: 2 });
        assert_eq!(
            o[4],
            Op::Key {
                keysym: 0xffe3,
                press: true
            }
        );
        assert_eq!(
            &o[6..10],
            &[
                Op::Key {
                    keysym: 0xe9,
                    press: true
                },
                Op::Key {
                    keysym: 0xe9,
                    press: false
                },
                Op::Key {
                    keysym: 0xff0d,
                    press: true
                },
                Op::Key {
                    keysym: 0xff0d,
                    press: false
                },
            ]
        );
        assert!(ops(&[PlannedEvent::KeyDown { key: "hyper".into() }]).is_err());
        assert!(ops(&[PlannedEvent::Unicode { text: "\u{7}".into() }]).is_err());
    }

    #[test]
    fn background_never_posts_coordinates() {
        let mut i = ElementsOnly;
        let r = i.post(&[PlannedEvent::MouseMove { x: 1.0, y: 1.0 }], Mode::Background, None);
        assert_eq!(r, Err(BACKGROUND_REFUSAL.into()));
        assert!(i.post(&[], Mode::Guide, None).is_err());
    }

    #[test]
    fn text_without_keys_is_inserted_in_its_place() {
        assert_eq!(
            runs("a 狗é\nb"),
            [(true, "a ".into()), (false, "狗é".into()), (true, "\nb".into())]
        );
        assert_eq!(
            runs("hi 貓 and 狗.\t鳥"),
            [
                (true, "hi ".into()),
                (false, "貓 and 狗".into()),
                (true, ".\t".into()),
                (false, "鳥".into())
            ],
            "one paste for each line"
        );
        assert_eq!(runs("\nab\r\n"), [(true, "\nab\r\n".into())]);
        let mut i = SystemInput::new(Out {
            inserts: Some(vec![]),
            ..Out::default()
        });
        i.theirs = true; // no input method of this computer is touched by a test
        i.post(&[PlannedEvent::Unicode { text: "a狗".into() }], Mode::Drive, None)
            .unwrap();
        assert_eq!((i.out.ops.len(), i.out.inserts.clone()), (2, Some(vec!["狗".into()])));
    }

    #[derive(Default)]
    struct Out {
        inserts: Option<Vec<String>>,
        ops: Vec<Op>,
        user: Vec<u32>,
        fail: Option<usize>,
    }

    impl Post for Out {
        fn name(&self) -> &'static str {
            "test"
        }
        fn op(&mut self, op: Op) -> Result<(), String> {
            if self.fail == Some(self.ops.len()) {
                self.fail = None;
                return Err("gone".into());
            }
            self.ops.push(op);
            Ok(())
        }
        fn insert(&mut self, text: &str) -> Result<bool, String> {
            Ok(self.inserts.as_mut().map(|i| i.push(text.into())).is_some())
        }
        fn user_holds_modifier(&mut self, ours: &[u32]) -> Result<bool, String> {
            Ok(self.user.iter().any(|k| !ours.contains(k)))
        }
    }

    #[test]
    fn a_window_that_is_not_in_front_gets_no_click() {
        let app = TargetBinding { pid: 7, start_time: 1 };
        let seen = std::rc::Rc::new(std::cell::Cell::new(false));
        let mut input = SystemInput::new(Out::default());
        let front = seen.clone();
        input.front = Some(Box::new(move |a| a == app && front.get()));
        assert_eq!(
            input.post(&down_at(1.0), Mode::Drive, Some(app)),
            Err(NOT_IN_FRONT.into())
        );
        assert!(input.out.ops.is_empty() && input.held().is_empty());
        seen.set(true);
        assert!(input.post(&down_at(1.0), Mode::Drive, Some(app)).is_ok());
        seen.set(false);
        // The whole screen is shared: there is no one window to be in front.
        assert!(input.post(&down_at(2.0), Mode::Drive, None).is_ok());
        assert!(input.release_all().is_ok(), "letting go never waits for a window");
    }

    #[test]
    fn a_letter_whose_post_failed_is_let_go_of_and_nothing_more_is_typed() {
        let key = |keysym, press| Op::Key { keysym, press };
        // The answer to going down gets lost, then the one to coming up.
        for (fail, posted) in [
            (2, vec![key(0x64, true), key(0x64, false), key(0x6f, false)]),
            (
                3,
                vec![key(0x64, true), key(0x64, false), key(0x6f, true), key(0x6f, false)],
            ),
        ] {
            let mut i = SystemInput::new(Out {
                fail: Some(fail),
                ..Out::default()
            });
            i.theirs = true; // no input method of this computer is touched by a test
            let text = PlannedEvent::Unicode { text: "dog".into() };
            assert_eq!(i.post(&[text], Mode::Drive, None), Err("gone".into()));
            assert_eq!(i.out.ops, posted);
        }
    }

    fn down_at(x: f64) -> [PlannedEvent; 2] {
        [
            PlannedEvent::MouseMove { x, y: 5.0 },
            PlannedEvent::MouseDown { button: Button::Left },
        ]
    }

    #[test]
    fn an_app_gets_time_to_see_each_click() {
        let mut i = SystemInput::new(Out::default());
        let mut click = down_at(10.0).to_vec();
        click.push(PlannedEvent::MouseUp { button: Button::Left });
        i.post(&click, Mode::Drive, None).unwrap();
        let rests: Vec<_> = (0..)
            .zip(&i.out.ops)
            .filter(|(_, o)| matches!(o, Op::Sleep { .. }))
            .collect();
        assert_eq!(
            rests,
            [(1, &Op::Sleep { ms: ARRIVE_MS }), (4, &Op::Sleep { ms: CLICKED_MS })]
        );
    }

    #[test]
    fn a_stop_lets_go_of_the_button_where_it_went_down_and_of_every_key() {
        let mut i = SystemInput::new(Out::default());
        i.post(&down_at(10.0), Mode::Drive, None).unwrap();
        let ctrl = PlannedEvent::KeyDown { key: "ctrl".into() };
        i.post(&[PlannedEvent::MouseMove { x: 90.0, y: 5.0 }, ctrl], Mode::Drive, None)
            .unwrap();
        assert_eq!(i.held(), ["ctrl", "mouse_left"]);
        i.out.ops.clear();
        assert_eq!(i.let_go().unwrap().len(), 2);
        assert_eq!(
            i.out.ops,
            [
                Op::Motion { x: 10.0, y: 5.0 },
                Op::Button {
                    button: Button::Left,
                    press: false
                },
                Op::Key {
                    keysym: 0xffe3,
                    press: false
                },
            ]
        );
        assert!(i.held().is_empty());
    }

    #[test]
    fn a_post_that_fails_part_way_leaves_nothing_down() {
        let mut i = SystemInput::new(Out {
            fail: Some(3),
            ..Out::default()
        });
        let mut all = down_at(10.0).to_vec();
        all.extend([
            PlannedEvent::MouseMove { x: 20.0, y: 5.0 },
            PlannedEvent::MouseMove { x: 30.0, y: 5.0 },
        ]);
        assert_eq!(i.post(&all, Mode::Drive, None), Err("gone".into()));
        assert!(i.held().is_empty());
        assert_eq!(
            i.out.ops.last(),
            Some(&Op::Button {
                button: Button::Left,
                press: false
            })
        );
    }

    #[test]
    fn only_a_modifier_that_the_user_holds_stops_the_agent() {
        let mut i = SystemInput::new(Out::default());
        i.post(&[PlannedEvent::KeyDown { key: "ctrl".into() }], Mode::Drive, None)
            .unwrap();
        i.out.user = vec![0xffe3];
        assert!(
            i.post(&down_at(1.0), Mode::Drive, None).is_ok(),
            "ctrl is held from here"
        );
        i.out.user = vec![0xffe1];
        assert!(i.post(&down_at(1.0), Mode::Drive, None).is_err());
        i.theirs = true;
        assert!(i.post(&down_at(1.0), Mode::Drive, None).is_ok());
    }
}
