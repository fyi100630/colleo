//! Apps left open on Colleo's own screen that run only once (Discord, Slack):
//! as long as one is there, the user can not open it on their desktop. The
//! interface asks them when a task is over, and only their yes closes it.

use std::time::{Duration, Instant};

use rustix::process::{Pid, Signal, kill_process};
use serde_json::{Value, json};

use crate::launch::{self, Entry};
use crate::own::Place;
use crate::x11::X11;

/// How long an app may take to end when it is told to.
const ENDS: Duration = Duration::from_secs(8);

#[derive(Debug, Clone, PartialEq)]
struct App {
    name: String,
    pid: u32,
}

/// One process that is connected to that screen.
struct Process {
    pid: u32,
    names: Vec<String>,
    told: String,
    /// It started helpers as Chromium does.
    helpers: bool,
}

/// Which of these run only once. One program can have several entries (LibreOffice):
/// the shortest name is that of the whole.
fn once(there: &[Process], menu: &[Entry]) -> Vec<App> {
    let mut out = Vec::new();
    for p in there.iter().filter(|p| !launch::is_helper(&p.told)) {
        let is = |e: &&Entry| !e.browser && launch::runs_it(e, &p.names) && (p.helpers || launch::known_for_it(e));
        let names = menu.iter().filter(is).filter_map(|e| e.names.first());
        if let Some(name) = names.min_by_key(|n| n.chars().count()) {
            out.push(App {
                name: name.clone(),
                pid: p.pid,
            });
        }
    }
    out
}

fn told(pid: u32) -> String {
    let told = std::fs::read(format!("/proc/{pid}/cmdline")).unwrap_or_default();
    String::from_utf8_lossy(&told).into_owned()
}

fn stat(pid: u32) -> Option<String> {
    std::fs::read_to_string(format!("/proc/{pid}/stat")).ok()
}

fn parent(pid: u32) -> Option<u32> {
    // The name before it can have spaces and brackets.
    let stat = stat(pid)?;
    stat.rsplit_once(')')?.1.split_whitespace().nth(1)?.parse().ok()
}

/// When the process started, as long as it runs: one that ended can wait for its parent to notice.
fn running(pid: u32) -> Option<u64> {
    let stat = stat(pid)?;
    let ended = stat.rsplit_once(')')?.1.trim_start().starts_with(['Z', 'X']);
    crate::proc::start_time_from_stat(&stat).filter(|_| !ended)
}

fn processes(there: Vec<u32>) -> Vec<Process> {
    let all = std::fs::read_dir("/proc").into_iter().flatten().flatten();
    let all: Vec<u32> = all.filter_map(|p| p.file_name().to_str()?.parse().ok()).collect();
    let helpers = all.iter().filter(|p| launch::is_helper(&told(**p)));
    let with: Vec<u32> = helpers.filter_map(|p| parent(*p)).collect();
    there
        .into_iter()
        .map(|pid| Process {
            pid,
            names: crate::proc::names(pid),
            told: told(pid),
            helpers: with.contains(&pid),
        })
        .collect()
}

/// What is left there; with `close`, how it went with those.
pub fn answer(place: &Place, close: &[u32]) -> Value {
    // None when the screen is gone, and the apps with it.
    let there = X11::at(place).and_then(|x| x.clients()).unwrap_or_default();
    let apps = once(&processes(there), &launch::menu());
    if close.is_empty() {
        let apps: Vec<_> = apps.iter().map(|a| json!({ "name": a.name, "pid": a.pid })).collect();
        return json!({ "event": "kept", "apps": apps });
    }
    // Looked up again: only what still is such an app there is told to end.
    let apps: Vec<App> = apps.into_iter().filter(|a| close.contains(&a.pid)).collect();
    end(&apps, ENDS)
}

fn end(apps: &[App], wait: Duration) -> Value {
    let since: Vec<_> = apps.iter().map(|a| (a, running(a.pid))).collect();
    let goes_on = |(a, start): &(&App, Option<u64>)| start.is_some() && running(a.pid) == *start;
    for a in apps {
        if let Some(pid) = i32::try_from(a.pid).ok().and_then(Pid::from_raw) {
            let _ = kill_process(pid, Signal::TERM); // it ends as when the session does
        }
    }
    let until = Instant::now() + wait;
    while since.iter().any(goes_on) && Instant::now() < until {
        std::thread::sleep(Duration::from_millis(50));
    }
    let (left, closed): (Vec<_>, Vec<_>) = since.into_iter().partition(goes_on);
    let names = |of: Vec<(&App, _)>| of.into_iter().map(|(a, _)| a.name.clone()).collect::<Vec<_>>();
    json!({ "event": "gave_back", "closed": names(closed), "left": names(left) })
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::process::{Child, Command};

    fn entry(file: &str, name: &str, exec: &str) -> Entry {
        let text = format!("[Desktop Entry]\nType=Application\nName={name}\nExec={exec}\n");
        launch::parse_entry(std::path::Path::new(file), &text).unwrap()
    }

    fn process(pid: u32, name: &str, told: &str, helpers: bool) -> Process {
        Process {
            pid,
            names: vec![name.into()],
            told: told.into(),
            helpers,
        }
    }

    #[test]
    fn only_apps_that_run_once_are_given_back() {
        let menu = [
            entry(
                "/a/discord-canary.desktop",
                "Discord Canary",
                "/usr/share/discord-canary/DiscordCanary",
            ),
            entry("/a/org.gnome.Calculator.desktop", "Calculator", "gnome-calculator"),
            entry(
                "/a/libreoffice-writer.desktop",
                "LibreOffice Writer",
                "libreoffice --writer",
            ),
            entry("/a/libreoffice-startcenter.desktop", "LibreOffice", "libreoffice"),
        ];
        let there = [
            process(1, "DiscordCanary", "DiscordCanary", true),
            process(2, "DiscordCanary", "DiscordCanary --type=zygote", true),
            process(3, "gnome-calculator", "gnome-calculator", false),
            process(4, "soffice.bin", "soffice.bin --writer", false),
        ];
        let app = |name: &str, pid| App { name: name.into(), pid };
        assert_eq!(once(&there, &menu), [app("Discord Canary", 1), app("LibreOffice", 4)]);
    }

    fn sleeper() -> Child {
        Command::new("sleep").arg("30").spawn().unwrap()
    }

    #[test]
    fn it_waits_for_the_end_and_says_what_goes_on() {
        let (chat, other) = (sleeper(), sleeper());
        assert_eq!(parent(chat.id()), Some(std::process::id()));
        let app = App {
            name: "Chat".into(),
            pid: chat.id(),
        };
        let said = end(std::slice::from_ref(&app), Duration::from_secs(5));
        assert_eq!(said, json!({ "event": "gave_back", "closed": ["Chat"], "left": [] }));
        assert!(running(app.pid).is_none() && running(other.id()).is_some());
        let mut deaf = Command::new("sh")
            .args(["-c", "trap '' TERM; echo; sleep 30 & wait; wait"])
            .stdout(std::process::Stdio::piped())
            .spawn()
            .unwrap();
        let mut ready = [0];
        std::io::Read::read_exact(deaf.stdout.as_mut().unwrap(), &mut ready).unwrap();
        let app = App {
            name: "Deaf".into(),
            pid: deaf.id(),
        };
        let said = end(&[app], Duration::from_millis(200));
        assert_eq!(said, json!({ "event": "gave_back", "closed": [], "left": ["Deaf"] }));
        for mut child in [chat, other, deaf] {
            let _ = (child.kill(), child.wait());
        }
    }

    #[test]
    fn only_what_is_on_that_screen_counts() {
        let Ok(place) = crate::own::screen(false) else {
            return; // no Xvfb here
        };
        let x = X11::at(&place).unwrap();
        let mut users = sleeper();
        let there = x.clients().unwrap();
        assert!(there.contains(&std::process::id()) && !there.contains(&users.id()));
        // Nor is it ended, whoever asks.
        let said = answer(&place, &[users.id()]);
        assert_eq!(said, json!({ "event": "gave_back", "closed": [], "left": [] }));
        assert!(running(users.id()).is_some());
        let _ = (users.kill(), users.wait());
    }
}
