//! The app's shortcuts: hold one to talk, press one to open the bar. Windows
//! takes them with RegisterHotKey (`win::shell`), so no other key is read and
//! the app in front does not also get them. It says when one goes down, never
//! when it comes up; that is looked up while it is held ([`Held`]).

use crate::keys;

pub const TALK: &str = "colleo-talk";
pub const OPEN: &str = "colleo-open";
pub const CALL: &str = "colleo-call";
/// Hold to talk to the whole team.
pub const WALKIE: &str = "colleo-walkie";
/// The user's own stop keys, next to Esc twice.
pub const STOP: &str = "colleo-alt-stop";

pub const MOD_ALT: u32 = 1;
pub const MOD_CONTROL: u32 = 2;
pub const MOD_SHIFT: u32 = 4;
pub const MOD_WIN: u32 = 8;
/// Windows says a held key once, not again and again.
pub const MOD_NOREPEAT: u32 = 0x4000;

const VK_SHIFT: u16 = 0x10;
const VK_CONTROL: u16 = 0x11;
const VK_MENU: u16 = 0x12;
const VK_LWIN: u16 = 0x5B;

#[derive(Debug, Clone, PartialEq)]
pub struct Shortcut {
    pub mods: u32,
    pub key: String,
    pub vk: u16,
}

impl Shortcut {
    /// `ctrl+space`, `ctrl+alt+space`. One key and at least one of Ctrl, Alt
    /// and Win: a bare key would be taken from every app. F1 to F11 may stand
    /// alone; Windows keeps F12 for debuggers.
    pub fn parse(text: &str) -> Result<Shortcut, String> {
        let (mut mods, mut key) = (0, String::new());
        for part in text.split('+').map(|p| p.trim().to_ascii_lowercase()) {
            match part.as_str() {
                "ctrl" | "control" => mods |= MOD_CONTROL,
                "alt" | "option" => mods |= MOD_ALT,
                "shift" => mods |= MOD_SHIFT,
                "super" | "logo" | "cmd" | "win" => mods |= MOD_WIN,
                "" => return Err(format!("not a shortcut: {text}")),
                _ if key.is_empty() => key = part,
                _ => return Err(format!("one key only: {text}")),
            }
        }
        let function = key.len() > 1 && key.starts_with('f') && key[1..].parse::<u8>().is_ok_and(|n| n < 12);
        if !(mods & (MOD_CONTROL | MOD_ALT | MOD_WIN) != 0 || function) || key == "escape" || key == "esc" {
            return Err(format!("a shortcut needs Ctrl, Alt or Win and a key: {text}"));
        }
        let vk = vk_of(&key).ok_or_else(|| format!("unknown key: {text}"))?;
        Ok(Shortcut { mods, key, vk })
    }

    /// The keys that are down while it is held, any side of a modifier.
    pub fn vks(&self) -> Vec<u16> {
        let mut out = vec![self.vk];
        for (bit, vk) in [
            (MOD_CONTROL, VK_CONTROL),
            (MOD_ALT, VK_MENU),
            (MOD_SHIFT, VK_SHIFT),
            (MOD_WIN, VK_LWIN),
        ] {
            if self.mods & bit != 0 {
                out.push(vk);
            }
        }
        out
    }
}

/// A key's virtual key as on a US keyboard: punctuation has no name in `keys`.
fn vk_of(key: &str) -> Option<u16> {
    let mut chars = key.chars();
    if let (Some(c), None) = (chars.next(), chars.next())
        && let Some(vk) = match c {
            ';' => Some(0xBA),
            '=' => Some(0xBB),
            ',' => Some(0xBC),
            '-' => Some(0xBD),
            '.' => Some(0xBE),
            '/' => Some(0xBF),
            '`' => Some(0xC0),
            '[' => Some(0xDB),
            '\\' => Some(0xDC),
            ']' => Some(0xDD),
            '\'' => Some(0xDE),
            _ => None,
        }
    {
        return Some(vk);
    }
    match keys::virtual_key(key) {
        Ok(keys::Vk::Code(vk)) => Some(vk),
        _ => None,
    }
}

/// Which shortcuts to bind, by id.
pub type Bindings = Vec<(&'static str, Shortcut)>;

/// The shortcuts that are down, and which of them came up.
#[derive(Default)]
pub struct Held(Vec<(&'static str, Shortcut)>);

impl Held {
    /// Whether this is a new press.
    pub fn press(&mut self, id: &'static str, s: &Shortcut) -> bool {
        if self.0.iter().any(|(i, _)| *i == id) {
            return false;
        }
        self.0.push((id, s.clone()));
        true
    }

    /// The ones that ended: one of their keys is up.
    pub fn released(&mut self, down: &dyn Fn(u16) -> bool) -> Vec<&'static str> {
        let mut over = Vec::new();
        self.0.retain(|(id, s)| {
            // Either Win key counts.
            let held = s
                .vks()
                .iter()
                .all(|vk| down(*vk) || (*vk == VK_LWIN && down(VK_LWIN + 1)));
            if !held {
                over.push(*id);
            }
            held
        });
        over
    }

    pub fn is_empty(&self) -> bool {
        self.0.is_empty()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn shortcuts_parse_as_the_user_writes_them() {
        let talk = Shortcut::parse("Ctrl+Space").unwrap();
        assert_eq!((talk.mods, talk.vk), (MOD_CONTROL, 0x20));
        let open = Shortcut::parse("ctrl+alt+space").unwrap();
        assert_eq!(open.mods, MOD_CONTROL | MOD_ALT);
        assert_eq!(Shortcut::parse("super+shift+k").unwrap().mods, MOD_WIN | MOD_SHIFT);
        assert_eq!(Shortcut::parse("f9").unwrap().mods, 0);
        assert_eq!(Shortcut::parse("ctrl+,").unwrap().vk, 0xBC);
        for bad in [
            "f",
            "f12",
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

    #[test]
    fn a_held_shortcut_is_one_press_until_any_key_of_it_is_up() {
        let (mut h, s) = (Held::default(), Shortcut::parse("ctrl+space").unwrap());
        assert!(h.press(TALK, &s));
        assert!(!h.press(TALK, &s), "a repeat");
        assert!(h.released(&|_| true).is_empty());
        assert_eq!(h.released(&|vk| vk == VK_CONTROL), [TALK]);
        assert!(h.is_empty() && h.press(TALK, &s));
        let win = Shortcut::parse("win+k").unwrap();
        let mut h = Held::default();
        h.press(OPEN, &win);
        assert!(h.released(&|vk| vk != VK_LWIN).is_empty(), "the right Win key");
    }
}
