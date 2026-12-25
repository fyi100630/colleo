//! `colleo-windows app`: the Windows side of [`colleo_client_core::app`], and
//! `colleo-windows apps`: the running apps, for the interface's picker.

use colleo_client_core::app::{self, Hello, Parts};
use colleo_client_core::privacy::TargetBinding;

use crate::hotkeys::{Bindings, CALL, OPEN, STOP, Shortcut, TALK, WALKIE};
use crate::winlist;

pub const USAGE: &str = "usage: colleo-windows app [--talk ctrl+space] [--open ctrl+alt+space] [--call KEYS] [--walkie KEYS] [--stop KEYS] [--fake]";

#[derive(Debug, Default, PartialEq)]
pub struct AppArgs {
    pub bindings: Bindings,
    pub fake: bool,
}

pub fn parse_args(args: &[String]) -> Result<AppArgs, String> {
    let mut out = AppArgs::default();
    let mut it = args.iter();
    while let Some(flag) = it.next() {
        let id = match flag.as_str() {
            "--fake" => {
                out.fake = true;
                continue;
            }
            "--talk" => TALK,
            "--open" => OPEN,
            "--call" => CALL,
            "--walkie" => WALKIE,
            "--stop" => STOP,
            other => return Err(format!("unknown argument {other}\n{USAGE}")),
        };
        let text = it.next().ok_or(format!("{flag} needs a shortcut"))?;
        out.bindings.push((id, Shortcut::parse(text)?));
    }
    Ok(out)
}

/// The fixture frame and a recorder instead of this computer, for tests of an
/// interface.
fn fake(hello: &Hello) -> Result<Parts, String> {
    use colleo_client_core::{fakes, runner::FAKE_TARGET};
    let target = hello.private.as_ref().map(|_| FAKE_TARGET);
    Ok(Parts {
        backends: fakes::backends(target).0,
        target,
        monitor: Box::new(Vec::new),
        opener: None,
        desktop: None,
        takeover: true,
        hands: None,
        kept: None,
    })
}

pub fn main(args: &[String]) -> i32 {
    let args = match parse_args(args) {
        Ok(a) => a,
        Err(e) => {
            eprintln!("{e}");
            return 2;
        }
    };
    if args.fake {
        return app::main(crate::CLIENT_NAME, fake);
    }
    #[cfg(windows)]
    {
        if let Err(e) = crate::win::init() {
            eprintln!("{e}");
            return 1;
        }
        crate::win::shell::bind_shortcuts(args.bindings);
        app::main(crate::CLIENT_NAME, crate::win::app_parts)
    }
    #[cfg(not(windows))]
    {
        eprintln!("the real Windows backends run on Windows only; use --fake here");
        2
    }
}

/// A window of a running app, for the picker.
#[derive(Debug, Clone, PartialEq)]
pub struct Running {
    pub pid: u32,
    /// Full path of its program.
    pub image: String,
    /// What the program calls itself (its file description), "" without one.
    pub described: String,
}

/// The name people know: the program's own description, else its file name.
pub fn name_of(image: &str, described: &str) -> String {
    let described = described.trim();
    if !described.is_empty() && described.chars().count() <= 60 {
        return described.into();
    }
    let file = image.rsplit(['\\', '/']).next().unwrap_or(image);
    let stem = file.len() - if file.to_lowercase().ends_with(".exe") { 4 } else { 0 };
    file[..stem].into()
}

/// Colleo's own programs, wherever they are installed.
fn own(image: &str) -> bool {
    ["colleo", "colleo-windows", "colleo-app"]
        .iter()
        .any(|n| winlist::exe_matches(image, n))
}

/// The apps to pick from, each once; `front`: the process of the window in front.
/// `shell`: the interface's own process.
pub fn describe(windows: &[Running], front: u32, shell: u32) -> serde_json::Value {
    let mut apps: Vec<(String, u32)> = Vec::new();
    for w in windows {
        // What Private mode refuses is not offered.
        let refused = winlist::refused(&w.image);
        if w.pid != shell && !own(&w.image) && !refused && !apps.iter().any(|(_, pid)| *pid == w.pid) {
            apps.push((name_of(&w.image, &w.described), w.pid));
        }
    }
    apps.sort_by_key(|(n, _)| n.to_lowercase());
    apps.into_iter()
        .map(|(name, pid)| serde_json::json!({ "name": name, "pid": pid, "active": pid == front }))
        .collect()
}

/// The app the session shares: `pid:N` or a name, as the picker shows it or
/// as its program file is called. The topmost window wins.
pub fn pick(
    windows: &[Running],
    wanted: &str,
    start_time: &dyn Fn(u32) -> Option<u64>,
) -> Result<TargetBinding, String> {
    let found = match wanted.strip_prefix("pid:") {
        Some(pid) => {
            let pid: u32 = pid.parse().map_err(|_| format!("not a process: {wanted}"))?;
            windows.iter().find(|w| w.pid == pid)
        }
        None => windows.iter().find(|w| {
            winlist::exe_matches(&w.image, wanted)
                || name_of(&w.image, &w.described).to_lowercase() == wanted.trim().to_lowercase()
        }),
    };
    let w = found.ok_or("the app is not open, or has no window on the screen: open it first")?;
    if let Some(why) = winlist::refusal_of(&w.image) {
        return Err(why);
    }
    let start_time = start_time(w.pid).ok_or("the app has just closed")?;
    Ok(TargetBinding { pid: w.pid, start_time })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn w(pid: u32, image: &str, described: &str) -> Running {
        Running {
            pid,
            image: image.into(),
            described: described.into(),
        }
    }

    #[test]
    fn arguments_name_only_shortcuts() {
        let s = |v: &[&str]| parse_args(&v.iter().map(|x| x.to_string()).collect::<Vec<_>>());
        let a = s(&["--talk", "ctrl+space", "--open", "ctrl+alt+space"]).unwrap();
        assert_eq!(a.bindings.iter().map(|(id, _)| *id).collect::<Vec<_>>(), [TALK, OPEN]);
        assert!(s(&["--talk"]).is_err());
        assert!(
            s(&["--yes"]).is_err(),
            "consent is asked in the interface, never skipped"
        );
    }

    #[test]
    fn the_picker_shows_other_apps_by_their_best_name() {
        let all = [
            w(9, r"C:\Windows\notepad.exe", "Notepad"),
            w(8, r"C:\Program Files\Colleo\Colleo.exe", "Colleo"),
            w(7, r"C:\Apps\Tool.EXE", ""),
            w(9, r"C:\Windows\notepad.exe", "Notepad"),
            w(6, r"C:\x\WindowsTerminal.exe", "Windows Terminal Host"),
            w(5, r"C:\dev\electron.exe", "Electron"),
        ];
        assert_eq!(
            describe(&all, 9, 5),
            serde_json::json!([
                {"name": "Notepad", "pid": 9, "active": true},
                {"name": "Tool", "pid": 7, "active": false},
            ])
        );
    }

    #[test]
    fn an_app_is_found_by_process_program_or_shown_name() {
        let all = [
            w(9, r"C:\Windows\notepad.exe", "記事本"),
            w(6, r"C:\x\WindowsTerminal.exe", "Windows Terminal Host"),
        ];
        let start = |pid: u32| (pid != 4).then_some(u64::from(pid) * 10);
        let nine = TargetBinding { pid: 9, start_time: 90 };
        for name in ["pid:9", "notepad", "Notepad.exe", "記事本"] {
            assert_eq!(pick(&all, name, &start), Ok(nine), "{name}");
        }
        assert!(pick(&all, "pid:1", &start).is_err());
        assert!(pick(&all, "pid:6", &start).unwrap_err().contains("Windows Terminal"));
        assert!(pick(&all, "word", &start).unwrap_err().contains("open it first"));
    }
}
