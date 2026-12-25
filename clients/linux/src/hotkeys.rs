//! The app's shortcuts: hold one to talk, press one to open the bar. The Mac
//! app's defaults are Control-Space and Shift-Command-Space; here Command is
//! the Super key.
//!
//! X11 grabs exactly these keys on the root window, so no other key is read
//! and the focused app does not also type them. Wayland binds them through
//! the GlobalShortcuts portal next to the stop shortcut
//! (`portal_dbus::start_shortcuts`).

use std::time::{Duration, Instant};

use crate::keysyms;

pub const TALK: &str = "colleo-talk";
pub const OPEN: &str = "colleo-open";
pub const CALL: &str = "colleo-call";
/// Hold to talk to the whole team.
pub const WALKIE: &str = "colleo-walkie";
/// The user's own stop keys, next to Esc twice: the client stops by itself.
pub const STOP: &str = "colleo-alt-stop";

/// GNOME says "pressed" again and again while the keys are held, as a key
/// repeats. Only the first one is a press: otherwise a held shortcut would open
/// and close the bar, and the microphone would be back at once after a stop.
#[derive(Default)]
pub struct Held(std::collections::HashMap<String, Instant>);

impl Held {
    /// Longer than the longest delay before a key repeats, so a release that never came costs one press at most.
    const REPEATS: Duration = Duration::from_millis(2100);

    pub fn press(&mut self, id: &str, now: Instant) -> bool {
        let before = self.0.insert(id.into(), now);
        before.is_none_or(|t| now.duration_since(t) > Self::REPEATS)
    }

    pub fn release(&mut self, id: &str) {
        self.0.remove(id);
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct Shortcut {
    pub ctrl: bool,
    pub alt: bool,
    pub shift: bool,
    pub logo: bool,
    pub key: String,
}

impl Shortcut {
    /// `ctrl+space`, `super+shift+space`. One key and at least one modifier:
    /// a bare key would be taken from every app. F1 to F12 may stand alone.
    pub fn parse(text: &str) -> Result<Shortcut, String> {
        let mut s = Shortcut {
            ctrl: false,
            alt: false,
            shift: false,
            logo: false,
            key: String::new(),
        };
        for part in text.split('+').map(|p| p.trim().to_ascii_lowercase()) {
            match part.as_str() {
                "ctrl" | "control" => s.ctrl = true,
                "alt" | "option" => s.alt = true,
                "shift" => s.shift = true,
                "super" | "logo" | "cmd" | "win" => s.logo = true,
                "" => return Err(format!("not a shortcut: {text}")),
                _ if s.key.is_empty() => s.key = part,
                _ => return Err(format!("one key only: {text}")),
            }
        }
        let function = s.key.len() > 1 && s.key.starts_with('f') && s.key[1..].parse::<u8>().is_ok();
        if !(s.ctrl || s.alt || s.logo || function) || s.key == "escape" || s.key == "esc" {
            return Err(format!("a shortcut needs Ctrl, Alt or Super and a key: {text}"));
        }
        s.keysym()?;
        Ok(s)
    }

    pub fn keysym(&self) -> Result<u32, String> {
        keysyms::keysym(&self.key)
    }

    /// The core protocol's modifier mask: Shift, Control, Mod1 (Alt), Mod4 (Super).
    pub fn mask(&self) -> u16 {
        u16::from(self.shift) | u16::from(self.ctrl) << 2 | u16::from(self.alt) << 3 | u16::from(self.logo) << 6
    }

    /// The portal's `preferred_trigger` (the XDG shortcuts spec). It wants the
    /// name of a key: GNOME binds nothing to a bare `/`, and asks again each time.
    pub fn trigger(&self) -> String {
        let mut out = String::new();
        for (on, name) in [
            (self.ctrl, "CTRL+"),
            (self.alt, "ALT+"),
            (self.shift, "SHIFT+"),
            (self.logo, "LOGO+"),
        ] {
            if on {
                out.push_str(name);
            }
        }
        out + &key_name(&self.key)
    }
}

/// The X name of a key: a sign has one, and capitals count in the rest.
fn key_name(key: &str) -> String {
    let name = match key {
        "`" => "grave",
        "~" => "asciitilde",
        "!" => "exclam",
        "@" => "at",
        "#" => "numbersign",
        "$" => "dollar",
        "%" => "percent",
        "^" => "asciicircum",
        "&" => "ampersand",
        "*" => "asterisk",
        "(" => "parenleft",
        ")" => "parenright",
        "-" => "minus",
        "_" => "underscore",
        "=" => "equal",
        "[" => "bracketleft",
        "]" => "bracketright",
        "{" => "braceleft",
        "}" => "braceright",
        "\\" => "backslash",
        "|" => "bar",
        ";" => "semicolon",
        ":" => "colon",
        "'" => "apostrophe",
        "\"" => "quotedbl",
        "," => "comma",
        "." => "period",
        "<" => "less",
        ">" => "greater",
        "/" => "slash",
        "?" => "question",
        "tab" => "Tab",
        "return" | "enter" => "Return",
        "delete" | "backspace" => "BackSpace",
        "forwarddelete" => "Delete",
        "insert" => "Insert",
        "home" => "Home",
        "end" => "End",
        "pageup" => "Page_Up",
        "pagedown" => "Page_Down",
        "left" => "Left",
        "right" => "Right",
        "up" => "Up",
        "down" => "Down",
        _ if key.len() > 1 && key.starts_with('f') => return key.to_ascii_uppercase(),
        _ => key,
    };
    name.into()
}

/// Which shortcuts to bind, by id.
pub type Bindings = Vec<(&'static str, Shortcut)>;

/// A shortcut went down (true) or up (false).
pub type Pressed = std::sync::Arc<dyn Fn(&str, bool) + Send + Sync>;

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn keys_that_are_held_are_one_press() {
        let (mut held, t) = (Held::default(), Instant::now());
        let at = |ms| t + Duration::from_millis(ms);
        assert!(held.press(OPEN, at(0)));
        assert!((1..200).all(|n| !held.press(OPEN, at(500 + n * 30))));
        assert!(held.press(TALK, at(600)), "another shortcut");
        held.release(OPEN);
        assert!(held.press(OPEN, at(6600)));
        assert!(held.press(OPEN, at(9000)), "its release was lost");
    }

    #[test]
    fn shortcuts_parse_as_the_user_writes_them() {
        let talk = Shortcut::parse("Ctrl+Space").unwrap();
        assert_eq!((talk.mask(), talk.trigger().as_str()), (4, "CTRL+space"));
        let open = Shortcut::parse("super+shift+space").unwrap();
        assert_eq!((open.mask(), open.trigger().as_str()), (65, "SHIFT+LOGO+space"));
        assert_eq!(Shortcut::parse("f9").unwrap().mask(), 0);
        let sign = |s| Shortcut::parse(s).unwrap().trigger();
        assert_eq!(
            (sign("ctrl+alt+/"), sign("ctrl+shift+`")),
            ("CTRL+ALT+slash".into(), "CTRL+SHIFT+grave".into())
        );
        for bad in [
            "f",
            "f13",
            "space",
            "shift+a",
            "ctrl+",
            "ctrl+a+b",
            "ctrl+escape",
            "ctrl+nokey",
        ] {
            assert!(Shortcut::parse(bad).is_err(), "{bad}");
        }
    }
}
