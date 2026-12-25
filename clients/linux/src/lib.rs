//! Colleo client for Linux.
//!
//! The session, protocol, safety and privacy rules come from
//! `colleo-client-core`. This crate adds the Linux backends:
//!
//! - X11 ([`x11`]): full screen from the root window (the default); Private
//!   mode pastes only the bound process's own window pixmaps (Composite,
//!   `_NET_WM_PID` plus the /proc start time) onto a black frame, and fails
//!   closed: a window shows only after the Damage extension reports the app
//!   drew into it. Drive-mode input with XTest. Esc twice from XInput2 raw events.
//! - Wayland ([`portal_dbus`]): the ScreenCast portal (monitor source for full
//!   screen, window source for Private mode) with frames from PipeWire
//!   (`pipewire` feature); drive-mode input through the RemoteDesktop portal;
//!   the GlobalShortcuts portal binds a stop shortcut that stops everything.
//! - Accessibility on both ([`atspi`], [`ax`], [`atspi_dbus`]): AT-SPI over
//!   D-Bus, only the target's own connections (pid plus start time), checked
//!   again for every bus name met while walking. Background mode acts through
//!   Action, EditableText and Component.GrabFocus, never the pointer. Password
//!   text is never read. Full-screen sessions do not touch AT-SPI at all.
//!
//! `platform: "linux"` in session.create comes from the client name (core
//! `platform_of`). User input reaches the session through the core runner's
//! `RunHooks.user_events`; acting modes are refused without a working stop
//! monitor.
//!
//! Everything OS-specific is behind `cfg(target_os = "linux")`; the rules
//! (pixels, ownership, paint tracking, the AT-SPI walk, key maps, event
//! mapping, portal parsing) are pure and tested on any OS.

pub mod app;
pub mod atspi;
pub mod ax;
pub mod both;
pub mod display;
pub mod hotkeys;
pub mod input;
pub mod keysyms;
pub mod launch;
pub mod monitor;
pub mod pixels;
pub mod portal;
pub mod proc;
pub mod remembered;
pub mod secure;
pub mod target;
pub mod typing;
pub mod windows;

#[cfg(target_os = "linux")]
pub mod atspi_dbus;
#[cfg(target_os = "linux")]
mod kept;
#[cfg(target_os = "linux")]
mod keyring;
#[cfg(target_os = "linux")]
pub mod own;
#[cfg(target_os = "linux")]
mod own_windows;
#[cfg(target_os = "linux")]
pub mod portal_dbus;
#[cfg(all(target_os = "linux", feature = "pipewire"))]
pub mod pw;
#[cfg(target_os = "linux")]
pub mod x11;
#[cfg(target_os = "linux")]
mod xclip;

use colleo_client_core::backend::Backends;
use colleo_client_core::consent::Gate;
use colleo_client_core::fakes;
use colleo_client_core::privacy::TargetBinding;
use colleo_client_core::protocol::Mode;
use colleo_client_core::runner::{self, Args, FAKE_TARGET, RunHooks};
use colleo_client_core::session::UserMonitor;

use crate::monitor::ChannelMonitor;

pub const CLIENT_NAME: &str = concat!(
    "colleo-linux/",
    env!("CARGO_PKG_VERSION_MAJOR"),
    ".",
    env!("CARGO_PKG_VERSION_MINOR")
);

/// Shown before the first frame: what is shared, with whom, and how to stop.
pub fn disclosure(a: &Args) -> String {
    let what = match &a.private {
        Some(name) => format!("only the windows of {name} (Private mode)"),
        None => "your full screen (display 1)".into(),
    };
    format!(
        "Colleo is sharing {what} with the brain at {} until this run ends. \
         Press Esc twice to stop everything (on Wayland: the stop shortcut you confirm).",
        a.brain
    )
}

/// The real backends for one run, with the app instance `--private` resolved
/// to and the user-input monitor (None when none could start).
pub struct Real {
    pub hands: colleo_client_core::session::LendHands,
    pub backends: Backends,
    pub target: Option<TargetBinding>,
    pub monitor: Option<ChannelMonitor>,
    /// Why no monitor started; folded into the "needs a way to stop" refusal
    /// so a portal error (for example "An app id is required") is visible.
    pub monitor_error: Option<String>,
    /// The pointer can be lent to a Background task (`Hello::takeover`).
    pub lent: bool,
}

/// Acting modes need a way for the user to stop the agent.
pub fn require_monitor(mode: Mode, monitor: Option<ChannelMonitor>) -> Result<ChannelMonitor, String> {
    match monitor {
        Some(m) => Ok(m),
        None if mode.posts_nothing() => Ok(ChannelMonitor::idle()),
        None => Err(format!(
            "{} mode needs a way to stop the agent (Esc twice on X11, a bound stop shortcut on Wayland), and none is available",
            mode.as_str()
        )),
    }
}

/// The refusal with why the stop monitor did not start (public #906): the
/// portal's own words, such as "An app id is required", instead of only
/// "none is available".
pub fn with_cause(why: String, cause: Option<String>) -> String {
    match cause {
        Some(c) => format!("{why}: {c}"),
        None => why,
    }
}

/// The Linux client's own flag, after the shared ones in `--help`.
pub const MAX_WIDTH_USAGE: &str = "       [--max-width N]  scale screenshots down to at most N px wide (default 1920; \
     1280 helps a slow model on this computer, public #1225)";

/// Smallest and largest `--max-width`.
pub const MAX_WIDTH_RANGE: std::ops::RangeInclusive<u32> = 320..=7680;

/// Take `--max-width N` out of the arguments (the shared parser does not know
/// it): the rest, and the width when given.
pub fn take_max_width(args: Vec<String>) -> Result<(Vec<String>, Option<u32>), String> {
    let mut rest = Vec::with_capacity(args.len());
    let mut width = None;
    let mut it = args.into_iter();
    while let Some(arg) = it.next() {
        if arg != "--max-width" {
            rest.push(arg);
            continue;
        }
        let value = it.next().ok_or("--max-width needs a value")?;
        let w: u32 = value
            .parse()
            .ok()
            .filter(|w| MAX_WIDTH_RANGE.contains(w))
            .ok_or_else(|| {
                format!(
                    "--max-width must be a number from {} to {}",
                    MAX_WIDTH_RANGE.start(),
                    MAX_WIDTH_RANGE.end()
                )
            })?;
        width = Some(w);
    }
    Ok((rest, width))
}

/// Run against the brain with the real Linux backends.
pub fn run_real(a: &Args, output: impl FnMut(String)) -> Result<(), String> {
    let real = real_backends(a.mode, a.private.as_deref())?;
    let monitor = require_monitor(a.mode, real.monitor).map_err(|why| with_cause(why, real.monitor_error))?;
    let hooks = RunHooks {
        // Unused without --private (full screen binds nothing).
        target: real.target.unwrap_or(FAKE_TARGET),
        user_events: user_monitor(monitor),
        // What is shared, printed once the user said yes.
        consent: Some(Gate::terminal(a.yes).sharing(disclosure(a))),
        owner_token: None,
    };
    runner::run_with_output(CLIENT_NAME, a, real.backends, hooks, output)
}

/// The core's `UserMonitor`: the session polls it between brain messages and
/// before every command.
pub fn user_monitor(mut monitor: ChannelMonitor) -> UserMonitor {
    Box::new(move || monitor.drain())
}

/// The binary: `--fake` runs the fake backends on any OS; otherwise the real
/// Linux backends (Linux only).
pub fn main() -> i32 {
    let args: Vec<String> = std::env::args().skip(1).collect();
    match args.first().map(String::as_str) {
        Some("app") => return app::main(&args[1..]),
        #[cfg(target_os = "linux")]
        Some("apps") => {
            let (apps, active) = linux::running_apps();
            println!("{}", app::describe(apps, &active));
            return 0;
        }
        _ => {}
    }
    let (args, max_width) = match take_max_width(args) {
        Ok(split) => split,
        Err(e) => {
            eprintln!("{e}");
            return 2;
        }
    };
    if let Some(width) = max_width {
        pixels::set_frame_width(width);
    }
    let a = match runner::parse_args(&args) {
        Ok(a) => a,
        Err(e) => {
            eprintln!("{e}");
            if e.starts_with("usage:") || e.contains("\nusage:") {
                eprintln!("{MAX_WIDTH_USAGE}");
            }
            return 2;
        }
    };
    let print = |line: String| println!("{line}");
    // A run without --text only checks the connection: it builds no screen
    // backend at all (on Wayland that would open the screen-share dialog and
    // a PipeWire stream), so the fake ones stand in and no frame is sent.
    let result = if a.fake || a.text.is_none() {
        let backends = fakes::backends(a.private.as_ref().map(|_| FAKE_TARGET)).0;
        runner::run_with_output(CLIENT_NAME, &a, backends, RunHooks::fake(), print)
    } else {
        run_real(&a, print)
    };
    runner::exit_code(result)
}

/// The Linux backends for this session.
pub fn real_backends(mode: Mode, private: Option<&str>) -> Result<Real, String> {
    #[cfg(target_os = "linux")]
    {
        linux::build(mode, private, None, false, false)
    }
    #[cfg(not(target_os = "linux"))]
    {
        let _ = (mode, private);
        Err("the real Linux backends run on Linux only; use --fake here".into())
    }
}

#[cfg(target_os = "linux")]
mod linux {
    use super::*;
    use colleo_client_core::app::print;
    use colleo_client_core::backend::{Accessibility, AxAction, Capture, Input};
    use colleo_client_core::privacy::{AxNode, ProcessProbe};
    use colleo_client_core::protocol::AxElement;

    use colleo_client_core::hands::HandsBackend;
    use colleo_client_core::session::LendHands;
    use std::time::{Duration, Instant};

    use crate::atspi::Layout;
    use crate::display::{self, DisplayServer};
    use crate::input::SystemInput;
    use crate::proc::ProcProbe;
    use crate::target::{self, Candidate};

    /// How long `--private NAME` waits for the app to register on the AT-SPI
    /// bus after `DbusSource::connect` turned accessibility on, and how often
    /// it looks (see [`target::resolve_waiting`]).
    const REGISTER_WAIT: std::time::Duration = std::time::Duration::from_secs(5);
    const REGISTER_POLL: std::time::Duration = std::time::Duration::from_millis(250);

    fn atspi_candidates(src: &mut atspi_dbus::DbusSource, probe: &ProcProbe) -> Vec<Candidate> {
        src.app_names()
            .into_iter()
            .filter_map(|(pid, name)| {
                let start_time = probe.start_time(pid)?;
                let mut names = crate::proc::names(pid);
                names.push(name);
                Some(Candidate {
                    binding: TargetBinding { pid, start_time },
                    names,
                })
            })
            .collect()
    }

    /// The candidates, each also by what the menu calls it.
    fn as_in_the_menu(mut list: Vec<Candidate>, menu: &[crate::launch::Entry]) -> Vec<Candidate> {
        for c in &mut list {
            c.names.extend(crate::launch::menu_names(&c.names, menu));
        }
        list
    }

    /// Every running app this desktop lets us see, windows and accessibility,
    /// and the processes that say their window is the active one.
    pub fn running_apps() -> (Vec<Candidate>, Vec<u32>) {
        let mut out = match display::detect(&|k| std::env::var(k).ok()) {
            DisplayServer::X11 => x11::X11::connect()
                .map(|x| x.candidates(&ProcProbe))
                .unwrap_or_default(),
            _ => Vec::new(),
        };
        let mut active = Vec::new();
        if let Ok(mut src) = atspi_dbus::DbusSource::connect() {
            use crate::atspi::Source;
            out.extend(atspi_candidates(&mut src, &ProcProbe));
            let in_front = crate::secure::of(&mut src, crate::secure::ACTIVE).unwrap_or_default();
            active.extend(in_front.iter().filter_map(|a| src.pid(&a.bus)));
        }
        (out, active)
    }

    /// What the shortcuts say, as JSON lines next to the session's.
    fn pressed() -> crate::hotkeys::Pressed {
        std::sync::Arc::new(|id: &str, down: bool| {
            if down && id == crate::hotkeys::STOP {
                // Before anything else hears of it: the interface may be the one that hangs.
                if let Some(asked) = &*RUNNING.lock().unwrap_or_else(|e| e.into_inner()) {
                    asked.store(true, std::sync::atomic::Ordering::Relaxed);
                }
            }
            print(&serde_json::json!({ "event": "shortcut", "id": id, "down": down }));
        })
    }

    /// The stop flag of the session that runs now (`ChannelMonitor::asked`).
    static RUNNING: std::sync::Mutex<Option<std::sync::Arc<std::sync::atomic::AtomicBool>>> =
        std::sync::Mutex::new(None);

    /// X11: grab them now. Wayland: one portal session has them and the stop
    /// shortcut, so the desktop asks about all of them once: `now`, or when
    /// the first session starts.
    pub fn bind_shortcuts(bindings: crate::hotkeys::Bindings, now: bool) {
        if display::detect(&|k| std::env::var(k).ok()) == DisplayServer::X11 {
            for problem in x11::grab_shortcuts(bindings, pressed()) {
                print(&serde_json::json!({ "event": "shortcut_problem", "text": problem }));
            }
        } else {
            let _ = BINDINGS.set(bindings);
            if now {
                std::thread::spawn(|| {
                    // Refused or closed: the next session asks again and says so.
                    let _ = keep_shortcuts(None);
                });
            }
        }
    }

    static BINDINGS: std::sync::OnceLock<crate::hotkeys::Bindings> = std::sync::OnceLock::new();

    /// The interface shows this sentence (`colleo_app.py`, SHARING_RESTARTED).
    const SHARING_RESTARTED: &str = "Your desktop's sharing service restarted, so Colleo stopped. Ask again to go on.";

    type Stops = std::sync::mpsc::Sender<crate::monitor::Signal>;
    /// Who hears the stop shortcut: the session that runs now. The outer
    /// `Option` says whether the portal session with the shortcuts lives.
    static STOPS: std::sync::Mutex<Option<Option<Stops>>> = std::sync::Mutex::new(None);
    /// Held while the desktop asks, so a session waits for the answer to the first question.
    static ASKING: std::sync::Mutex<()> = std::sync::Mutex::new(());

    /// Wayland: have the shortcuts bound, and let `to` hear the stop one. They
    /// stay bound between sessions, as they do on X11.
    fn keep_shortcuts(to: Option<Stops>) -> Result<(), String> {
        let stops = || STOPS.lock().unwrap_or_else(|e| e.into_inner());
        let _one = ASKING.lock().unwrap_or_else(|e| e.into_inner());
        if let Some(heard) = &mut *stops() {
            *heard = to;
            return Ok(());
        }
        let (tx, rx) = std::sync::mpsc::channel();
        let bound = portal_dbus::start_shortcuts(tx, BINDINGS.get().cloned().unwrap_or_default(), pressed())?;
        print(&serde_json::json!({ "event": "shortcuts", "keys": bound }));
        *stops() = Some(to);
        std::thread::spawn(move || {
            for signal in rx {
                let heard = match &*stops() {
                    Some(Some(to)) => to.send(signal).is_ok(),
                    _ => false,
                };
                if !heard {
                    // No session: the interface still has its own things to stop.
                    pressed()(crate::hotkeys::STOP, true);
                }
            }
            // The portal session is gone, so nothing can stop the agent: the
            // session hears that as a stop (`ChannelMonitor::drain`).
            *stops() = None;
            if BINDINGS.get().is_some() {
                // The interface starts this program again, which binds them anew. First the session lets go.
                std::thread::sleep(Duration::from_secs(1));
                eprintln!("{SHARING_RESTARTED}");
                std::process::exit(3);
            }
        });
        Ok(())
    }

    /// The OS side of one app session.
    pub fn app_parts(hello: &colleo_client_core::app::Hello) -> Result<colleo_client_core::app::Parts, String> {
        if hello.own_screen {
            return own_parts(hello);
        }
        let mut real = build(
            hello.mode,
            hello.private.as_deref(),
            hello.private_name.as_deref(),
            hello.takeover,
            hello.hands,
        )?;
        let on_x11 = display::detect(&|k| std::env::var(k).ok()) == DisplayServer::X11;
        if on_x11
            && hello.private.is_none()
            && let Ok(src) = atspi_dbus::DbusSource::connect()
        {
            // The whole screen is shared: the app in front can be asked about its controls.
            let places = x11::X11::connect()?;
            real.backends.ax = ax_backend(
                Some(src),
                Some(Box::new(move |pid, _| Some(Layout::screen(places.placed(pid))))),
            );
        }
        let monitor = match real.monitor {
            // The app bound a system shortcut that stops the agent.
            None if hello.stop_key => ChannelMonitor::idle(),
            m => require_monitor(hello.mode, m).map_err(|why| with_cause(why, real.monitor_error))?,
        };
        let desktop: Option<colleo_client_core::session::Desktop> = if on_x11 {
            let x = x11::X11::connect()?;
            Some(Box::new(move || {
                let (px, py) = x.pointer().unwrap_or_default();
                let at = colleo_client_core::protocol::Point {
                    x: px as f64,
                    y: py as f64,
                };
                let (binding, name) = x.active(&ProcProbe);
                (at, binding, name)
            }))
        } else {
            None
        };
        Ok(colleo_client_core::app::Parts {
            kept: None,
            backends: real.backends,
            target: real.target,
            monitor: user_monitor(monitor),
            opener: Some(Box::new(crate::launch::open)),
            desktop,
            // X11: touching the mouse takes it back. Wayland shows no program the
            // user's own input, so there the stop shortcut does, as in Drive.
            takeover: real.lent,
            hands: Some(real.hands),
        })
    }

    /// Background on Colleo's own screen (`own`). The way to stop it stays on
    /// the user's desktop; nothing of that desktop is seen or touched.
    fn own_parts(hello: &colleo_client_core::app::Hello) -> Result<colleo_client_core::app::Parts, String> {
        let (monitor, tx) = ChannelMonitor::new();
        *RUNNING.lock().unwrap_or_else(|e| e.into_inner()) = Some(monitor.asked.clone());
        let stop = match display::detect(&|k| std::env::var(k).ok()) {
            DisplayServer::X11 => x11::start_monitor(tx),
            DisplayServer::Wayland => keep_shortcuts(Some(tx)),
            DisplayServer::None => Err("no graphical session".into()),
        };
        let monitor = match stop {
            Err(_) if hello.stop_key => ChannelMonitor::idle(),
            Err(why) => return Err(with_cause(require_monitor(hello.mode, None).unwrap_err(), Some(why))),
            Ok(()) => monitor,
        };
        // The first question of the desktop is over; this is the other one.
        let theirs = their_screen().inspect_err(|why| print(&serde_json::json!({ "event": "log", "text": why })));
        let place = crate::own::screen(hello.own_keyring)?;
        let kept_at = place.clone();
        let there = || x11::X11::at(&place);
        let open = there()?;
        let side = both::Side::new(move || open.front_window().is_some());
        let layout = |x: x11::X11, by: f64| -> ax::Places {
            Box::new(move |pid, _| {
                let mut all = x.placed(pid);
                for p in &mut all {
                    p.rect[0] += by as i32;
                }
                Some(Layout::screen(all))
            })
        };
        let mut own = x11::X11Capture::new(there()?, None)?;
        own.own = true;
        own.mask = Some(crate::secure::over(
            atspi_dbus::DbusSource::at(&place.bus)?,
            Some(layout(there()?, 0.0)),
        ));
        let first = crate::secure::over(atspi_dbus::DbusSource::at(&place.bus)?, None);
        let mut input = SystemInput::new(x11::XTestInput::new(there()?)?);
        input.theirs = true; // no user holds a key there, and the input method on their desktop goes on
        let (front, looks) = (there()?, side.clone());
        Ok(colleo_client_core::app::Parts {
            backends: Backends {
                ax: ax_backend(
                    Some(atspi_dbus::DbusSource::at(&place.bus)?),
                    Some(layout(there()?, both::OWN)),
                ),
                input: Box::new(both::OwnInput {
                    input,
                    side: side.clone(),
                }),
                probe: Box::new(ProcProbe),
                capture: Box::new(both::Both::new(
                    Box::new(own),
                    theirs.ok(),
                    side.clone(),
                    Box::new(|why| print(&serde_json::json!({ "event": "capture", "problem": why }))),
                )),
            },
            target: None,
            opener: Some(own_opener(place.clone(), there()?, side, first, monitor.asked.clone())),
            monitor: user_monitor(monitor),
            desktop: Some(Box::new(move || {
                let mut at = colleo_client_core::protocol::Point { x: 0.0, y: 0.0 };
                if !looks.own.get() {
                    return (at, None, None); // which app the user is in is not this session's to say
                }
                let (px, py) = front.pointer().unwrap_or_default();
                (at.x, at.y) = (f64::from(px) + both::OWN, f64::from(py));
                let (binding, name) = front.active(&ProcProbe);
                (at, binding, name)
            })),
            takeover: false,
            hands: None,
            kept: Some(Box::new(move |close| {
                let place = kept_at.clone();
                // Closing takes seconds, and the session goes on meanwhile.
                std::thread::spawn(move || print(&crate::kept::answer(&place, &close)));
            })),
        })
    }

    /// How long an app may take to show its window, and to paint it.
    const OPENS: Duration = Duration::from_secs(12);
    const AGAIN: Duration = Duration::from_secs(90);
    const PAINTS: Duration = Duration::from_millis(500);

    /// `open` on Colleo's own screen: it is over when the window is there, as
    /// what the model does next is meant for it.
    fn own_opener(
        place: crate::own::Place,
        x: x11::X11,
        side: both::Side,
        first: crate::secure::Mask,
        stop: std::sync::Arc<std::sync::atomic::AtomicBool>,
    ) -> colleo_client_core::session::Opener {
        // Beside what else Colleo keeps, for its owner only.
        let folder = colleo_client_core::consent::default_path();
        let folder = folder.map(|p| p.with_file_name("own-screen")).unwrap_or_default();
        let mut failed: Option<(String, Instant)> = None;
        Box::new(move |name| {
            let users = name.trim().eq_ignore_ascii_case(both::USERS);
            side.look.set(users);
            if users {
                return Ok(("screen", None));
            }
            let list = crate::launch::menu();
            let there = crate::launch::app(name).and_then(|app| {
                let is = |names: &[String]| crate::launch::menu_names(names, &list) == app.names;
                let all = x.named_windows();
                all.into_iter().rev().find(|(_, names)| is(names)).map(|(w, _)| w)
            });
            if let Some(w) = there {
                x.activate(w)?;
                std::thread::sleep(PAINTS);
                return Ok(("app", None));
            }
            // The same once more would only take the same time.
            let again = |(n, at): &(String, Instant)| n == name && at.elapsed() < AGAIN;
            if failed.as_ref().is_some_and(again) {
                return Err(both::TRIED.into());
            }
            let before: Vec<_> = x.named_windows().into_iter().map(|(w, _)| w).collect();
            let opened = crate::launch::open_there(name, &|command| place.dress(command), &folder)?;
            let start = Instant::now();
            loop {
                if x.front_window().is_some_and(|w| !before.contains(&w)) {
                    break;
                }
                if stop.load(std::sync::atomic::Ordering::Relaxed) {
                    return Err("bad_command: stopped".into());
                }
                if start.elapsed() > OPENS {
                    failed = Some((name.to_string(), Instant::now()));
                    return Err(both::NO_WINDOW.into());
                }
                std::thread::sleep(Duration::from_millis(50));
            }
            std::thread::sleep(PAINTS);
            // A new app is slow to say the first time where its password fields are,
            // and until then there is no picture of it.
            let pid = x.front().unwrap_or(crate::secure::ACTIVE);
            while start.elapsed() < OPENS && first.fields(pid, [0.0; 2]).is_err() {}
            Ok(opened)
        })
    }

    /// The user's whole screen, only to look at.
    fn their_screen() -> Result<Box<dyn Capture>, String> {
        if display::detect(&|k| std::env::var(k).ok()) == DisplayServer::X11 {
            let seen = x11::X11::connect()?;
            let mut capture = x11::X11Capture::new(x11::X11::connect()?, None)?;
            capture.mask = Some(watched(Some(Box::new(move |pid, _| {
                Some(Layout::screen(seen.placed(pid)))
            }))));
            return Ok(Box::new(capture));
        }
        let remembered = crate::remembered::Remembered::choice(None, false);
        let mut session = portal_dbus::Portal::connect()?.start(false, false, &remembered)?;
        let frames = frame_source(session.fd.take().ok_or("no PipeWire remote")?, &session.stream)?;
        let mask = Some(watched(streamed()));
        Ok(Box::new(portal_dbus::PortalCapture::new(
            std::rc::Rc::new(session),
            frames,
            None,
            mask,
        )))
    }

    /// Every frame is checked for password fields, so without the bus there is none to send.
    fn watched(places: Option<ax::Places>) -> crate::secure::Mask {
        match atspi_dbus::DbusSource::connect() {
            Ok(src) => crate::secure::over(src, places),
            Err(_) => crate::secure::Mask::new(|_, _, _| Err(crate::secure::NO_BUS.into())),
        }
    }

    /// Whether the active window belongs to `app`, by what the apps say.
    fn in_front(src: &mut atspi_dbus::DbusSource, app: TargetBinding) -> bool {
        use crate::atspi::Source;
        let active = crate::secure::of(src, crate::secure::ACTIVE).unwrap_or_default();
        active.iter().any(|a| src.pid(&a.bus) == Some(app.pid))
    }

    fn hands_with<P: input::Post + 'static>(mut input: SystemInput<P>) -> HandsBackend {
        input.theirs = true;
        let (mut asked, mut locked) = (None::<Instant>, false);
        let mut method = crate::typing::InputMethod::default();
        HandsBackend {
            input: Box::new(input),
            locked: Box::new(move || {
                // A phone sends sixty things a second.
                if asked.is_none_or(|t| t.elapsed() > Duration::from_millis(300)) {
                    locked = screen_locked();
                    asked = Some(Instant::now());
                }
                locked
            }),
            plain: Box::new(move |on| method.rest(on)),
        }
    }

    /// The lock screen takes no input from a phone. What the login manager says.
    fn screen_locked() -> bool {
        let ask = || -> zbus::Result<bool> {
            let conn = zbus::blocking::connection::Builder::system()?
                .method_timeout(Duration::from_millis(500))
                .build()?;
            zbus::blocking::Proxy::new(
                &conn,
                "org.freedesktop.login1",
                "/org/freedesktop/login1/session/auto",
                "org.freedesktop.login1.Session",
            )?
            .get_property("LockedHint")
        };
        ask().unwrap_or(false)
    }

    /// `called`: the user's name for the app, when `private` is a process.
    pub fn build(
        mode: Mode,
        private: Option<&str>,
        called: Option<&str>,
        lend_pointer: bool,
        hands: bool,
    ) -> Result<Real, String> {
        let server = display::detect(&|k| std::env::var(k).ok());
        let probe = ProcProbe;
        let (monitor, tx) = ChannelMonitor::new();
        *RUNNING.lock().unwrap_or_else(|e| e.into_inner()) = Some(monitor.asked.clone());
        // The elements of an app are read in Private mode, and by the app for the one
        // in front (`app_parts`). Else full screen asks that one for the places of its
        // password fields, nothing else.
        let mut atspi = match private {
            Some(_) => Some(
                atspi_dbus::DbusSource::connect()
                    .map_err(|err| format!("Private mode needs the AT-SPI bus (at-spi2-core): {err}"))?,
            ),
            None => None,
        };
        let menu = private.map(|_| crate::launch::menu()).unwrap_or_default();
        match server {
            DisplayServer::None => Err("no graphical session (DISPLAY or WAYLAND_DISPLAY is not set)".into()),
            DisplayServer::X11 => {
                let x = x11::X11::connect()?;
                let target = match (private, atspi.as_mut()) {
                    (Some(name), Some(a)) => Some(target::resolve_waiting(name, REGISTER_WAIT, REGISTER_POLL, || {
                        let mut candidates = x.candidates(&probe);
                        candidates.extend(atspi_candidates(a, &probe));
                        as_in_the_menu(candidates, &menu)
                    })?),
                    _ => None,
                };
                let mut capture = x11::X11Capture::new(x, target)?;
                let seen = x11::X11::connect()?;
                capture.mask = Some(watched(Some(Box::new(move |pid, _| {
                    Some(Layout::screen(seen.placed(pid)))
                }))));
                // XTest refuses anything but Drive itself, so a Background
                // session that may be lent the pointer still acts on elements.
                let input: Box<dyn Input> = if mode == Mode::Drive || (lend_pointer && mode == Mode::Background) {
                    Box::new(SystemInput::new(x11::XTestInput::new(x11::X11::connect()?)?))
                } else {
                    Box::new(input::ElementsOnly)
                };
                let (monitor, monitor_error) = match x11::start_monitor(tx) {
                    Ok(()) => (Some(monitor), None),
                    Err(err) => (None, Some(err)),
                };
                let places = x11::X11::connect()?;
                Ok(Real {
                    hands: Box::new(|| {
                        let xtest = x11::XTestInput::new(x11::X11::connect()?)?;
                        Ok(hands_with(SystemInput::new(xtest)))
                    }),
                    backends: Backends {
                        capture: Box::new(capture),
                        ax: ax_backend(
                            atspi,
                            Some(Box::new(move |pid, _| Some(Layout::screen(places.placed(pid))))),
                        ),
                        input,
                        probe: Box::new(ProcProbe),
                    },
                    target,
                    monitor,
                    monitor_error,
                    lent: true,
                })
            }
            DisplayServer::Wayland => {
                let target = match (private, atspi.as_mut()) {
                    (Some(name), Some(a)) => Some(target::resolve_waiting(name, REGISTER_WAIT, REGISTER_POLL, || {
                        as_in_the_menu(atspi_candidates(a, &probe), &menu)
                    })?),
                    _ => None,
                };
                // The desktop asks about the shortcuts first, then about the screen: one
                // dialog at a time. No bound stop shortcut means no monitor: acting modes are refused.
                let (monitor, monitor_error) = match keep_shortcuts(Some(tx)) {
                    Ok(()) => (Some(monitor), None),
                    Err(err) => (None, Some(err)),
                };
                let lent = lend_pointer && mode == Mode::Background;
                let remote = mode == Mode::Drive || hands || lent;
                // Not by the process: its number is another one tomorrow.
                let app = target.map(|t| {
                    let name = called.or(private).unwrap_or_default();
                    format!("{name} ({})", crate::proc::identity(t.pid))
                });
                let mut session = portal_dbus::Portal::connect()?.start(
                    target.is_some(),
                    remote,
                    &crate::remembered::Remembered::choice(app.as_deref(), remote),
                )?;
                if mode == Mode::Drive && !session.may_post {
                    return Err("the desktop did not allow remote interaction".into());
                }
                let frames = frame_source(session.fd.take().ok_or("no PipeWire remote")?, &session.stream)?;
                let session = std::rc::Rc::new(session);
                let theirs = session.may_post.then(|| session.clone());
                let lend: LendHands = Box::new(move || {
                    let session = theirs.clone().ok_or("the desktop was not asked for the pointer")?;
                    Ok(hands_with(SystemInput::new(portal_dbus::RemoteInput::new(session))))
                });
                let capture =
                    portal_dbus::PortalCapture::new(session.clone(), frames, target, Some(watched(streamed())));
                let lent = lent && session.may_post;
                let input: Box<dyn Input> = if mode == Mode::Drive || lent {
                    let mut input = SystemInput::new(portal_dbus::RemoteInput::new(session));
                    if let Ok(mut src) = atspi_dbus::DbusSource::connect() {
                        input.front = Some(Box::new(move |app| in_front(&mut src, app)));
                    }
                    Box::new(input)
                } else {
                    Box::new(input::ElementsOnly)
                };
                Ok(Real {
                    hands: lend,
                    backends: Backends {
                        capture: Box::new(capture),
                        ax: ax_backend(atspi, streamed()),
                        input,
                        probe: Box::new(ProcProbe),
                    },
                    target,
                    monitor,
                    monitor_error,
                    lent,
                })
            }
        }
    }

    /// Wayland: the windows of the apps that speak X11 there (XWayland). Each
    /// reader has a connection of its own; without XWayland there are none.
    fn streamed() -> Option<ax::Places> {
        let x = x11::X11::connect().ok()?;
        Some(Box::new(move |pid, size| x.streamed(pid, size)))
    }

    fn ax_backend(atspi: Option<atspi_dbus::DbusSource>, places: Option<ax::Places>) -> Box<dyn Accessibility> {
        match atspi {
            Some(src) => Box::new(ax::AtspiAx::new(src, Box::new(ProcProbe), places)),
            None => Box::new(NoAccessibility),
        }
    }

    /// Full screen: no target, so no app's tree is ever read.
    struct NoAccessibility;

    impl Accessibility for NoAccessibility {
        fn tree(&mut self, _t: TargetBinding, _r: [f64; 4], _f: [u32; 2]) -> Result<Vec<AxNode>, String> {
            Ok(Vec::new())
        }
        fn act(&mut self, _t: TargetBinding, _e: &AxElement, _a: &AxAction) -> Result<&'static str, String> {
            Err("no_target_app".into())
        }
    }

    #[cfg(feature = "pipewire")]
    fn frame_source(
        fd: zbus::zvariant::OwnedFd,
        stream: &crate::portal::Stream,
    ) -> Result<Box<dyn portal_dbus::FrameSource>, String> {
        Ok(Box::new(pw::PipeWireFrames::start(fd, stream)?))
    }

    #[cfg(not(feature = "pipewire"))]
    fn frame_source(
        _fd: zbus::zvariant::OwnedFd,
        _stream: &crate::portal::Stream,
    ) -> Result<Box<dyn portal_dbus::FrameSource>, String> {
        Err("this build has no PipeWire support (Wayland capture); rebuild with --features pipewire".into())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use colleo_client_core::protocol::platform_of;

    fn s(v: &[&str]) -> Vec<String> {
        v.iter().map(|x| x.to_string()).collect()
    }

    #[test]
    fn max_width_is_taken_out_before_the_shared_parser() {
        // public #1225: a slow local model answers with smaller screenshots.
        let (rest, width) = take_max_width(s(&["--mode", "guide", "--max-width", "1280", "--text", "hi"])).unwrap();
        assert_eq!(rest, s(&["--mode", "guide", "--text", "hi"]));
        assert_eq!(width, Some(1280));
        assert!(runner::parse_args(&rest).is_ok(), "the shared parser never sees it");
        let (rest, width) = take_max_width(s(&["--fake"])).unwrap();
        assert_eq!((rest, width), (s(&["--fake"]), None));
        // The last one wins, as for the shared flags.
        assert_eq!(
            take_max_width(s(&["--max-width", "800", "--max-width", "960"]))
                .unwrap()
                .1,
            Some(960)
        );
        for bad in [
            &["--max-width"][..],
            &["--max-width", "0"],
            &["--max-width", "100"],
            &["--max-width", "wide"],
        ] {
            assert!(take_max_width(s(bad)).is_err(), "{bad:?}");
        }
        assert!(MAX_WIDTH_USAGE.contains("--max-width"));
    }

    #[test]
    fn the_frame_width_defaults_to_1920_and_follows_the_flag() {
        assert_eq!(pixels::MAX_FRAME_WIDTH, 1920);
        let before = pixels::frame_width();
        pixels::set_frame_width(1280);
        let canvas = pixels::Canvas::black(1920, 1080);
        let fitted = canvas.fit_width(pixels::frame_width());
        assert_eq!((fitted.width, fitted.height), (960, 540), "a whole factor: 1920 / 2");
        pixels::set_frame_width(before);
    }

    #[test]
    fn client_name_reports_the_package_release() {
        let release = CLIENT_NAME.strip_prefix("colleo-linux/").unwrap();
        assert!(release.split('.').eq(env!("CARGO_PKG_VERSION").split('.').take(2)));
    }

    #[test]
    fn disclosure_platform_and_the_stop_monitor_rule() {
        let full = runner::parse_args(&["--fake".to_string()]).unwrap();
        assert!(disclosure(&full).contains("full screen") && disclosure(&full).contains("Esc twice"));
        let private = runner::parse_args(&["--private".to_string(), "gedit".to_string()]).unwrap();
        assert!(disclosure(&private).contains("only the windows of gedit"));
        assert_eq!(platform_of(CLIENT_NAME), Some("linux"));
        assert!(require_monitor(Mode::DryRun, None).is_ok());
        assert!(require_monitor(Mode::Guide, None).is_ok());
        assert!(
            require_monitor(Mode::Background, None)
                .unwrap_err()
                .contains("stop the agent")
        );
        assert!(require_monitor(Mode::Background, Some(ChannelMonitor::new().0)).is_ok());
        // public #906: the portal's reason reaches the refusal.
        let why = require_monitor(Mode::Background, None).unwrap_err();
        let full = with_cause(why.clone(), Some("An app id is required".into()));
        assert!(
            full.starts_with(&why) && full.ends_with(": An app id is required"),
            "{full}"
        );
        assert_eq!(with_cause(why.clone(), None), why);
        let (m, tx) = ChannelMonitor::new();
        let mut poll = user_monitor(m);
        tx.send(monitor::Signal::Stop).unwrap();
        let events = poll();
        assert_eq!(events.len(), 2, "a stop reaches the session as Esc twice");
        assert!(poll().is_empty());
        #[cfg(not(target_os = "linux"))]
        assert!(real_backends(Mode::DryRun, None).err().unwrap().contains("Linux only"));
    }

    #[test]
    fn a_dry_run_without_a_stop_monitor_keeps_running() {
        use colleo_client_core::safety::Decision;
        use colleo_client_core::transport::{Transport, mem_pair};
        use colleo_client_core::{Client, ClientConfig};
        use std::time::Duration;

        // Wayland without GlobalShortcuts, or a cancelled bind dialog: no monitor.
        for mode in [Mode::DryRun, Mode::Guide] {
            let (client_end, mut brain) = mem_pair();
            let created = r#"{"type":"session.created","id":"e","session":"s_1","ts":1.0,"data":{"session":"s_1","brain":"colleo/0.2"}}"#;
            brain.send_text(created.into()).unwrap();
            let mut cfg = ClientConfig::new(CLIENT_NAME);
            cfg.mode = mode;
            let mut c = Client::new(cfg, client_end, fakes::backends(None).0);
            c.set_user_monitor(user_monitor(require_monitor(mode, None).unwrap()));
            c.start(Duration::from_secs(1)).unwrap();
            for frame in 1..=3 {
                assert_eq!(
                    c.poll_user().unwrap(),
                    Decision::Ignore,
                    "{} poll {frame}",
                    mode.as_str()
                );
                assert!(c.capture_once().unwrap(), "{} frame {frame} sent", mode.as_str());
            }
            assert!(!c.stopped());
        }
    }
}
