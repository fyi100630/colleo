//! `colleo-linux app`: the Linux side of [`colleo_client_core::app`], and
//! `colleo-linux apps`: the running apps, for the interface's picker.

use colleo_client_core::app::{self, Hello, Parts};

use crate::hotkeys::{Bindings, CALL, OPEN, STOP, Shortcut, TALK, WALKIE};

pub const USAGE: &str = "usage: colleo-linux app [--talk ctrl+space] [--open super+shift+space] [--call KEYS] [--walkie KEYS] [--stop KEYS] [--now] [--fake]";

#[derive(Debug, Default, PartialEq)]
pub struct AppArgs {
    pub bindings: Bindings,
    /// Bind them before the first session, also where the desktop asks the user about it.
    pub now: bool,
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
            "--now" => {
                out.now = true;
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
    #[cfg(target_os = "linux")]
    {
        crate::linux::bind_shortcuts(args.bindings, args.now);
        app::main(crate::CLIENT_NAME, crate::linux::app_parts)
    }
    #[cfg(not(target_os = "linux"))]
    {
        eprintln!("the real Linux backends run on Linux only; use --fake here");
        2
    }
}

/// One running app: the name to show and pass back, and its process.
/// Parts of the desktop that are on the accessibility bus as apps are. Their
/// names in /proc end after 15 characters.
const DESKTOP: [&str; 6] = [
    "gnome-shell",
    "mutter-x11-fram", // the title bars of X11 apps
    "xdg-desktop-por",
    "gsd-",
    "ibus-",
    "gnome-control-center-", // asks about shortcuts; Settings itself has no "-" there
];

/// The apps to pick from; `active`: the processes whose window has the keyboard.
pub fn describe(candidates: Vec<crate::target::Candidate>, active: &[u32]) -> serde_json::Value {
    let me = std::process::id();
    let mut apps: Vec<(String, u32)> = Vec::new();
    for c in crate::target::merge(candidates) {
        // The longest name is the one people know ("Text Editor", not
        // "gnome-text-edit").
        let Some(name) = c.names.iter().max_by_key(|n| n.chars().count()) else {
            continue;
        };
        let desktop = |n: &String| DESKTOP.iter().any(|d| n.starts_with(d));
        let own = c.names.iter().any(|n| n.to_lowercase().contains("colleo"));
        if c.binding.pid != me && !own && !c.names.iter().any(desktop) {
            apps.push((name.clone(), c.binding.pid));
        }
    }
    apps.sort_by_key(|(n, _)| n.to_lowercase());
    apps.into_iter()
        .map(|(name, pid)| serde_json::json!({ "name": name, "pid": pid, "active": active.contains(&pid) }))
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn arguments_name_only_shortcuts() {
        let s = |v: &[&str]| parse_args(&v.iter().map(|x| x.to_string()).collect::<Vec<_>>());
        let a = s(&["--talk", "ctrl+space", "--now", "--open", "super+shift+space"]).unwrap();
        assert!(a.now && !a.fake);
        assert_eq!(a.bindings.iter().map(|(id, _)| *id).collect::<Vec<_>>(), [TALK, OPEN]);
        assert!(s(&["--talk"]).is_err());
        assert!(
            s(&["--yes"]).is_err(),
            "consent is asked in the interface, never skipped"
        );
    }

    #[test]
    fn the_picker_shows_other_apps_by_their_best_name() {
        use colleo_client_core::privacy::TargetBinding;
        let c = |pid, names: &[&str]| crate::target::Candidate {
            binding: TargetBinding { pid, start_time: 1 },
            names: names.iter().map(|n| n.to_string()).collect(),
        };
        let all = vec![
            c(9, &["gedit", "Text Editor"]),
            c(8, &["python3", "ai.colleo.app"]),
            c(7, &["Calculator"]),
            c(6, &["mutter-x11-fram", "mutter-x11-frames"]),
            c(5, &["xdg-desktop-por", "xdg-desktop-portal-gnome"]),
            c(
                4,
                &["gnome-control-c", "gnome-control-center-global-shortcuts-provider"],
            ),
            c(3, &["gnome-control-c", "gnome-control-center"]),
        ];
        let v = describe(all, &[5, 9]);
        assert_eq!(
            v,
            serde_json::json!([
                {"name": "Calculator", "pid": 7, "active": false},
                {"name": "gnome-control-center", "pid": 3, "active": false},
                {"name": "Text Editor", "pid": 9, "active": true}
            ])
        );
    }
}
