//! The user's own mouse and keyboard, from their paired phone (`phone.hands`).
//! What it posts counts as the user's: an agent that has the pointer pauses,
//! Colleo's own windows answer, and Esc twice stops everything. Nothing of it
//! is logged. The same rules as the Mac app's RemoteHands.swift.
//!
//! Places are fractions of the picture the phone shows.

use serde_json::Value;

use crate::backend::Input;
use crate::lines::Button;
use crate::plan::{LINES_PER_NOTCH, PlannedEvent};
use crate::protocol::Mode;
use crate::safety::UserEventKind;

/// The OS side.
pub struct HandsBackend {
    /// System input of its own: it lets go of its own keys only.
    pub input: Box<dyn Input>,
    pub locked: Box<dyn FnMut() -> bool>,
    /// Typed text arrives as finished characters; an input method for Chinese
    /// or Japanese would take them for its own keys. True while it must rest.
    pub plain: Box<dyn FnMut(bool)>,
}

pub struct Hands {
    b: HandsBackend,
    keys: Vec<String>,
    held: Vec<Button>,
    point: Option<(f64, f64)>,
    /// Points not scrolled yet: a wheel turns in whole notches.
    rest: [f64; 2],
    resting: bool,
}

/// How far one notch of a wheel scrolls in most apps, in points.
const NOTCH_PT: f64 = 48.0;
const MODIFIERS: [&str; 4] = ["shift", "control", "alt", "cmd"];

/// The phone shows a Mac's keyboard: Command is what copies and pastes there.
fn key_name(k: &str) -> Option<String> {
    let k = k.trim().to_lowercase();
    Some(match k.as_str() {
        "cmd" | "command" | "ctrl" | "control" => "control".into(),
        "option" | "alt" => "alt".into(),
        "" => return None,
        _ => k,
    })
}

fn button(v: &Value) -> Option<Button> {
    match v.as_i64()? {
        0 => Some(Button::Left),
        1 => Some(Button::Right),
        2 => Some(Button::Middle),
        _ => None,
    }
}

impl Hands {
    pub fn new(b: HandsBackend) -> Hands {
        Hands {
            b,
            keys: Vec::new(),
            held: Vec::new(),
            point: None,
            rest: [0.0; 2],
            resting: false,
        }
    }

    pub fn locked(&mut self) -> bool {
        (self.b.locked)()
    }

    /// `[m, x, y]` move, `[d | u, button, x, y, clicks]`, `[s, x, y, dx, dy]`
    /// scroll in points, `[k, key, 1 | 0]`, `[t, text]`. Anything else is left
    /// out. `did` hears what the user did, before it happens.
    pub fn play(&mut self, events: &[Value], area: [f64; 4], did: &mut dyn FnMut(UserEventKind)) {
        for e in events {
            let Some(e) = e.as_array() else { continue };
            let word = e.first().and_then(Value::as_str).unwrap_or("");
            match (word, e.len()) {
                ("m", 3) => {
                    if let Some(p) = place(area, &e[1], &e[2]) {
                        did(UserEventKind::MouseMove);
                        self.go(p);
                    }
                }
                ("d" | "u", 5) => {
                    let (Some(b), Some(p)) = (button(&e[1]), place(area, &e[2], &e[3])) else {
                        continue;
                    };
                    let down = word == "d";
                    if self.held.contains(&b) == down {
                        continue;
                    }
                    if down {
                        did(UserEventKind::MouseDown);
                    }
                    self.go(p);
                    if down {
                        self.held.push(b);
                        self.post(PlannedEvent::MouseDown { button: b });
                    } else {
                        self.held.retain(|x| *x != b);
                        self.post(PlannedEvent::MouseUp { button: b });
                    }
                }
                ("s", 5) => {
                    let (Some(p), Some(dx), Some(dy)) = (place(area, &e[1], &e[2]), e[3].as_f64(), e[4].as_f64())
                    else {
                        continue;
                    };
                    if dx.abs() >= 5000.0 || dy.abs() >= 5000.0 {
                        continue;
                    }
                    did(UserEventKind::Scroll);
                    self.go(p);
                    let mut lines = [0; 2];
                    for (i, d) in [dx, dy].into_iter().enumerate() {
                        if d * self.rest[i] < 0.0 {
                            self.rest[i] = 0.0; // the other way: at once
                        }
                        self.rest[i] += d;
                        let notches = (self.rest[i] / NOTCH_PT).trunc();
                        self.rest[i] -= notches * NOTCH_PT;
                        lines[i] = notches as i64 * LINES_PER_NOTCH;
                    }
                    if lines != [0, 0] {
                        self.post(PlannedEvent::Scroll {
                            dx: lines[0],
                            dy: lines[1],
                        });
                    }
                }
                ("k", 3) => {
                    let Some(key) = e[1].as_str().and_then(key_name) else {
                        continue;
                    };
                    self.press(key, e[2].as_i64() == Some(1), did);
                }
                ("t", 2) => {
                    if let Some(t) = e[1].as_str() {
                        did(UserEventKind::KeyDown { escape: false });
                        self.rest_input_method(true);
                        let text: String = t.chars().take(4000).filter(|c| !c.is_control() || *c == '\n').collect();
                        self.post(PlannedEvent::Unicode { text });
                    }
                }
                _ => {}
            }
        }
    }

    fn press(&mut self, key: String, down: bool, did: &mut dyn FnMut(UserEventKind)) {
        if key.chars().count() == 1 {
            self.rest_input_method(false); // a real key: the user's input method is wanted
        }
        if down {
            if !MODIFIERS.contains(&key.as_str()) {
                did(UserEventKind::KeyDown {
                    escape: key == "escape",
                });
            }
            if self.keys.contains(&key) {
                // Again while held: a repeat.
                if MODIFIERS.contains(&key.as_str()) {
                    return;
                }
                self.post(PlannedEvent::KeyUp { key: key.clone() });
            } else {
                self.keys.push(key.clone());
            }
            self.post(PlannedEvent::KeyDown { key });
        } else if self.keys.contains(&key) {
            self.keys.retain(|k| *k != key);
            self.post(PlannedEvent::KeyUp { key });
        }
    }

    fn go(&mut self, p: (f64, f64)) {
        if self.point != Some(p) {
            self.point = Some(p);
            self.post(PlannedEvent::MouseMove { x: p.0, y: p.1 });
        }
    }

    fn post(&mut self, e: PlannedEvent) {
        let _ = self.b.input.post(&[e], Mode::Drive, None);
    }

    fn rest_input_method(&mut self, on: bool) {
        if self.resting != on {
            self.resting = on;
            (self.b.plain)(on);
        }
    }
}

/// Nothing stays pressed when the phone is gone.
impl Drop for Hands {
    fn drop(&mut self) {
        let _ = self.b.input.release_all();
        self.rest_input_method(false);
    }
}

fn place(a: [f64; 4], x: &Value, y: &Value) -> Option<(f64, f64)> {
    let (x, y) = (x.as_f64()?, y.as_f64()?);
    // The last point of a screen, not the first one of the next.
    let at = |f: f64, from: f64, size: f64| from + f.clamp(0.0, 1.0) * (size - 1.0).max(0.0);
    (x.is_finite() && y.is_finite()).then(|| (at(x, a[0], a[2]), at(y, a[1], a[3])))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::fakes::FakeInput;
    use serde_json::json;
    use std::cell::RefCell;
    use std::rc::Rc;

    const AREA: [f64; 4] = [100.0, 0.0, 801.0, 601.0];

    fn hands() -> (Hands, FakeInput, Rc<RefCell<Vec<bool>>>) {
        let input = FakeInput::default();
        let rested = Rc::new(RefCell::new(Vec::new()));
        let (seen, r) = (input.clone(), rested.clone());
        let b = HandsBackend {
            input: Box::new(input),
            locked: Box::new(|| false),
            plain: Box::new(move |on| r.borrow_mut().push(on)),
        };
        (Hands::new(b), seen, rested)
    }

    fn play(h: &mut Hands, events: Value) -> Vec<UserEventKind> {
        let mut did = Vec::new();
        h.play(events.as_array().unwrap(), AREA, &mut |k| did.push(k));
        did
    }

    fn posted(i: &FakeInput) -> Vec<String> {
        i.posted.borrow_mut().drain(..).map(|(_, e)| e.to_string()).collect()
    }

    #[test]
    fn a_tap_lands_where_the_finger_is_and_counts_as_the_users() {
        let (mut h, i, _) = hands();
        let did = play(
            &mut h,
            json!([
                ["m", 0.5, 0.5],
                ["d", 0, 0.5, 0.5, 1],
                ["u", 0, 0.5, 0.5, 1],
                ["m", 9, 1]
            ]),
        );
        assert_eq!(
            did,
            [
                UserEventKind::MouseMove,
                UserEventKind::MouseDown,
                UserEventKind::MouseMove
            ]
        );
        let p = posted(&i);
        assert_eq!(p.len(), 4, "{p:?}");
        assert_eq!(p[0], "mouse_move 500.0 300.0");
        assert_eq!(p[3], "mouse_move 900.0 600.0", "never on the next screen");
    }

    #[test]
    fn what_makes_no_sense_is_left_out() {
        let (mut h, i, _) = hands();
        let odd = json!([
            ["m", "a", 1],
            ["d", 7, 0, 0, 1],
            ["u", 0, 0, 0, 1],
            ["s", 0, 0, 1e9, 0],
            ["k", "", 1],
            ["x"],
            3,
            ["t"]
        ]);
        assert!(play(&mut h, odd).is_empty() && posted(&i).is_empty());
    }

    #[test]
    fn a_finger_scrolls_in_whole_notches_and_loses_nothing() {
        let (mut h, i, _) = hands();
        for _ in 0..10 {
            play(&mut h, json!([["s", 0.5, 0.5, 0, -12]]));
        }
        let scrolls = posted(&i).into_iter().filter(|e| e.starts_with("scroll")).count();
        assert_eq!(scrolls, 2, "120 points are two notches and a half");
    }

    #[test]
    fn command_copies_and_the_input_method_rests_only_for_typed_text() {
        let (mut h, i, rested) = hands();
        play(
            &mut h,
            json!([
                ["t", "你好\u{7}\n"],
                ["k", "cmd", 1],
                ["k", "c", 1],
                ["k", "c", 0],
                ["k", "cmd", 0]
            ]),
        );
        assert_eq!(*rested.borrow(), [true, false]);
        let p = posted(&i);
        assert_eq!(p[0], "unicode 3 chars", "no control character but the new line");
        assert_eq!(p[1..], ["key_down control", "key_down c", "key_up c", "key_up control"]);
    }

    #[test]
    fn nothing_stays_pressed_when_the_phone_is_gone() {
        let (mut h, i, _) = hands();
        play(&mut h, json!([["k", "shift", 1], ["d", 0, 0.1, 0.1, 1]]));
        assert!(!i.held.borrow().is_empty());
        drop(h);
        assert!(i.held.borrow().is_empty());
    }
}
