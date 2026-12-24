//! What the app's interface needs of Windows besides the session's backends:
//! its shortcuts (RegisterHotKey), what `open` opens (the Start menu's apps),
//! the app in front, and whether the screen is locked.

use std::time::Duration;

use colleo_client_core::app;
use colleo_client_core::privacy::TargetBinding;
use colleo_client_core::protocol::Point;
use windows::Win32::Foundation::POINT;
use windows::Win32::System::Com::CoTaskMemFree;
use windows::Win32::System::StationsAndDesktops::{
    CloseDesktop, DESKTOP_CONTROL_FLAGS, DESKTOP_READOBJECTS, GetUserObjectInformationW, OpenInputDesktop, UOI_NAME,
};
use windows::Win32::UI::Input::KeyboardAndMouse::{GetAsyncKeyState, HOT_KEY_MODIFIERS, RegisterHotKey};
use windows::Win32::UI::Shell::{
    BHID_EnumItems, FOLDERID_AppsFolder, FOLDERID_Profile, IEnumShellItems, IShellItem, KF_FLAG_DEFAULT,
    SHGetKnownFolderItem, SHGetKnownFolderPath, SIGDN, SIGDN_NORMALDISPLAY, SIGDN_PARENTRELATIVEPARSING, ShellExecuteW,
};
use windows::Win32::UI::WindowsAndMessaging::GetMessageW;
use windows::Win32::UI::WindowsAndMessaging::{
    ASFW_ANY, AllowSetForegroundWindow, GetCursorPos, KillTimer, MSG, PM_NOREMOVE, PeekMessageW, SW_SHOWNORMAL,
    SetTimer, WM_HOTKEY, WM_TIMER, WM_USER,
};
use windows::core::{HSTRING, PCWSTR, w};

use super::probe;
use crate::hooks::{self, Pumped};
use crate::hotkeys::{self, Bindings, Held};
use crate::launch::{self, Entry, Target};

/// How often a held shortcut is looked at, in milliseconds.
const LOOK_MS: u32 = 15;

/// Takes the shortcuts, on a thread of their own for as long as this program
/// runs. Events next to the session's say when one goes down and up, and which
/// ones another program has.
pub fn bind_shortcuts(bindings: Bindings) {
    if bindings.is_empty() {
        return;
    }
    std::thread::spawn(move || {
        let mut msg = MSG::default();
        // SAFETY: hot keys and the timer belong to this thread, which has the
        // message queue they post to (made by the first PeekMessageW).
        unsafe {
            let _ = PeekMessageW(&mut msg, None, WM_USER, WM_USER, PM_NOREMOVE);
            for (i, (id, s)) in bindings.iter().enumerate() {
                let mods = HOT_KEY_MODIFIERS(s.mods | hotkeys::MOD_NOREPEAT);
                if RegisterHotKey(None, i as i32 + 1, mods, s.vk as u32).is_err() {
                    let text = format!("{} is used by another program", id.trim_start_matches("colleo-"));
                    app::print(&serde_json::json!({ "event": "shortcut_problem", "id": id, "text": text }));
                }
            }
            let down = |vk: u16| GetAsyncKeyState(vk as i32) < 0;
            let (mut held, mut timer) = (Held::default(), 0usize);
            loop {
                match hooks::pumped(GetMessageW(&mut msg, None, 0, 0).0) {
                    Pumped::Message => {}
                    _ => return,
                }
                let say = |id: &str, down: bool| {
                    app::print(&serde_json::json!({ "event": "shortcut", "id": id, "down": down }));
                };
                if msg.message == WM_HOTKEY {
                    let Some((id, s)) = msg.wParam.0.checked_sub(1).and_then(|i| bindings.get(i)) else {
                        continue;
                    };
                    if held.press(id, s) {
                        // The key press gives this program the right to bring a
                        // window forward: the interface needs it for its bar.
                        let _ = AllowSetForegroundWindow(ASFW_ANY);
                        say(id, true);
                        if timer == 0 {
                            timer = SetTimer(None, 0, LOOK_MS, None);
                        }
                    }
                } else if msg.message == WM_TIMER {
                    for id in held.released(&down) {
                        say(id, false);
                    }
                    if held.is_empty() && timer != 0 {
                        let _ = KillTimer(None, timer);
                        timer = 0;
                    }
                }
            }
        }
    });
}

/// `colleo-windows apps`.
pub fn running_apps() -> serde_json::Value {
    let front = probe::front().map_or(0, |(pid, _)| pid);
    crate::app::describe(&probe::running(), front, probe::interface())
}

/// The pointer, and the app in front with its name. Colleo's own windows are
/// no app: the interface says when one of them has the keyboard.
pub fn desktop() -> (Point, Option<TargetBinding>, Option<String>) {
    let mut p = POINT::default();
    // SAFETY: a valid out pointer.
    let _ = unsafe { GetCursorPos(&mut p) };
    let at = Point {
        x: p.x as f64,
        y: p.y as f64,
    };
    let Some((pid, _)) = probe::front().filter(|(pid, _)| *pid != probe::interface()) else {
        return (at, None, None);
    };
    let binding = probe::start_time(pid).map(|start_time| TargetBinding { pid, start_time });
    (at, binding, name(pid))
}

/// The name of a program, remembered: it is asked four times a second.
fn name(pid: u32) -> Option<String> {
    thread_local!(static SEEN: std::cell::RefCell<Option<(String, String)>> = const { std::cell::RefCell::new(None) });
    let image = probe::image_path(pid)?;
    SEEN.with_borrow_mut(|seen| {
        if seen.as_ref().is_none_or(|(i, _)| *i != image) {
            *seen = Some((image.clone(), crate::app::name_of(&image, &probe::described(&image))));
        }
        seen.as_ref().map(|(_, n)| n.clone())
    })
}

/// The lock screen and the consent prompt are desktops of their own, which
/// take no input from a phone.
pub fn locked() -> bool {
    // SAFETY: the handle is closed again; the buffer outlives the call.
    unsafe {
        let Ok(d) = OpenInputDesktop(DESKTOP_CONTROL_FLAGS(0), false, DESKTOP_READOBJECTS) else {
            return true;
        };
        let mut name = [0u16; 64];
        let got = GetUserObjectInformationW(
            windows::Win32::Foundation::HANDLE(d.0),
            UOI_NAME,
            Some(name.as_mut_ptr() as *mut _),
            size_of_val(&name) as u32,
            None,
        );
        let _ = CloseDesktop(d);
        let len = name.iter().position(|c| *c == 0).unwrap_or(name.len());
        got.is_err() || !String::from_utf16_lossy(&name[..len]).eq_ignore_ascii_case("default")
    }
}

fn words(item: &IShellItem, which: SIGDN) -> Option<String> {
    // SAFETY: the string is Windows' to free, after it was copied.
    unsafe {
        let s = item.GetDisplayName(which).ok()?;
        let out = s.to_string().ok();
        CoTaskMemFree(Some(s.0 as *const _));
        out
    }
}

/// The apps of the Start menu, desktop and Store ones alike.
fn menu() -> Vec<Entry> {
    // SAFETY: plain COM calls on this thread's apartment.
    unsafe {
        let all = SHGetKnownFolderItem::<IShellItem>(&FOLDERID_AppsFolder, KF_FLAG_DEFAULT, None)
            .and_then(|f| f.BindToHandler::<_, IEnumShellItems>(None, &BHID_EnumItems));
        let Ok(all) = all else {
            return Vec::new();
        };
        let mut out = Vec::new();
        loop {
            let mut item = [None];
            if all.Next(&mut item, None).is_err() {
                break;
            }
            let [Some(item)] = item else {
                break;
            };
            if let (Some(id), Some(name)) = (
                words(&item, SIGDN_PARENTRELATIVEPARSING),
                words(&item, SIGDN_NORMALDISPLAY),
            ) {
                out.push(Entry { id, name });
            }
        }
        out
    }
}

fn execute(what: &str) -> Result<(), String> {
    // SAFETY: strings outlive the call. "open" on a name the user's own menu,
    // home folder or browser has; no parameters, so nothing is parsed as one.
    let r = unsafe {
        ShellExecuteW(
            None,
            w!("open"),
            &HSTRING::from(what),
            PCWSTR::null(),
            PCWSTR::null(),
            SW_SHOWNORMAL,
        )
    };
    // More than 32 is success, says its documentation.
    if r.0 as isize > 32 {
        Ok(())
    } else {
        Err(format!("bad_command: Windows did not open it (error {})", r.0 as isize))
    }
}

pub fn open(name: &str) -> Result<(&'static str, Option<String>), String> {
    // SAFETY: the path is Windows' to free, after it was copied.
    let home = unsafe {
        let p = SHGetKnownFolderPath(&FOLDERID_Profile, KF_FLAG_DEFAULT, None).map_err(|_| "open_not_found")?;
        let home = p.to_string();
        CoTaskMemFree(Some(p.0 as *const _));
        std::path::PathBuf::from(home.map_err(|_| "open_not_found")?)
    };
    match launch::find(name, &menu(), &home).ok_or("open_not_found")? {
        Target::App(e) => {
            execute(&format!("shell:AppsFolder\\{}", e.id))?;
            Ok(("app", Some(e.name)))
        }
        Target::Folder(p) => {
            // `canonicalize` writes \\?\C:\..., which the shell does not open.
            let text = p.to_string_lossy();
            execute(text.strip_prefix(r"\\?\").unwrap_or(&text))?;
            Ok(("folder", None))
        }
        Target::Url(u) => execute(&u).map(|()| ("url", None)),
    }
}

/// [`locked`], asked at most three times a second: a phone sends sixty things.
pub fn locked_now_and_then() -> impl FnMut() -> bool {
    let (mut asked, mut is) = (None::<std::time::Instant>, false);
    move || {
        if asked.is_none_or(|t| t.elapsed() > Duration::from_millis(300)) {
            is = locked();
            asked = Some(std::time::Instant::now());
        }
        is
    }
}
