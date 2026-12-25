//! One client session with the brain: send frames and element tables, run the
//! brain's commands through the mode gate, answer confirmations and queries.
//!
//! Defaults are the safe ones: dry-run mode (plan, post nothing), full-screen
//! capture unless the user picks Private mode, confirmations denied by a
//! client without UI, Esc twice stops everything.

use std::collections::VecDeque;
use std::time::{Duration, Instant};

use serde::Serialize;
use serde_json::{Value, json};

use crate::backend::{AxAction, Backends};
use crate::hands::{Hands, HandsBackend};
use crate::lines::{self, Line};
use crate::media::{self, MediaKind};
use crate::owner;
use crate::plan::{self, Mapping};
use crate::privacy::{self, CaptureScope, FrameGuard, TargetBinding, WindowInfo};
use crate::protocol::*;
use crate::reflex::{self, Act, Box4, Picture, Player, Reflex};
use crate::safety::{self, ConfirmPolicy, Decision, InputArbiter, UserEvent};
use crate::transport::{Incoming, Transport};

#[derive(Debug, Clone)]
pub struct ClientConfig {
    /// `client` in session.create, e.g. "colleo-windows/0.2".
    pub client_name: String,
    pub mode: Mode,
    pub scope: CaptureScope,
    pub drive_consent: bool,
    pub confirm: ConfirmPolicy,
    /// `platform` in session.create (macos, windows, linux): the brain plans
    /// ctrl shortcuts on Windows and Linux. From the client name by default.
    pub platform: Option<String>,
    /// The token the launcher started the brain with. Set: `start` sends
    /// the owner proof and fails unless the brain proves the same token, so
    /// nothing is captured for a program that only holds the port.
    pub owner_token: Option<String>,
    /// Background on a screen of Colleo's own (Linux): input there is real
    /// input, so it is planned and sent as in Drive.
    pub own_screen: bool,
    /// Set when an app drives this session ([`crate::app`]): what its user
    /// interface can do. None: the headless client.
    pub ui: Option<Ui>,
}

/// What the app in front of a session offers.
#[derive(Debug, Clone, Default)]
pub struct Ui {
    /// Capabilities beyond the headless client's (draw, plan, task.pause...).
    pub capabilities: Vec<String>,
    /// The user can lend the real pointer to a Background task.
    pub takeover: bool,
    /// Names the app and folder notes the brain may read. Off: none.
    pub app_notes: bool,
    /// Ask before sending, deleting, paying (Settings, Approval mode).
    pub confirmations: bool,
    /// The virtual colleague this session does one app for (team.desk).
    pub colleague: Option<String>,
}

/// What an app session hands to its user interface, in order.
#[derive(Debug, Clone, PartialEq)]
pub enum Feed {
    /// An event from the brain, except commands and element queries.
    Brain { kind: String, data: Value },
    /// A command about to run, with the frame it was planned on, so the
    /// interface can point at the place in global points.
    Line {
        cmd_id: String,
        line: String,
        region: Option<[f64; 4]>,
        frame: Option<[u32; 2]>,
        element: Option<[i64; 4]>,
        /// For a drawing: the password fields in the last frame, as parts of it.
        covered: Vec<[f64; 4]>,
    },
    /// Esc once: be quiet and wipe the drawings.
    Escape,
    /// A picture for the clipboard, base64; the interface answers `drawn`.
    Copy { cmd_id: String, png: String },
    Done {
        cmd_id: String,
        ok: bool,
        error: Option<String>,
    },
    /// PCM16 24 kHz mono from the brain (Live, calls).
    Voice(Vec<u8>),
    /// The user stopped or interrupted the agent on this computer.
    User(Decision),
    /// This phone has the mouse and keyboard now; None: no phone has.
    Hands { name: Option<String> },
}

/// Runs an `open "name"` line: Ok is what was opened (app, folder, url) and
/// the app's name when it is one.
pub type Opener = Box<dyn FnMut(&str) -> Result<(&'static str, Option<String>), String>>;
/// System input for the user's own paired phone, or why there is none.
pub type LendHands = Box<dyn FnMut() -> Result<HandsBackend, String>>;
/// The pointer and the app instance in front.
pub type Desktop = Box<dyn FnMut() -> (Point, Option<TargetBinding>, Option<String>)>;

impl ClientConfig {
    pub fn new(client_name: &str) -> Self {
        ClientConfig {
            client_name: client_name.to_string(),
            mode: Mode::DryRun,
            scope: CaptureScope::FullScreen { display: 1 },
            drive_consent: false,
            confirm: ConfirmPolicy::Deny,
            platform: platform_of(client_name).map(str::to_string),
            owner_token: None,
            own_screen: false,
            ui: None,
        }
    }
}

/// `start` with an owner token, when the brain did not prove it holds it.
pub const NOT_OURS: &str = "brain not verified: the program at the brain's address did not prove it is the brain \
     this launch started, so nothing was sent. Another program may hold the port; close Colleo and start it again";

/// The brain's close reason when it serves only the app that started it
/// (in the brain's server/__init__.py).
const OWNER_ONLY_REASON: &str = "serves only the app that started it";

/// Said instead of a bare close when another Colleo's brain holds the port.
pub const ANOTHER_COLLEO: &str = "another Colleo is running, and its brain serves only the Colleo that started it, \
     so this run sent nothing. Close that Colleo first (on Windows, the \"Colleo brain\" window on the taskbar), \
     then start Colleo again";

fn closed(reason: Option<String>) -> String {
    match reason {
        Some(r) => format!("brain closed the session: {r}"),
        None => "brain closed the session".into(),
    }
}

/// A session refused because another Colleo started the brain gets the
/// plain words; any other error stays as it is.
fn another_colleo(error: String) -> String {
    if error.contains(OWNER_ONLY_REASON) {
        ANOTHER_COLLEO.into()
    } else {
        error
    }
}

/// Drains the user's input since the last call (the OS monitor).
pub type UserMonitor = Box<dyn FnMut() -> Vec<UserEvent>>;

/// How often a `react` line looks: as often as a fast display shows a new picture.
const LOOK_EVERY: Duration = Duration::from_millis(8);
/// A dry run names at most this many events of one line.
const MAX_PLANNED: usize = 24;
const KEEP_FRAMES: usize = 16;
const KEEP_TABLES: usize = 8;

const POINTER_REFUSAL_HINT: &str =
    "Background pointer input refused. Check that the requested point is inside the target window and unobstructed.";
const KEYBOARD_REFUSAL_HINT: &str = "Background keyboard/text input refused. Check that the target window is still open and the intended field is selected.";

struct InputRefusal {
    cmd_id: String,
    hint: &'static str,
}

/// Only attribute refusals when the plan identifies exactly one input family.
fn refusal_hint(events: &[plan::PlannedEvent]) -> Option<&'static str> {
    let (mut pointer, mut keys) = (false, false);
    for e in events {
        match e {
            plan::PlannedEvent::MouseMove { .. }
            | plan::PlannedEvent::MouseDown { .. }
            | plan::PlannedEvent::MouseUp { .. }
            | plan::PlannedEvent::Scroll { .. } => pointer = true,
            plan::PlannedEvent::KeyDown { .. }
            | plan::PlannedEvent::KeyUp { .. }
            | plan::PlannedEvent::Unicode { .. } => keys = true,
            plan::PlannedEvent::Sleep { .. } => {}
        }
    }
    match (pointer, keys) {
        (true, false) => Some(POINTER_REFUSAL_HINT),
        (false, true) => Some(KEYBOARD_REFUSAL_HINT),
        _ => None,
    }
}

/// The refusal the Mac app gives (Displays.reservedRefusal).
const USERS_SCREEN: &str = "user_screen: the user keeps that screen for themselves. Work in a window on another screen, or ask them to move this one.";

fn within(r: &[f64; 4], x: f64, y: f64) -> bool {
    x >= r[0] && y >= r[1] && x < r[0] + r[2] && y < r[1] + r[3]
}

/// See [`Client::peek`].
pub struct Peek {
    pub jpeg: Vec<u8>,
    /// What the picture shows, on the screen.
    pub region: [f64; 4],
    /// The app's window in front.
    pub window: [f64; 4],
    /// Password fields blacked out of it, as parts of the picture.
    pub covered: Vec<[f64; 4]>,
}

pub struct Client<T: Transport> {
    pub cfg: ClientConfig,
    t: T,
    b: Backends,
    started: Instant,
    ids: u64,
    pub session: Option<String>,
    seq: u32,
    frames: VecDeque<(u32, Mapping)>,
    guard: FrameGuard,
    tables: VecDeque<(String, Vec<AxElement>)>,
    /// Which table went with which frame.
    shown: VecDeque<(u32, String)>,
    last_table: Option<(Vec<AxElement>, [u32; 2])>,
    table_serial: u32,
    arbiter: InputArbiter,
    /// Commands not finished yet, the running one first.
    queue: VecDeque<WireCommand>,
    /// When the `wait` at the front of the queue is over.
    wake: Option<Instant>,
    /// The front command goes on over time (a stroke, a `react` line).
    acting: Option<Acting>,
    /// What the app said about its last drawing: the command, and why it was refused.
    drawn: Option<(String, Option<String>)>,
    /// The last command that ran, and what had the keyboard at the last frame.
    last_ran: Option<String>,
    focus: Option<brain::AxFocus>,
    /// Elements that drawings follow.
    followed: Vec<String>,
    /// Results not sent yet.
    finished: Vec<CommandResult>,
    stopped: bool,
    /// The OS user-input monitor (low-level hooks on Windows), polled between
    /// brain messages and before every command, so takeover and Esc twice
    /// fire while a batch runs.
    monitor: Option<UserMonitor>,
    /// Local-only notes (never sent to the brain or a model).
    pub log: Vec<String>,
    pub said: Vec<String>,
    pub labels: Vec<String>,
    pub results: Vec<CommandResult>,
    /// Local Windows diagnostics, kept separate from the session log and wire results.
    refusals: Vec<InputRefusal>,
    /// For the app's user interface (`cfg.ui` only).
    feed: Vec<Feed>,
    opener: Option<Opener>,
    desktop: Option<Desktop>,
    last_state: Option<Value>,
    /// The user allowed the real pointer for this task, here on this
    /// computer. The brain saying so is never enough.
    takeover_allowed: bool,
    takeover: bool,
    /// The colleague at the front screen has the user's permission, given in the app.
    colleague_on_screen: bool,
    /// The brain thinks or works on something (the app only).
    planning: bool,
    /// A plan is being asked about, written or reviewed: nothing touches the
    /// computer, so the user's own input takes nothing over.
    on_paper: bool,
    /// The task works in the background browser, or has touched nothing yet:
    /// the same. Checked again when a step for the screen arrives.
    off_screen: bool,
    /// The user took over and the brain has not said yet that it paused: what
    /// arrives until then was on its way before.
    takeover_pending: bool,
    /// When the user last used the mouse or the keyboard.
    last_input: Option<Instant>,
    /// What the brain last said about pictures of the screen, and how many a second.
    screen_on: Option<bool>,
    screen_fps: Option<f64>,
    /// Colleo's own windows, in global points: Drive never clicks there.
    own_windows: Vec<[f64; 4]>,
    /// Displays the user keeps for themselves or for a page of the app.
    reserved: Vec<[f64; 4]>,
    /// Full screen: the display this session looks at.
    looks_at: Option<u32>,
    /// One of Colleo's own windows has the keyboard.
    own_focus: bool,
    /// The user's paired phone at this computer's mouse and keyboard.
    hands: Option<Hands>,
    lend_hands: Option<LendHands>,
    audio_seq: u32,
}

/// A command that goes on over time, in short moments: frames, stop and the
/// user's own input go on between them.
enum Acting {
    Stroke {
        events: VecDeque<plan::PlannedEvent>,
        due: Instant,
    },
    React(Box<React>),
    /// The app does it and says so, or why not (`drawn`).
    Asked {
        cmd_id: String,
        due: Instant,
        /// The outcome when it did, and when it did not answer in time.
        done: Value,
        late: Option<&'static str>,
    },
}

/// An app that does not answer holds nothing up for longer.
const DRAWN_WITHIN: Duration = Duration::from_millis(700);
const COPIED_WITHIN: Duration = Duration::from_secs(3);
/// How long the shared app may take to come to the front after a click on it.
const FRONT_WITHIN: Duration = Duration::from_millis(600);
/// Longest picture for the clipboard, as base64.
const MAX_COPY: usize = 16 * 1024 * 1024; // a PNG of 12 MiB

impl Acting {
    fn due(&self) -> Instant {
        match self {
            Acting::Stroke { due, .. } => *due,
            Acting::React(r) => r.due,
            Acting::Asked { due, .. } => *due,
        }
    }
}

struct React {
    player: Player,
    mapping: Mapping,
    area: Box4,
    display: u32,
    plan: privacy::CapturePlan,
    start: f64,
    end: f64,
    /// The app in front when it began: another one ends the run.
    front: Option<Option<TargetBinding>>,
    front_at: f64,
    held: Vec<(String, f64)>,
    counts: Vec<u32>,
    delays: Vec<f64>,
    looks: u32,
    due: Instant,
}

impl React {
    fn report(&mut self, now: f64, why: &str) -> String {
        let ran = now - self.start;
        let rules = &self.player.spec.rules;
        let did: Vec<String> = (0..rules.len())
            .filter(|i| rules[*i].action != reflex::Action::Stop)
            .map(|i| format!("rule {} acted {}x", i + 1, self.counts[i]))
            .collect();
        let looks = (self.looks as f64 / ran.max(0.1)) as u32;
        let mut seen = format!("ran {ran:.1} s, ended: {why}; {}; {looks} looks/s", did.join(", "));
        self.delays.sort_by(f64::total_cmp);
        if let Some(d) = self.delays.get(self.delays.len() / 2) {
            seen += &format!(", {} ms from screen to action", *d as u32);
        }
        seen
    }
}

impl<T: Transport> Client<T> {
    pub fn new(cfg: ClientConfig, t: T, b: Backends) -> Self {
        let guard = FrameGuard::new(&cfg.scope);
        Client {
            cfg,
            t,
            b,
            started: Instant::now(),
            ids: 0,
            session: None,
            seq: 0,
            frames: VecDeque::new(),
            guard,
            tables: VecDeque::new(),
            shown: VecDeque::new(),
            last_table: None,
            table_serial: 0,
            arbiter: InputArbiter::new(),
            queue: VecDeque::new(),
            wake: None,
            acting: None,
            drawn: None,
            last_ran: None,
            focus: None,
            followed: Vec::new(),
            finished: Vec::new(),
            stopped: false,
            monitor: None,
            log: Vec::new(),
            said: Vec::new(),
            labels: Vec::new(),
            results: Vec::new(),
            refusals: Vec::new(),
            feed: Vec::new(),
            opener: None,
            desktop: None,
            last_state: None,
            takeover_allowed: false,
            takeover: false,
            colleague_on_screen: false,
            planning: false,
            on_paper: false,
            off_screen: false,
            takeover_pending: false,
            last_input: None,
            screen_on: None,
            screen_fps: None,
            own_windows: Vec::new(),
            reserved: Vec::new(),
            looks_at: None,
            own_focus: false,
            hands: None,
            lend_hands: None,
            audio_seq: 0,
        }
    }

    /// The mode commands run in now.
    pub fn mode(&self) -> Mode {
        if self.takeover { Mode::Drive } else { self.cfg.mode }
    }

    /// What the user interface has not been told yet.
    pub fn take_feed(&mut self) -> Vec<Feed> {
        std::mem::take(&mut self.feed)
    }

    fn tell(&mut self, f: Feed) {
        if self.cfg.ui.is_some() {
            self.feed.push(f);
        }
    }

    pub fn set_opener(&mut self, opener: Opener) {
        self.opener = Some(opener);
    }

    pub fn set_desktop(&mut self, desktop: Desktop) {
        self.desktop = Some(desktop);
    }

    /// Where Colleo's own windows are, and whether one has the keyboard: the
    /// agent never answers its own confirmation or changes its own settings.
    pub fn set_own_windows(&mut self, rects: Vec<[f64; 4]>, focused: bool) {
        self.own_windows = rects;
        self.own_focus = focused;
    }

    pub fn set_hands(&mut self, lend: LendHands) {
        self.lend_hands = Some(lend);
    }

    pub fn has_hands(&self) -> bool {
        self.hands.is_some()
    }

    fn phone_hands(&mut self, data: &Value) -> Result<(), String> {
        match data["on"].as_bool() {
            Some(true) => {
                self.let_go_of_hands();
                let lent = match self.lend_hands.as_mut() {
                    Some(lend) => lend().map(Hands::new).map(|mut h| (h.locked(), h)),
                    None => Err("this client cannot".into()),
                };
                let problem = match lent {
                    Err(why) => {
                        self.log.push(format!("phone hands: {why}"));
                        "Colleo may not use the mouse and keyboard yet. On your Mac, allow it in Settings, Permissions."
                    }
                    Ok((true, _)) => "Your Mac is locked. Unlock it there first.",
                    Ok(_) if self.frames.is_empty() => "Your Mac does not send its screen yet. Try again in a moment.",
                    Ok((_, hands)) => {
                        self.hands = Some(hands);
                        let name = data["name"].as_str().unwrap_or("Your phone").to_string();
                        self.tell(Feed::Hands { name: Some(name) });
                        return self.answer_phone(true, None);
                    }
                };
                self.answer_phone(false, Some(problem))
            }
            Some(false) => {
                self.let_go_of_hands();
                Ok(())
            }
            None => {
                let (Some(mut hands), Some(area)) = (self.hands.take(), self.frames.back().map(|f| f.1.region)) else {
                    return Ok(());
                };
                if hands.locked() {
                    self.hands = Some(hands);
                    return self.stop_hands("Your Mac is locked.");
                }
                let t = self.now();
                let mut outcome = Ok(());
                let events = data["events"].as_array().map_or(&[][..], Vec::as_slice);
                hands.play(events, area, &mut |kind| {
                    if let Err(e) = self.on_user_event(UserEvent { kind, tag: 0, t }) {
                        outcome = Err(e);
                    }
                });
                self.hands = Some(hands);
                outcome
            }
        }
    }

    /// Ended here: the phone is told why.
    pub fn stop_hands(&mut self, why: &str) -> Result<(), String> {
        if self.hands.is_none() {
            return Ok(());
        }
        self.let_go_of_hands();
        self.answer_phone(false, Some(why))
    }

    fn let_go_of_hands(&mut self) {
        if self.hands.take().is_some() {
            self.tell(Feed::Hands { name: None });
        }
    }

    fn answer_phone(&mut self, ok: bool, text: Option<&str>) -> Result<(), String> {
        let mut data = json!({ "action": "phone.hands", "ok": ok });
        if let Some(text) = text {
            data["text"] = json!(text);
        }
        self.send(ev::TEAM_COMMAND, &data)
    }

    pub fn set_reserved(&mut self, rects: Vec<[f64; 4]>) {
        self.reserved = rects;
    }

    fn is_reserved(&self, r: [f64; 4]) -> bool {
        let (x, y) = (r[0] + r[2] / 2.0, r[1] + r[3] / 2.0);
        self.reserved.iter().any(|a| within(a, x, y))
    }

    /// The display to capture and its bounds. One app: where its front window
    /// is. The whole screen: where the user was when the session began. Never
    /// one that is set aside.
    fn look_at(&mut self, windows: &[WindowInfo]) -> Result<(u32, [f64; 4]), String> {
        let displays = self.b.capture.displays();
        let chosen = self.cfg.scope.display();
        let display = match self.binding() {
            _ if self.cfg.ui.is_none() => chosen, // the headless clients said which
            Some(target) => privacy::private_display(target, &displays, windows).unwrap_or(chosen),
            None => {
                let pointer = match self.looks_at {
                    None => self.desktop.as_mut().map(|d| d().0),
                    Some(_) => None,
                };
                let bounds = |d: &DisplayInfo| [d.origin[0], d.origin[1], d.width_pt, d.height_pt];
                let free: Vec<_> = displays.iter().filter(|d| !self.is_reserved(bounds(d))).collect();
                let one = |id: u32| free.iter().find(|d| d.id == id);
                let there = pointer.and_then(|p| free.iter().find(|d| within(&bounds(d), p.x, p.y)));
                let id = self
                    .looks_at
                    .and_then(one)
                    .or(there)
                    .or_else(|| one(chosen))
                    .or(free.first());
                self.looks_at = id.map(|d| d.id);
                self.looks_at.unwrap_or(chosen)
            }
        };
        let bounds = self.b.capture.display_bounds(display).ok_or("unknown display")?;
        if self.is_reserved(bounds) {
            return Err(USERS_SCREEN.into());
        }
        Ok((display, bounds))
    }

    /// Input for a display that is set aside is refused, whatever the brain planned.
    fn refuse_reserved(&mut self, events: &[plan::PlannedEvent]) -> Result<(), String> {
        use plan::PlannedEvent as E;
        if self.reserved.is_empty() {
            return Ok(());
        }
        let keys = events
            .iter()
            .any(|e| matches!(e, E::KeyDown { .. } | E::Unicode { .. }));
        let points = events.iter().any(|e| match e {
            E::MouseMove { x, y } => self.reserved.iter().any(|a| within(a, *x, *y)),
            _ => false,
        });
        if points || (keys && self.typing_there()) {
            return Err(USERS_SCREEN.into());
        }
        Ok(())
    }

    /// The front window of the app that gets the keys is on a display that is set aside.
    fn typing_there(&mut self) -> bool {
        if self.reserved.is_empty() {
            return false;
        }
        let front = match self.mode() {
            _ if self.cfg.own_screen => return false,
            Mode::Drive => self.desktop.as_mut().and_then(|d| d().1),
            _ => None,
        };
        let Some(app) = front.or(self.binding()) else {
            return false;
        };
        let windows = self.b.capture.windows();
        let window = windows
            .iter()
            .find(|w| w.owner == app && w.on_screen && w.rect[2] >= 120.0 && w.rect[3] >= 90.0);
        window.is_some_and(|w| self.is_reserved(w.rect))
    }

    /// An event the user caused in the app. The caller checks the kind
    /// ([`crate::app::USER_EVENTS`]).
    pub fn send_user(&mut self, kind: &str, data: &Value) -> Result<(), String> {
        match kind {
            ev::TAKEOVER_SET => self.allow_takeover(data["on"] == json!(true)),
            ev::TAKEOVER_REPLY if data["approved"] == json!(true) => self.allow_takeover(true),
            _ => {}
        }
        if kind == ev::TASK_PAUSE {
            self.halt();
        }
        self.send(kind, data)
    }

    fn allow_takeover(&mut self, on: bool) {
        let can = self.cfg.ui.as_ref().is_some_and(|u| u.takeover) && self.cfg.mode == Mode::Background;
        self.takeover_allowed = on && can;
        if !on {
            self.end_takeover();
        }
    }

    /// The user lets the colleague at the front screen use it.
    pub fn set_colleague_on_screen(&mut self, on: bool) {
        self.colleague_on_screen = on;
    }

    /// Whether the brain needs pictures: `None` until it said so.
    pub fn screen_wanted(&self) -> Option<bool> {
        self.screen_on
    }

    /// Fewer pictures for a while: a helper works without looking.
    pub fn screen_pace(&self) -> Option<Duration> {
        self.screen_fps
            .map(|fps| Duration::from_secs_f64(1.0 / fps.clamp(0.2, 60.0)))
    }

    fn screen_need(&mut self, data: &Value) -> Result<(), String> {
        let (Some(on), false) = (data["on"].as_bool(), self.stopped) else {
            return Ok(());
        };
        self.screen_fps = data["fps"].as_f64().filter(|f| *f > 0.0);
        if self.screen_on.replace(on) == Some(false) && on {
            self.last_state = None; // what is in front now, before the first picture
            self.publish_state()?;
        }
        Ok(())
    }

    /// Why no input runs now, by its true name (`BLOCKED` in dispatch.py).
    fn blocked(&self) -> &'static str {
        if self.cfg.ui.is_some() {
            "input_stopped"
        } else {
            "bad_command: stopped by the user"
        }
    }

    fn end_takeover(&mut self) {
        if self.takeover {
            self.halt(); // nothing meant for the real pointer runs later
            self.takeover = false;
        }
    }

    fn drop_queue(&mut self) {
        self.queue.clear();
        self.wake = None;
        self.acting = None;
    }

    /// A stroke or a `react` line runs: pictures for others may wait.
    pub fn underway(&self) -> bool {
        matches!(self.acting, Some(Acting::Stroke { .. } | Acting::React(_)))
    }

    /// The app drew that command, or refused to (`draw_limit`, `draw_secure_field`, `draw_paused`).
    pub fn drawn(&mut self, cmd_id: String, error: Option<String>) -> Result<(), String> {
        self.drawn = Some((cmd_id, error));
        self.run_queue()
    }

    /// The drawings that follow an element, by their command.
    pub fn follow(&mut self, cmds: Vec<String>) {
        self.followed = cmds;
    }

    /// Where the elements with a drawing are now.
    pub fn followed(&mut self) -> Vec<(String, Option<[f64; 4]>)> {
        if self.followed.is_empty() {
            return Vec::new();
        }
        self.b.ax.held(&self.followed)
    }

    /// Drop what is queued and let go of everything held.
    fn halt(&mut self) -> Vec<String> {
        self.drop_queue();
        self.release_input()
    }

    /// The user stopped the agent in the app: the same as Esc twice.
    pub fn stop(&mut self) -> Result<(), String> {
        self.end_run(Decision::KillAll).map(|_| ())
    }

    /// A new request after a stop: commands may run again (the app only; a
    /// headless run ends with the stop).
    pub fn resume(&mut self) {
        if self.cfg.ui.is_some() {
            self.stopped = false;
            self.arbiter.kill.reset();
        }
    }

    /// Microphone audio, PCM16 24 kHz mono, as the user speaks.
    pub fn send_audio(&mut self, pcm: &[u8]) -> Result<(), String> {
        self.audio_seq += 1;
        let ts = self.now();
        self.t
            .send_binary(media::encode(MediaKind::AudioIn, ts, self.audio_seq, pcm))
    }

    /// `client.state`, when it changed. A no-op without [`Self::set_desktop`].
    pub fn publish_state(&mut self) -> Result<(), String> {
        let Some(desktop) = self.desktop.as_mut() else {
            return Ok(());
        };
        let (pointer, front, name) = desktop();
        let coarse = |v: f64| (v / 50.0).round() * 50.0;
        let named = match self.cfg.scope {
            CaptureScope::Private { .. } => privacy::frontmost_for_wire(front, &self.cfg.scope),
            CaptureScope::FullScreen { .. } => name,
        };
        let held = self.b.input.held();
        let mark = json!([held, named, coarse(pointer.x), coarse(pointer.y), self.focus]);
        if self.last_state.as_ref() == Some(&mark) {
            return Ok(());
        }
        self.last_state = Some(mark);
        let ax_focus = self.focus.clone();
        let state = ClientState {
            held,
            frontmost_app: named,
            pointer,
            drive_consent: (self.cfg.mode == Mode::Drive).then_some(self.cfg.drive_consent),
            ax_focus,
        };
        self.send(ev::CLIENT_STATE, &state)
    }

    /// The app whose elements may be read: the shared one, or, when the whole
    /// screen is, the one in front (never this app's own windows).
    fn app_to_read(&mut self) -> Option<(TargetBinding, Option<String>)> {
        if let CaptureScope::Private { binding, name, .. } = &self.cfg.scope {
            return Some((*binding, Some(name.clone())));
        }
        if self.cfg.ui.is_none() || self.own_focus {
            return None;
        }
        let (_, front, name) = self.desktop.as_mut()?();
        Some((front?, name))
    }

    /// For the safety gate: what a key would press. It counts only with the
    /// last command that had run when it was read.
    fn read_focus(&mut self) {
        let Some((app, _)) = self.app_to_read() else {
            self.focus = None;
            return;
        };
        let after_cmd = self.last_ran.clone();
        self.focus = self.b.ax.focus(app).map(|f| brain::AxFocus {
            role: f.role,
            title: f.title,
            context: Some(f.context).filter(|c| !c.is_empty()),
            after_cmd,
        });
    }

    /// A picture of the shared app for the live preview: shown on this computer
    /// only, never sent. None while there is nothing to show.
    pub fn peek(&mut self) -> Result<Option<Peek>, String> {
        let bound = self.binding().is_some() || self.cfg.own_screen;
        if self.stopped || self.guard.tripped().is_some() || !bound {
            return Ok(None);
        }
        self.b.capture.refresh();
        if self.b.capture.users() {
            return Ok(None); // they look at it themselves
        }
        let windows = self.b.capture.windows();
        let Ok((display, bounds)) = self.look_at(&windows) else {
            return Ok(None);
        };
        let Ok(plan) = privacy::plan_capture(&self.cfg.scope, bounds, &windows) else {
            return Ok(None);
        };
        let keep = plan.keep.as_deref().unwrap_or_default();
        // The one in front that is a window and not a menu.
        let whole = self.cfg.own_screen.then_some(&plan.region);
        let Some(at) = whole.or_else(|| keep.iter().rev().find(|w| w[2] >= 120.0 && w[3] >= 90.0)) else {
            return Ok(None);
        };
        let at = *at;
        let frame = self.b.capture.grab(display, &plan)?;
        if !self.guard.allow(frame.owner, self.b.probe.as_ref()) {
            return Ok(None);
        }
        Ok(Some(Peek {
            jpeg: frame.jpeg,
            region: plan.region,
            window: at,
            covered: self.b.capture.covered(),
        }))
    }

    /// The strokes, `react` lines and clicks by hand that the apps' clients
    /// have: always on Linux, on Windows behind the app's interface. The
    /// headless Windows client stays as it is.
    fn behind_an_app(&self) -> bool {
        match self.cfg.platform.as_deref() {
            Some("linux") => true,
            Some("windows") => self.cfg.ui.is_some(),
            _ => false,
        }
    }

    /// Whether commands wait or run now.
    pub fn acting(&self) -> bool {
        !self.queue.is_empty()
    }

    pub fn now(&self) -> f64 {
        self.started.elapsed().as_secs_f64()
    }

    pub fn stopped(&self) -> bool {
        self.stopped
    }

    fn send(&mut self, kind: &str, data: &impl Serialize) -> Result<(), String> {
        self.ids += 1;
        let text = encode(kind, self.session.as_deref(), self.now(), self.ids, data);
        self.t.send_text(text)
    }

    pub fn binding(&self) -> Option<TargetBinding> {
        self.cfg.scope.binding()
    }

    /// Send `session.create` and wait for `session.created`.
    pub fn start(&mut self, timeout: Duration) -> Result<SessionCreated, String> {
        let mut modes = vec![Mode::DryRun];
        if self.cfg.mode != Mode::DryRun {
            modes.push(self.cfg.mode);
        }
        let target_app = match &self.cfg.scope {
            CaptureScope::Private { name, .. } => Some(name.clone()),
            CaptureScope::FullScreen { .. } => None,
        };
        let mut capabilities = vec![CAPABILITIES[0].to_string()];
        if target_app.is_some() {
            capabilities.push(CAPABILITIES[1].to_string()); // element tables need a bound target
        }
        if self.behind_an_app() {
            capabilities.push("drag.path".into());
            // It presses keys and clicks points, which on Linux needs the real pointer.
            let lent = self.cfg.ui.as_ref().is_some_and(|u| u.takeover) && self.cfg.mode == Mode::Background;
            if self.cfg.mode == Mode::Drive || lent || self.cfg.own_screen {
                capabilities.push("react".into());
            }
            if self.cfg.own_screen {
                capabilities.push("screen.own".into());
            }
        }
        if let Some(ui) = &self.cfg.ui {
            capabilities.extend(ui.capabilities.iter().cloned());
            capabilities.push("screen.rest".into());
            if ui.takeover && self.cfg.mode == Mode::Background {
                capabilities.push("takeover".into());
                modes.push(Mode::Drive);
            }
        }
        // The brain uses the first display until the frame metadata arrives.
        let mut displays = self.b.capture.displays();
        if self.cfg.platform.as_deref() == Some("windows")
            && let CaptureScope::Private { display, .. } = self.cfg.scope
            && let Some(index) = displays.iter().position(|d| d.id == display)
        {
            displays[..=index].rotate_right(1);
        }
        let mut create = SessionCreate {
            client: self.cfg.client_name.clone(),
            displays,
            modes,
            mode: self.cfg.mode,
            input_backend: if self.cfg.mode.posts_nothing() {
                "dry-run".into()
            } else {
                self.b.input.name().into()
            },
            target_app,
            capabilities,
            drive_consent: (self.cfg.mode == Mode::Drive).then_some(self.cfg.drive_consent),
            platform: self.cfg.platform.clone(),
            confirmations: self.cfg.ui.as_ref().map(|u| u.confirmations),
            app_notes: self.cfg.ui.as_ref().filter(|u| !u.app_notes).map(|_| false),
            colleague: self.cfg.ui.as_ref().and_then(|u| u.colleague.clone()),
            owner_nonce: None,
            owner_proof: None,
        };
        let mut expected = None;
        if let Some(token) = &self.cfg.owner_token {
            let nonce = owner::random_hex()?;
            create.owner_proof = Some(owner::proof(token, owner::Role::App, &nonce));
            expected = Some(owner::proof(token, owner::Role::Brain, &nonce));
            create.owner_nonce = Some(nonce);
        }
        self.send(ev::SESSION_CREATE, &create)?;
        let deadline = Instant::now() + timeout;
        let Some(expected) = expected else {
            while Instant::now() < deadline {
                let event = self.pump(deadline - Instant::now()).map_err(another_colleo)?;
                if let Some(BrainEvent::SessionCreated(c)) = event {
                    return Ok(c);
                }
            }
            return Err("no session.created from the brain".into());
        };
        // Until the brain proves the token, nothing it sends is acted on:
        // only session.created is read and every other event is dropped (no
        // command runs, no element table or confirmation reply goes out), as
        // in the Mac app. A brain started with a token closes a session that
        // does not prove it; one that does not answer is no more ours.
        while Instant::now() < deadline {
            let text = match self.t.recv(deadline - Instant::now()) {
                Ok(None) | Ok(Some(Incoming::Binary(_))) => continue,
                Ok(Some(Incoming::Text(t))) => t,
                Ok(Some(Incoming::Closed)) => {
                    let why = closed(self.t.close_reason());
                    return Err(another_colleo(format!("{NOT_OURS} ({why})")));
                }
                Err(e) => return Err(format!("{NOT_OURS} ({e})")),
            };
            let Ok(BrainEvent::SessionCreated(c)) = BrainEvent::parse(&text) else {
                continue;
            };
            if !c.owner_proof.as_deref().is_some_and(|p| owner::matches(p, &expected)) {
                return Err(NOT_OURS.into());
            }
            self.handle(&BrainEvent::SessionCreated(c.clone()))?;
            return Ok(c);
        }
        Err(format!("{NOT_OURS} (no session.created from the brain)"))
    }

    pub fn send_text(&mut self, text: &str) -> Result<(), String> {
        self.send(ev::INPUT_TEXT_APPEND, &json!({ "text": text }))
    }

    /// Capture and send one frame if the scope allows it, then the target's
    /// element table (Private mode). Returns whether a frame was sent.
    pub fn capture_once(&mut self) -> Result<bool, String> {
        if self.stopped || self.guard.tripped().is_some() {
            return Ok(false);
        }
        // Live layout first (#748): bounds, windows and input must agree
        // with the OS right now, not with startup coordinates.
        self.b.capture.refresh();
        let windows = self.b.capture.windows();
        let (display, bounds) = match self.look_at(&windows) {
            Ok(found) => found,
            Err(why) if why == USERS_SCREEN => {
                self.log.push(format!("no frame: {why}"));
                return Ok(false);
            }
            Err(why) => return Err(why),
        };
        let plan = match privacy::plan_capture(&self.cfg.scope, bounds, &windows) {
            Ok(p) => p,
            Err(why) => {
                self.log.push(format!("no frame: {why:?}"));
                return Ok(false);
            }
        };
        // Commands run in this same loop, so every input acknowledged so far
        // was posted before this instant and none during the grab.
        let captured = self.now();
        let frame = self.b.capture.grab(display, &plan)?;
        if !self.guard.allow(frame.owner, self.b.probe.as_ref()) {
            self.log
                .push(format!("capture stopped: {}", self.guard.tripped().unwrap_or("guard")));
            return Ok(false);
        }
        self.seq += 1;
        let seq = self.seq;
        let size = [frame.width, frame.height];
        // The brain waits for a table only once it has had one, and a colleague's task waits
        // for this very frame: there the first table goes ahead of it.
        let first = self.table_serial == 0 && self.cfg.ui.as_ref().is_some_and(|u| u.colleague.is_some());
        let target = self.binding();
        if let Some(target) = target.filter(|_| first) {
            self.send_table(target, seq, plan.region, size)?;
        }
        self.t
            .send_binary(media::encode(MediaKind::ScreenFrame, self.now(), seq, &frame.jpeg))?;
        let private = plan.keep.is_some();
        let meta = FrameMeta {
            seq,
            width: frame.width,
            height: frame.height,
            display,
            scale: frame.width as f64 / plan.region[2],
            changed_rect: None,
            region: private.then_some(plan.region),
            windows: plan.windows,
            captured: Some(captured),
        };
        self.send(ev::FRAME_META, &meta)?;
        self.frames.push_back((
            seq,
            Mapping {
                region: plan.region,
                frame: size,
            },
        ));
        while self.frames.len() > KEEP_FRAMES {
            self.frames.pop_front();
        }
        if let Some(target) = target.filter(|_| !first) {
            self.send_table(target, seq, plan.region, size)?;
        }
        if self.cfg.ui.is_some() {
            self.read_focus();
        }
        Ok(true)
    }

    fn send_table(&mut self, target: TargetBinding, seq: u32, region: [f64; 4], size: [u32; 2]) -> Result<(), String> {
        let tree = self.b.ax.tree(target, region, size)?;
        let (elements, truncated) = privacy::element_table(&tree, target, size);
        if self.last_table.as_ref() == Some(&(elements.clone(), size))
            && let Some((table, _)) = self.tables.back()
        {
            let table = table.clone();
            self.note_table(seq, &table);
            return self.send(
                ev::AX_ELEMENTS,
                &AxElements {
                    table,
                    frame_seq: seq,
                    frame: size,
                    elements: None,
                    truncated: None,
                    unchanged: Some(true),
                },
            );
        }
        self.table_serial += 1;
        let table = format!("t{}", self.table_serial);
        self.tables.push_back((table.clone(), elements.clone()));
        while self.tables.len() > KEEP_TABLES {
            self.tables.pop_front();
        }
        self.last_table = Some((elements.clone(), size));
        self.note_table(seq, &table);
        self.send(
            ev::AX_ELEMENTS,
            &AxElements {
                table,
                frame_seq: seq,
                frame: size,
                elements: Some(elements),
                truncated: truncated.then_some(true),
                unchanged: None,
            },
        )
    }

    fn note_table(&mut self, seq: u32, table: &str) {
        self.shown.push_back((seq, table.to_string()));
        while self.shown.len() > KEEP_FRAMES {
            self.shown.pop_front();
        }
    }

    /// The control under a point of frame `seq`: the smallest one that holds
    /// it in the table that went with that frame.
    fn under(&self, seq: u32, x: i64, y: i64) -> Option<ElementRef> {
        let (_, table) = self.shown.iter().find(|(s, _)| *s == seq)?;
        let (_, elements) = self.tables.iter().find(|(t, _)| t == table)?;
        let holds = |e: &&AxElement| {
            !matches!(e.role.as_str(), "text" | "image") && x >= e.x && y >= e.y && x < e.x + e.w && y < e.y + e.h
        };
        let n = elements.iter().filter(holds).min_by_key(|e| e.w * e.h)?.n?;
        Some(ElementRef {
            table: table.clone(),
            n,
        })
    }

    /// Receive and handle at most one message, and carry on after a `wait`
    /// that is over. Returns early when a `wait` ends before `timeout`.
    pub fn pump(&mut self, timeout: Duration) -> Result<Option<BrainEvent>, String> {
        let left = |t: Instant| t.saturating_duration_since(Instant::now());
        let due = self.wake.or(self.acting.as_ref().map(Acting::due));
        let timeout = due.map_or(timeout, |t| timeout.min(left(t)));
        let text = match self.t.recv(timeout)? {
            // Only when nothing has arrived: a stop already sent comes first.
            None => return self.run_queue().map(|_| None),
            Some(Incoming::Binary(b)) => {
                // The agent's voice: the app plays it, the headless client drops it.
                if let Ok((MediaKind::VoiceOut, _, _, pcm)) = media::decode(&b) {
                    self.tell(Feed::Voice(pcm.to_vec()));
                }
                return Ok(None);
            }
            Some(Incoming::Closed) => return Err(closed(self.t.close_reason())),
            Some(Incoming::Text(t)) => t,
        };
        let event = BrainEvent::parse(&text)?;
        if let BrainEvent::Other(kind) = &event
            && kind == ev::PHONE_HANDS
        {
            // What a phone types is for nobody else, not the interface either.
            let env: Envelope = serde_json::from_str(&text).map_err(|e| format!("bad envelope: {e}"))?;
            self.phone_hands(&env.data)?;
            return Ok(Some(event));
        }
        if self.cfg.ui.is_some()
            && !matches!(
                event,
                BrainEvent::Commands(_) | BrainEvent::AxQuery(_) | BrainEvent::SessionCreated(_)
            )
        {
            let mut env: Envelope = serde_json::from_str(&text).map_err(|e| format!("bad envelope: {e}"))?;
            if env.kind == ev::SAFETY_STARTED {
                self.place(&mut env.data);
            }
            match env.kind.as_str() {
                ev::RUN_STATE => self.run_state(&env.data),
                ev::SCREEN_NEED => self.screen_need(&env.data)?,
                // No video from here: the phone goes on with single pictures.
                ev::PHONE_FILM if env.data["on"] == json!(true) => {
                    self.send(ev::TEAM_COMMAND, &json!({ "action": "phone.film", "ok": false }))?;
                }
                ev::PLAN_UPDATED => {
                    let state = env.data["state"].as_str();
                    self.on_paper = matches!(state, Some("asking" | "drafting" | "review"));
                }
                ev::LABEL_UPDATED => self.labelled(&env.data),
                _ => {}
            }
            self.tell(Feed::Brain {
                kind: env.kind,
                data: env.data,
            });
        }
        self.handle(&event)?;
        if self.acting.is_some() {
            self.run_queue()?; // what the brain says meanwhile holds nothing up
        }
        Ok(Some(event))
    }

    fn labelled(&mut self, data: &Value) {
        let label = data["label"].as_str();
        self.planning = matches!(label, Some("Thinking" | "Working"));
        self.off_screen = self.planning && data["offscreen"] == json!(true);
        if matches!(label, Some("Paused" | "Listening")) {
            self.takeover_pending = false;
            self.on_paper = self.on_paper && label == Some("Paused");
        }
    }

    /// The brain says takeover began or ended. It begins only when the user
    /// allowed it here.
    fn run_state(&mut self, data: &Value) {
        let on = data["takeover"] == json!(true);
        let lent = self.cfg.ui.as_ref().is_some_and(|u| u.takeover) && self.cfg.mode == Mode::Background;
        if on && (self.takeover_allowed || (self.colleague_on_screen && lent)) {
            self.takeover = true;
        } else if !on && self.takeover {
            self.end_takeover();
            self.takeover_allowed = false;
        }
    }

    /// Adds the global point of a safety event's target, for the companion.
    fn place(&self, data: &mut Value) {
        let mapping = match data["frame_seq"].as_u64() {
            Some(seq) => self.frames.iter().find(|(s, _)| *s as u64 == seq),
            None => self.frames.back(),
        };
        let (Some((_, m)), Some(x), Some(y)) = (mapping, data["target"]["x"].as_f64(), data["target"]["y"].as_f64())
        else {
            return;
        };
        if let Ok((gx, gy)) = m.to_global(x.round() as i64, y.round() as i64) {
            data["global"] = json!([gx, gy]);
        }
    }

    fn handle(&mut self, event: &BrainEvent) -> Result<(), String> {
        match event {
            BrainEvent::SessionCreated(c) => self.session = Some(c.session.clone()),
            BrainEvent::Label(l) => {
                if matches!(l.label.as_str(), "Paused" | "Listening") {
                    // The task ended. As on macOS, what is left never runs and
                    // nothing stays held; the brain forgets its holds here too.
                    self.drop_queue();
                    self.release_input();
                }
                self.labels.push(l.label.clone());
            }
            BrainEvent::Say(s) => self.said.push(s.text.clone()),
            BrainEvent::Error(e) => self.log.push(format!("brain error {}: {}", e.code, e.message)),
            BrainEvent::Commands(_) if self.takeover_pending => {} // on their way when the user took over
            BrainEvent::Commands(c) => {
                if std::mem::take(&mut self.off_screen) {
                    // The first step on the screen since: the user's hands may be there.
                    let here = self
                        .last_input
                        .is_some_and(|t| t.elapsed() < Duration::from_millis(1500));
                    if here && self.planning && !matches!(self.mode(), Mode::Background | Mode::Guide) {
                        self.end_run(Decision::Interrupt)?;
                        return Ok(());
                    }
                }
                self.queue.extend(c.cmds.iter().cloned());
                self.run_queue()?;
            }
            // The app asks its user; the answer comes through `send_user`.
            BrainEvent::ConfirmRequest(_) if self.cfg.confirm == ConfirmPolicy::Ask => {}
            BrainEvent::ConfirmRequest(r) => {
                let approved = self.cfg.confirm == ConfirmPolicy::Approve && !self.stopped;
                self.log.push(format!("confirm {:?}: {}", approved, r.summary));
                self.send(
                    ev::CONFIRM_REPLY,
                    &ConfirmReply {
                        confirm_id: r.confirm_id.clone(),
                        approved,
                    },
                )?;
            }
            BrainEvent::AxQuery(q) => {
                // Only the shared app's elements, or those of the one in front when the whole
                // screen is shared (`app_to_read`). No other app is read.
                let app = self.app_to_read();
                let (elements, frame) = match (&app, self.frames.back().map(|(_, m)| *m)) {
                    (&Some((target, _)), Some(m)) => {
                        let tree = self.b.ax.tree(target, m.region, m.frame)?;
                        (privacy::element_table(&tree, target, m.frame).0, Some(m.frame))
                    }
                    _ => (Vec::new(), None),
                };
                let app = app.and_then(|(_, name)| name);
                self.send(
                    ev::AX_RESULT,
                    &AxResult {
                        query_id: q.query_id.clone(),
                        app,
                        elements,
                        frame,
                    },
                )?;
            }
            BrainEvent::TaskUpdated(_) | BrainEvent::Other(_) => {}
        }
        Ok(())
    }

    /// Run queued commands up to a `wait` that is not over, and send their
    /// results. It never sleeps: frames, queries and stop go on meanwhile.
    fn run_queue(&mut self) -> Result<(), String> {
        while let Some(c) = self.queue.front().cloned() {
            // The user moves first: a takeover or Esc twice since the last
            // command NACKs the rest, which then never run.
            if self.poll_user()? != Decision::Ignore {
                break;
            }
            let outcome = match self.acting.take() {
                Some(a) => self.carry_on(a),
                None => {
                    if let Ok(Line::Wait { ms }) = lines::parse(&c.line)
                        && !self.stopped
                    {
                        let now = Instant::now();
                        if now < *self.wake.get_or_insert(now + Duration::from_millis(ms)) {
                            break;
                        }
                        self.wake = None;
                    }
                    self.announce(&c);
                    let outcome = self.run(&c);
                    match self.acting.take() {
                        Some(a) => self.carry_on(a),
                        None => Some(outcome),
                    }
                }
            };
            let Some(outcome) = outcome else { break };
            let result = self.result(&c, outcome);
            self.tell(Feed::Done {
                cmd_id: result.cmd_id.clone(),
                ok: result.ok,
                error: result.error.clone(),
            });
            self.finished.push(result);
            self.queue.pop_front();
        }
        self.send_results()
    }

    fn send_results(&mut self) -> Result<(), String> {
        if self.finished.is_empty() {
            return Ok(());
        }
        let results = std::mem::take(&mut self.finished);
        self.results.extend(results.iter().cloned());
        self.send(ev::COMMAND_RESULTS, &CommandResults { results })
    }

    fn announce(&mut self, c: &WireCommand) {
        if self.cfg.ui.is_none() {
            return;
        }
        let mapping = match c.frame_seq.or(c.seq) {
            Some(seq) => self.frames.iter().find(|(s, _)| *s == seq),
            None => self.frames.back(),
        }
        .map(|(_, m)| *m);
        let element = c.element.as_ref().and_then(|r| {
            let (_, table) = self.tables.iter().find(|(t, _)| *t == r.table)?;
            let e = table.iter().find(|e| e.n == Some(r.n))?;
            Some((e.clone(), [e.x, e.y, e.w, e.h]))
        });
        let drawing = lines::is_drawing(&c.line);
        if drawing
            && let (Some((e, _)), Some(m), Some(target)) = (&element, mapping, self.binding())
            && let (Ok((x, y)), Ok((x2, y2))) = (m.to_global(e.x, e.y), m.to_global(e.x + e.w, e.y + e.h))
        {
            self.b.ax.hold(&c.cmd_id, target, e, [x, y, x2 - x, y2 - y]);
        }
        let element = element.map(|(_, rect)| rect);
        let covered = if drawing { self.b.capture.covered() } else { Vec::new() };
        self.feed.push(Feed::Line {
            cmd_id: c.cmd_id.clone(),
            line: c.line.clone(),
            region: mapping.map(|m| m.region),
            frame: mapping.map(|m| m.frame),
            element,
            covered,
        });
    }

    fn result(&mut self, c: &WireCommand, outcome: Result<Value, String>) -> CommandResult {
        let at = self.now();
        self.last_ran = Some(c.cmd_id.clone());
        match outcome {
            Ok(observed) => CommandResult {
                cmd_id: c.cmd_id.clone(),
                ok: true,
                at,
                error: None,
                observed: Some(observed),
            },
            Err(error) => CommandResult {
                cmd_id: c.cmd_id.clone(),
                ok: false,
                at,
                error: Some(error),
                observed: None,
            },
        }
    }

    fn run(&mut self, c: &WireCommand) -> Result<Value, String> {
        if self.stopped {
            return Err(self.blocked().into());
        }
        if self.cfg.ui.is_some() && lines::is_drawing(&c.line) {
            self.acting = Some(Acting::Asked {
                cmd_id: c.cmd_id.clone(),
                due: Instant::now() + DRAWN_WITHIN,
                done: json!({ "via": "overlay" }),
                late: None,
            });
            return Ok(Value::Null); // announced; the app draws it and answers
        }
        let line = lines::parse(&c.line).map_err(|e| format!("bad_command: {e}"))?;
        self.run_line(c, line)
    }

    /// The picture goes to the interface, which has the clipboard.
    fn copy(&mut self, c: &WireCommand) -> Result<Value, String> {
        const PNG: &str = "iVBORw0KGgo";
        let png = c.image.as_ref().map(|i| i.png.as_str());
        let png = png
            .filter(|p| p.starts_with(PNG) && p.len() <= MAX_COPY)
            .ok_or("bad_command: copy came without a picture")?;
        if self.mode() == Mode::DryRun {
            return Ok(json!({ "via": "dry-run", "copied": "picture" }));
        }
        if self.cfg.ui.is_none() {
            return Err("bad_command: this client has no clipboard".into());
        }
        self.feed.push(Feed::Copy {
            cmd_id: c.cmd_id.clone(),
            png: png.into(),
        });
        self.acting = Some(Acting::Asked {
            cmd_id: c.cmd_id.clone(),
            due: Instant::now() + COPIED_WITHIN,
            done: json!({ "via": "clipboard", "copied": "picture" }),
            late: Some("copy_failed"),
        });
        Ok(Value::Null)
    }

    fn run_line(&mut self, c: &WireCommand, line: Line) -> Result<Value, String> {
        if !line.posts_input() {
            return Ok(json!({ "via": "noop" }));
        }
        let target = self.binding();
        let mode = self.mode();
        // Its own screen holds only what was opened for this work.
        let bound = target.is_some() || self.cfg.own_screen;
        safety::check_mode(mode, c.mode, self.cfg.drive_consent || self.takeover, bound)?;
        if line.is_element() {
            return self.run_element(c, &line);
        }
        if line == Line::Copy {
            return self.copy(c);
        }
        if matches!(&line, Line::Release { key } if key == "all") {
            if mode == Mode::DryRun {
                return Ok(json!({ "via": "dry-run", "planned": ["release all"] }));
            }
            // The brain's own `release all` ends a drag where the pointer is.
            let released = self.release(false);
            return Ok(json!({ "via": "hid-events", "released": released }));
        }
        if let Line::Open { target } = &line {
            return self.open(target);
        }
        let seq = c.frame_seq.or(c.seq).ok_or("no_frame_mapping")?;
        let mapping = self
            .frames
            .iter()
            .find(|(s, _)| *s == seq)
            .map(|(_, m)| *m)
            .ok_or("no_frame_mapping")?;
        if let Line::React(spec) = line {
            return self.begin_react(spec, mapping, mode);
        }
        let events = plan::plan(&line, &mapping)?;
        // Linux posts no pointer events in the background, and many Windows
        // apps ignore posted ones: a click on a control is a press of it.
        if self.behind_an_app()
            && mode == Mode::Background
            && !self.cfg.own_screen
            && let Line::Click {
                x,
                y,
                button: lines::Button::Left,
                count: 1,
            } = line
            && let Some(element) = self.under(seq, x, y)
        {
            let press = Line::PressElement { n: element.n };
            let c = WireCommand {
                element: Some(element),
                ..c.clone()
            };
            return self.run_element(&c, &press);
        }
        if mode == Mode::Drive {
            self.refuse_own_windows(&events)?;
        }
        if mode != Mode::DryRun {
            self.refuse_reserved(&events)?;
        }
        if mode == Mode::DryRun {
            let kept = |e: &&plan::PlannedEvent| !matches!(e, plan::PlannedEvent::Sleep { .. });
            let mut planned: Vec<String> = events.iter().filter(kept).map(ToString::to_string).collect();
            if planned.len() > MAX_PLANNED {
                let left_out = planned.len() - MAX_PLANNED;
                let from = MAX_PLANNED / 2;
                planned.splice(from..from + left_out, [format!("... {left_out} more")]);
            }
            return Ok(json!({ "via": "dry-run", "planned": planned }));
        }
        if (mode == Mode::Drive || self.cfg.own_screen)
            && self.behind_an_app()
            && events.iter().any(|e| matches!(e, plan::PlannedEvent::Sleep { .. }))
        {
            self.acting = Some(Acting::Stroke {
                events: events.into(),
                due: Instant::now(),
            });
            return Ok(Value::Null); // `carry_on` gives the outcome
        }
        match self.b.input.post(&events, mode, target) {
            Ok(via) => Ok(json!({ "via": via })),
            Err(e) => {
                // Part of the events may have gone out: let go of anything
                // the agent still holds before reporting the failure.
                let released = self.release_input();
                if !released.is_empty() {
                    self.log.push(format!("released after a failed post: {released:?}"));
                }
                if self.cfg.platform.as_deref() == Some("windows")
                    && mode == Mode::Background
                    && e == "off_target_window"
                    && let Some(hint) = refusal_hint(&events)
                {
                    self.refusals.push(InputRefusal {
                        cmd_id: c.cmd_id.clone(),
                        hint,
                    });
                }
                Err(e)
            }
        }
    }

    /// The next moment of what runs: None while it is not over.
    fn carry_on(&mut self, acting: Acting) -> Option<Result<Value, String>> {
        let outcome = match acting {
            Acting::Stroke { mut events, mut due } => {
                if Instant::now() >= due {
                    // Everything until the next rest, and more when it is late.
                    let mut now = Vec::new();
                    while let Some(e) = events.pop_front() {
                        match e {
                            plan::PlannedEvent::Sleep { ms } => {
                                due += Duration::from_millis(ms);
                                if due > Instant::now() {
                                    break;
                                }
                            }
                            e => now.push(e),
                        }
                    }
                    if let Err(e) = self.b.input.post(&now, self.mode(), self.binding()) {
                        self.release_input();
                        return Some(Err(e));
                    }
                }
                if !events.is_empty() {
                    self.acting = Some(Acting::Stroke { events, due });
                    return None;
                }
                Ok(json!({ "via": "hid-events" }))
            }
            Acting::Asked {
                cmd_id,
                due,
                done,
                late,
            } => match (self.drawn.take_if(|(id, _)| *id == cmd_id), late) {
                (Some((_, Some(error))), _) => Err(error),
                (Some(_), _) => Ok(done),
                (None, _) if Instant::now() < due => {
                    self.acting = Some(Acting::Asked {
                        cmd_id,
                        due,
                        done,
                        late,
                    });
                    return None;
                }
                (None, Some(why)) => Err(why.into()),
                (None, None) => Ok(done),
            },
            Acting::React(mut r) => {
                let outcome = if Instant::now() >= r.due {
                    self.react(&mut r)
                } else {
                    None
                };
                let Some(outcome) = outcome else {
                    self.acting = Some(Acting::React(r));
                    return None;
                };
                let keys: Vec<String> = r.held.drain(..).map(|(k, _)| k).collect();
                for k in keys {
                    let _ = self.react_post(&Line::Release { key: k }, &r.mapping);
                }
                outcome.map(|why| json!({ "via": "react", "react": r.report(self.now(), &why) }))
            }
        };
        Some(outcome)
    }

    fn begin_react(&mut self, spec: Reflex, mapping: Mapping, mode: Mode) -> Result<Value, String> {
        if !spec.fits(mapping.frame) {
            return Err("bad_command: react watches a place outside the frame".into());
        }
        if mode == Mode::DryRun {
            return Ok(json!({ "via": "dry-run" }));
        }
        if !(mode == Mode::Drive || self.cfg.own_screen) || !self.behind_an_app() {
            return Err("bad_command: react needs drive mode here".into());
        }
        let windows = self.b.capture.windows();
        let (display, bounds) = self.look_at(&windows)?;
        let whole = privacy::plan_capture(&self.cfg.scope, bounds, &windows)
            .map_err(|_| "react needs the screen: the app has no window to watch")?;
        let area = spec.area();
        let (sx, sy) = (
            mapping.region[2] / mapping.frame[0] as f64,
            mapping.region[3] / mapping.frame[1] as f64,
        );
        let region = [
            mapping.region[0] + area.x as f64 * sx,
            mapping.region[1] + area.y as f64 * sy,
            area.w as f64 * sx,
            area.h as f64 * sy,
        ];
        let now = self.now();
        self.acting = Some(Acting::React(Box::new(React {
            end: now + spec.seconds as f64,
            counts: vec![0; spec.rules.len()],
            player: Player::new(spec),
            mapping,
            area,
            display,
            plan: privacy::CapturePlan { region, ..whole },
            start: now,
            front: self.desktop.as_mut().map(|d| d().1),
            front_at: now,
            held: Vec::new(),
            delays: Vec::new(),
            looks: 0,
            due: Instant::now(),
        })));
        Ok(Value::Null)
    }

    /// One look of a `react` line: why it ended, or None to go on.
    fn react(&mut self, r: &mut React) -> Option<Result<String, String>> {
        r.due = Instant::now() + LOOK_EVERY;
        let now = self.now();
        if now >= r.end {
            return Some(Ok("time is up".into()));
        }
        if now - r.front_at > 0.1 {
            r.front_at = now;
            if self.desktop.as_mut().map(|d| d().1) != r.front {
                return Some(Ok("another app came to the front".into()));
            }
        }
        let over: Vec<String> = r.held.iter().filter(|h| h.1 <= now).map(|h| h.0.clone()).collect();
        r.held.retain(|h| h.1 > now);
        for key in over {
            if let Err(e) = self.react_post(&Line::Release { key }, &r.mapping) {
                return Some(Err(e));
            }
        }
        let size = [r.area.w as u32, r.area.h as u32];
        let rgb = match self.b.capture.look(r.display, &r.plan, size) {
            Ok(rgb) => rgb,
            Err(e) => return Some(Err(format!("react lost the screen: {e}"))),
        };
        r.looks += 1;
        let picture = Picture {
            rgb,
            width: size[0] as usize,
            height: size[1] as usize,
            x0: r.area.x,
            y0: r.area.y,
        };
        for (rule, act) in r.player.step(&picture, now, self.now()) {
            let line = match act {
                Act::Stop => return Some(Ok(format!("stop rule {} held", rule + 1))),
                Act::Press(k) => Line::Press { keys: vec![k] },
                Act::Hold(key, ms) => {
                    let until = self.now() + ms as f64 / 1000.0;
                    if let Some(h) = r.held.iter_mut().find(|h| h.0 == key) {
                        h.1 = until;
                        r.counts[rule] += 1;
                        continue;
                    }
                    r.held.push((key.clone(), until));
                    Line::Hold { key }
                }
                Act::Click(x, y) => Line::Click {
                    x,
                    y,
                    button: lines::Button::Left,
                    count: 1,
                },
            };
            if let Err(e) = self.react_post(&line, &r.mapping) {
                return Some(Err(e));
            }
            r.counts[rule] += 1;
            r.delays.push((self.now() - now) * 1000.0);
        }
        None
    }

    fn react_post(&mut self, line: &Line, mapping: &Mapping) -> Result<(), String> {
        let events = plan::plan(line, mapping)?;
        self.refuse_own_windows(&events)?;
        self.refuse_reserved(&events)?;
        let posted = self.b.input.post(&events, self.mode(), self.binding());
        if posted.is_err() {
            self.release_input();
        }
        posted.map(|_| ())
    }

    /// Colleo's own windows are the user's alone: the agent never clicks its
    /// own confirmation or types into its own settings.
    fn refuse_own_windows(&self, events: &[plan::PlannedEvent]) -> Result<(), String> {
        use plan::PlannedEvent as E;
        for e in events {
            match e {
                E::MouseMove { x, y } => {
                    if self.own_windows.iter().any(|r| within(r, *x, *y)) {
                        return Err("bad_command: that is Colleo's own window, which only the user may use".into());
                    }
                }
                E::KeyDown { .. } | E::Unicode { .. } if self.own_focus => {
                    return Err("bad_command: Colleo's own window has the keyboard; click in the app first".into());
                }
                _ => {}
            }
        }
        Ok(())
    }

    /// Let go of every key and button the agent holds (drive mode), as a stop
    /// does: a held mouse button goes back to where it went down first.
    /// Returns the names released; a failure is logged, never fatal.
    pub fn release_input(&mut self) -> Vec<String> {
        self.release(true)
    }

    fn release(&mut self, back: bool) -> Vec<String> {
        if self.mode().posts_nothing() {
            return Vec::new();
        }
        let res = if back {
            self.b.input.let_go()
        } else {
            self.b.input.release_all()
        };
        match res {
            Ok(names) => names,
            Err(e) => {
                self.log.push(format!("release failed: {e}"));
                Vec::new()
            }
        }
    }

    /// The OS user-input monitor, polled between brain messages and before
    /// every command.
    pub fn set_user_monitor(&mut self, monitor: UserMonitor) {
        self.monitor = Some(monitor);
    }

    /// Feed everything the user did since the last poll to the session.
    /// Returns the strongest decision (KillAll over Interrupt over Ignore).
    pub fn poll_user(&mut self) -> Result<Decision, String> {
        let events = match self.monitor.as_mut() {
            Some(m) => m(),
            None => return Ok(Decision::Ignore),
        };
        let mut strongest = Decision::Ignore;
        for e in events {
            match self.on_user_event(e)? {
                Decision::KillAll => strongest = Decision::KillAll,
                Decision::Interrupt if strongest == Decision::Ignore => strongest = Decision::Interrupt,
                _ => {}
            }
        }
        Ok(strongest)
    }

    /// `open "name"`: no input events. A session with a target app opens only
    /// that app (`Notepad` is `notepad.exe`). Dry-run plans it. Without an
    /// opener (the headless clients) acting says so instead of acknowledging it.
    fn open(&mut self, name: &str) -> Result<Value, String> {
        let app = |s: &str| s.trim().to_lowercase().trim_end_matches(".exe").to_string();
        if let CaptureScope::Private { name: target, .. } = &self.cfg.scope
            && app(name) != app(target)
        {
            return Err("off_target_app".into());
        }
        if self.mode() == Mode::DryRun {
            return Ok(json!({ "via": "dry-run", "planned": ["open"] }));
        }
        let Some(opener) = self.opener.as_mut() else {
            return Err("bad_command: this client cannot open apps or folders yet".into());
        };
        let (kind, opened) = opener(name)?;
        let mut observed = json!({ "via": "workspace", "open": kind });
        if self.cfg.own_screen {
            // It is in front there; "app" would tell the model that it stays behind.
            return Ok(json!({ "via": "workspace" }));
        }
        if let Some(opened) = opened.filter(|_| self.mode() == Mode::Drive) {
            observed["opened_app"] = json!(opened);
        }
        Ok(observed)
    }

    fn run_element(&mut self, c: &WireCommand, line: &Line) -> Result<Value, String> {
        let target = self.binding().ok_or("no_target_app")?;
        let r = c.element.as_ref().ok_or("bad_command: element line without a table")?;
        let n = match line {
            Line::PressElement { n } | Line::TypeElement { n, .. } | Line::FocusElement { n } => *n,
            _ => unreachable!(),
        };
        if n != r.n {
            return Err("bad_command: element id differs from the table reference".into());
        }
        let (_, table) = self.tables.iter().find(|(t, _)| *t == r.table).ok_or("stale_target")?;
        let el = table.iter().find(|e| e.n == Some(n)).cloned().ok_or("stale_target")?;
        // Re-read: the element must still be there with the same role, name and frame.
        let m = self.frames.back().map(|(_, m)| *m).ok_or("no_frame_mapping")?;
        let tree = self.b.ax.tree(target, m.region, m.frame)?;
        let (now, _) = privacy::element_table(&tree, target, m.frame);
        let same = |e: &AxElement| {
            e.role == el.role
                && (
                    e.title.as_ref(),
                    e.label.as_ref(),
                    e.placeholder.as_ref(),
                    e.id.as_ref(),
                ) == (
                    el.title.as_ref(),
                    el.label.as_ref(),
                    el.placeholder.as_ref(),
                    el.id.as_ref(),
                )
                && (e.x - el.x).abs() <= 1
                && (e.y - el.y).abs() <= 1
                && (e.w - el.w).abs() <= 1
                && (e.h - el.h).abs() <= 1
        };
        let current = now.into_iter().find(same).ok_or("stale_target")?;
        let by_hand = self.behind_an_app();
        let writes = matches!(current.role.as_str(), "field" | "document" | "terminal");
        let action = match line {
            // An entry's own action is what Return does there: a press only goes into it.
            Line::PressElement { .. } if by_hand && writes => AxAction::Focus,
            Line::PressElement { .. } => AxAction::Press,
            Line::FocusElement { .. } => AxAction::Focus,
            Line::TypeElement { text, .. } => AxAction::Insert(text.clone()),
            _ => unreachable!(),
        };
        if current.enabled == Some(false) && action != AxAction::Focus {
            return Err("element_disabled".into());
        }
        // Background mode must not steal foreground focus (#747): a Focus
        // action (or Press on a text field, which focuses) is refused
        // recoverably so the planner can use coordinates or ask for Drive.
        // Dry-run above already planned it without posting anything.
        if self.mode() == Mode::Background
            && !self.cfg.own_screen
            && (matches!(action, AxAction::Focus)
                || (matches!(action, AxAction::Press)
                    && matches!(current.role.as_str(), "field" | "combobox" | "document")))
        {
            return Err(
                "background_focus: focusing would steal the foreground in Background mode; use coordinates or Drive mode"
                    .into(),
            );
        }
        let read_back = json!({ "role": current.role, "title": current.title, "label": current.label });
        if self.mode() == Mode::DryRun {
            let verb = match action {
                AxAction::Press => "press",
                AxAction::Focus => "focus",
                AxAction::Insert(_) => "insert",
            };
            return Ok(json!({ "via": "dry-run", "planned": [format!("ax {verb} #{n}")], "element": read_back }));
        }
        if self.typing_there() {
            return Err(USERS_SCREEN.into());
        }
        let mut outcome = match self.b.ax.act(target, &current, &action) {
            Ok(via) => json!({ "via": via }),
            Err(why) if why == "stale_target" || !by_hand => return Err(why),
            Err(_) if c.ax_only == Some(true) => return Err("ax_focus_failed".into()),
            // Pointer and keys need the whole screen here.
            Err(why) if self.mode() != Mode::Drive && !self.cfg.own_screen => return Err(why),
            Err(_) => self.by_hand(c, target, &current, action)?,
        };
        if let Some(o) = outcome.as_object_mut() {
            o.insert("element".into(), read_back);
        }
        Ok(outcome)
    }

    /// An element without the accessibility action: a click in its middle, and
    /// for `type` the keys, once the app is the one that gets them.
    fn by_hand(
        &mut self,
        c: &WireCommand,
        target: TargetBinding,
        e: &AxElement,
        action: AxAction,
    ) -> Result<Value, String> {
        let c = WireCommand {
            element: None,
            frame_seq: self.frames.back().map(|(seq, _)| *seq),
            ..c.clone()
        };
        let click = Line::Click {
            x: e.x + e.w / 2,
            y: e.y + e.h / 2,
            button: lines::Button::Left,
            count: 1,
        };
        let AxAction::Insert(text) = action else {
            return self.run_line(&c, click);
        };
        let focused = self.b.ax.act(target, e, &AxAction::Focus).is_ok();
        if !focused || !self.in_front(target) {
            self.run_line(&c, click)?;
            let until = Instant::now() + FRONT_WITHIN;
            while !self.in_front(target) {
                if Instant::now() > until {
                    return Err("off_target_element".into());
                }
                std::thread::sleep(Duration::from_millis(30));
            }
        }
        self.run_line(&c, Line::Type { text })
    }

    fn in_front(&mut self, app: TargetBinding) -> bool {
        self.desktop.as_mut().is_some_and(|d| d().1 == Some(app))
    }

    /// Feed one user input event from the OS monitor. Esc twice stops the
    /// session for good; other user input NACKs what is in flight.
    ///
    /// Takeover follows the macOS client: it applies while commands are in
    /// flight, the agent holds a key or button or (in the app) the brain
    /// thinks about the task, and not in background or
    /// guide mode (the user keeps working elsewhere there). Esc twice applies
    /// in every mode. Both let go of whatever the agent holds.
    pub fn on_user_event(&mut self, e: UserEvent) -> Result<Decision, String> {
        let interrupts = !matches!(self.mode(), Mode::Background | Mode::Guide);
        if e.tag != safety::EVENT_TAG {
            self.last_input = Some(Instant::now());
        }
        let elsewhere = self.takeover_pending || self.on_paper || self.off_screen;
        let running = !self.queue.is_empty() || !self.b.input.held().is_empty();
        let busy = interrupts && !elsewhere && (self.planning || running);
        let d = self.arbiter.observe(e, busy);
        if e.kind == (safety::UserEventKind::KeyDown { escape: true })
            && e.tag != safety::EVENT_TAG
            && d != Decision::KillAll
        {
            self.tell(Feed::Escape);
        }
        self.end_run(d)
    }

    fn end_run(&mut self, d: Decision) -> Result<Decision, String> {
        let scope = match d {
            Decision::Ignore => return Ok(d),
            Decision::Interrupt => NackScope::UserInput,
            Decision::KillAll => {
                self.stopped = true;
                NackScope::Escape
            }
        };
        let released = self.release_input();
        self.wake = None;
        self.acting = None;
        let cmd_ids: Vec<String> = self.queue.drain(..).map(|c| c.cmd_id).collect();
        let at = self.now();
        self.finished.extend(cmd_ids.iter().map(|id| CommandResult {
            cmd_id: id.clone(),
            ok: false,
            at,
            error: Some("bad_command: interrupted by the user".into()),
            observed: None,
        }));
        let nack = InputNack {
            scope,
            cmd_ids,
            released,
        };
        self.planning = false;
        self.takeover_pending = self.cfg.ui.is_some() && d == Decision::Interrupt;
        self.send(ev::INPUT_NACK, &nack)?;
        self.send_results()?;
        self.tell(Feed::User(d));
        if d == Decision::KillAll {
            self.takeover = false;
            self.takeover_allowed = false;
        }
        Ok(d)
    }

    /// `client.state` with the pointer and held keys. `frontmost` is the
    /// frontmost app instance; only the target's name is ever sent.
    pub fn send_state(
        &mut self,
        held: Vec<String>,
        pointer: Point,
        frontmost: Option<TargetBinding>,
    ) -> Result<(), String> {
        let state = ClientState {
            held,
            frontmost_app: privacy::frontmost_for_wire(frontmost, &self.cfg.scope),
            pointer,
            drive_consent: (self.cfg.mode == Mode::Drive).then_some(self.cfg.drive_consent),
            ax_focus: None,
        };
        self.send(ev::CLIENT_STATE, &state)
    }

    /// The CLI prints these once at exit, after releasing input.
    pub fn refusal_hints(&self) -> impl Iterator<Item = String> + '_ {
        self.refusals.iter().map(|r| format!("{}: {}", r.cmd_id, r.hint))
    }
}

/// Exit, an error or a panic: never leave a key or button down.
impl<T: Transport> Drop for Client<T> {
    fn drop(&mut self) {
        let _ = self.release_input();
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_refusal_hint_needs_one_unambiguous_input_family() {
        use crate::lines::parse;
        use crate::plan::plan;
        let m = Mapping {
            region: [0.0, 0.0, 10.0, 10.0],
            frame: [10, 10],
        };
        let planned = |l: &str| plan(&parse(l).unwrap(), &m).unwrap();
        assert_eq!(refusal_hint(&planned("click 1 1")), Some(POINTER_REFUSAL_HINT));
        assert_eq!(refusal_hint(&planned(r#"type "x""#)), Some(KEYBOARD_REFUSAL_HINT));
        assert_eq!(refusal_hint(&planned("press a")), Some(KEYBOARD_REFUSAL_HINT));
        assert_eq!(refusal_hint(&planned("wait 10")), None, "sleeps only");
        assert_eq!(refusal_hint(&[]), None, "nothing to post");
        let mixed = [planned("click 1 1"), planned("press a")].concat();
        assert_eq!(refusal_hint(&mixed), None, "both families: no guess");
    }
}
