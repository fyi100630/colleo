//! One client process behind an app's user interface.
//!
//! The headless runner takes one request and exits. An app stays: it keeps a
//! session open, shows what the brain says and sends what the user answers.
//! The interface is another program (the Ubuntu window is Python and GTK), so
//! the two talk in JSON lines: operations on stdin, events on stdout. This
//! side keeps everything that must not depend on the interface: capture and
//! its Private-mode guard, the consent gate, the mode gate, input, Esc twice
//! and the owner proof. The interface only shows and answers.
//!
//! Operations: `hello` (open a session), `consent`, `text`, `send` (one of
//! [`USER_EVENTS`]), `audio`, `stop`, `windows`, `screens`, `watch`, `preview`, `quit`.
//! End of input is `quit`: an interface that dies takes the session with it.

use std::io::BufRead;
use std::rc::Rc;
use std::sync::mpsc::{Receiver, RecvTimeoutError, channel};
use std::time::{Duration, Instant};

use serde::Deserialize;
use serde_json::{Value, json};

use crate::backend::Backends;
use crate::consent::{self, Gate};
use crate::disclosure;
use crate::fakes;
use crate::owner;
use crate::privacy::{CaptureScope, TargetBinding};
use crate::protocol::{DEFAULT_BRAIN_URL, Mode, ev};
use crate::safety::{ConfirmPolicy, Decision};
use crate::session::{Client, ClientConfig, Desktop, Feed, LendHands, Opener, Ui, UserMonitor};
use crate::transport::{Transport, WsTransport};

/// What the interface may send to the brain as it is. Everything else a
/// client says (frames, command results, element tables, state, the session
/// itself) comes only from this side.
pub const USER_EVENTS: [&str; 24] = [
    ev::INPUT_AUDIO_END,
    ev::TASK_ACTIVATE,
    ev::TASK_DISMISS,
    ev::TASK_FINISH,
    ev::CONFIRM_REPLY,
    ev::DECISION_REPLY,
    ev::CLARIFY_REPLY,
    ev::TAKEOVER_REPLY,
    ev::TAKEOVER_SET,
    ev::TASK_PAUSE,
    ev::TASK_RESUME,
    ev::SPEECH_RESULT,
    ev::JUDGE_REPLY,
    ev::SETTINGS_STATE,
    ev::PLAN_SET,
    ev::PLAN_REPLY,
    ev::TEAM_COMMAND,
    ev::LIVE_START,
    ev::LIVE_STOP,
    ev::MEMORY_SET,
    ev::ROUTINES_SET,
    ev::ANSWER_INSERT,
    ev::DRAW_EVENT,
    ev::BROWSER_INPUT,
];

/// The ones after which the agent may act again following a stop.
const STARTS_WORK: [&str; 5] = [
    ev::TASK_ACTIVATE,
    ev::TASK_RESUME,
    ev::PLAN_REPLY,
    ev::LIVE_START,
    ev::ANSWER_INSERT,
];

/// The live preview's pictures, small in the corner and enlarged.
const PEEK_EVERY: Duration = Duration::from_millis(100);
/// Drawings follow their element, looked at this often.
const FOLLOW_EVERY: Duration = Duration::from_millis(125);
const PEEK_LARGE: Duration = Duration::from_millis(45);
/// Between frames while something looks at the screen.
const FRAME_EVERY: Duration = Duration::from_millis(500);
/// While a phone has the mouse: twelve pictures a second.
const HANDS_EVERY: Duration = Duration::from_millis(83);
/// After a command, so the brain sees its result soon.
const FRAME_AFTER_COMMAND: Duration = Duration::from_millis(120);
const STATE_EVERY: Duration = Duration::from_millis(250);
const CONNECT_WAIT: Duration = Duration::from_secs(5);

fn yes() -> bool {
    true
}

/// How the user set the app up: the first operation of a session.
#[derive(Debug, Clone, Deserialize)]
pub struct Hello {
    /// The interface's number for this session, given back in `closed`: the end
    /// of the one before can still be on its way when the next begins.
    #[serde(default)]
    pub n: u64,
    #[serde(default = "default_brain")]
    pub brain: String,
    pub mode: Mode,
    /// The one app this session sees and acts in (Private mode).
    #[serde(default)]
    pub private: Option<String>,
    /// What to call it, when `private` is `pid:N`.
    #[serde(default)]
    pub private_name: Option<String>,
    /// The user turned Drive on after the app said what it means.
    #[serde(default)]
    pub drive_consent: bool,
    #[serde(default)]
    pub takeover: bool,
    #[serde(default = "yes")]
    pub confirmations: bool,
    #[serde(default = "yes")]
    pub app_notes: bool,
    /// The app bound a system shortcut that stops the agent, for desktops
    /// that offer no other way (GNOME on Wayland before 48).
    #[serde(default)]
    pub stop_key: bool,
    /// Specs the interface's settings bring in besides what the brain reports:
    /// who takes over a chore, a live voice model. Named before the first frame.
    #[serde(default)]
    pub also: Vec<String>,
    /// Capabilities the interface has a screen for.
    #[serde(default)]
    pub capabilities: Vec<String>,
    /// The first look, before the user agreed to anything: a dry run that sees
    /// a fixed picture instead of this computer, with a brain that sends to nobody.
    #[serde(default)]
    pub look: bool,
    /// Paired phones may control this computer: a desktop that asks for the
    /// pointer asks now, while someone is there to answer.
    #[serde(default)]
    pub hands: bool,
    /// The virtual colleague this session works for, beside the user's own.
    #[serde(default)]
    pub colleague: Option<String>,
    /// Background on a screen of Colleo's own, where nothing of the user's is
    /// and the pointer and the keyboard are real ones (Linux).
    #[serde(default)]
    pub own_screen: bool,
    /// The apps on that screen may use the user's unlocked keyring. The user's choice, off at first.
    #[serde(default)]
    pub own_keyring: bool,
}

fn default_brain() -> String {
    DEFAULT_BRAIN_URL.into()
}

/// The capabilities an interface may claim. The others (ax.query,
/// ax.elements, takeover) are this side's to decide.
const UI_CAPABILITIES: [&str; 10] = [
    "live",
    "voice.out",
    "draw",
    "draw.visible",
    "task.pause",
    "task.steer",
    "plan",
    "team",
    "team.desk",
    "judge",
];

impl Hello {
    /// Why this session may not start, in words for the user.
    pub fn refusal(&self) -> Option<&'static str> {
        if self.look && (self.mode != Mode::DryRun || self.private.is_some()) {
            return Some("A first look is a dry run and shares no app.");
        }
        match self.mode {
            Mode::Drive if !self.drive_consent => {
                Some("Drive uses your real mouse and keyboard, so turn it on in Settings first.")
            }
            _ if self.own_screen && (self.mode != Mode::Background || self.private.is_some()) => {
                Some("Colleo's own screen is for Background, with every app that is opened there.")
            }
            Mode::Background if self.private.is_none() && !self.own_screen => {
                Some("Background works inside one app. Choose the app first.")
            }
            _ => None,
        }
    }
}

#[derive(Debug, Clone, Deserialize)]
#[serde(tag = "op", rename_all = "snake_case")]
pub enum Op {
    Hello(Hello),
    Consent {
        ok: bool,
    },
    Text {
        text: String,
        #[serde(default)]
        replay: bool,
    },
    Send {
        kind: String,
        #[serde(default)]
        data: Value,
        /// Commands may run again, also after an earlier stop.
        #[serde(default)]
        go: bool,
    },
    /// Base64 PCM16 24 kHz mono.
    Audio {
        pcm: String,
    },
    Stop,
    /// Where the app's own windows are, and whether one has the keyboard.
    Windows {
        rects: Vec<[f64; 4]>,
        #[serde(default)]
        focused: bool,
        /// The parts of the screen its windows cover: a full-screen frame shows
        /// what is behind them where the desktop allows that ([`hidden`]).
        #[serde(default)]
        hide: Vec<[f64; 4]>,
    },
    /// A drawing is up, or why it was refused.
    Drawn {
        cmd_id: String,
        #[serde(default)]
        error: Option<String>,
    },
    /// The commands whose drawings follow an element.
    Follow {
        cmds: Vec<String>,
    },
    /// The user takes the mouse and keyboard back from their phone.
    StopHands,
    /// The displays the user set aside, in global points: the agent neither sees nor uses them.
    Screens {
        reserved: Vec<[f64; 4]>,
    },
    /// The colleague at the front screen has the user's permission to use it.
    Front {
        on: bool,
    },
    /// Keep sending frames while nothing runs (a call, a phone that watches).
    Watch {
        on: bool,
    },
    /// Pictures of the shared app for the live preview, more of them when it is large.
    Preview {
        on: bool,
        #[serde(default)]
        large: bool,
    },
    /// Which apps are left on Colleo's own screen that the user can not open
    /// meanwhile; with `close`, end those of them, which the user agreed to.
    Kept {
        #[serde(default)]
        close: Vec<u32>,
    },
    Quit,
}

/// Answers [`Op::Kept`] with an event of its own.
pub type Kept = Box<dyn FnMut(Vec<u32>)>;

/// The OS side of one app session.
pub struct Parts {
    pub backends: Backends,
    pub target: Option<TargetBinding>,
    pub monitor: UserMonitor,
    pub opener: Option<Opener>,
    pub desktop: Option<Desktop>,
    /// The real pointer can be lent to a Background task.
    pub takeover: bool,
    /// System input for the user's own paired phone.
    pub hands: Option<LendHands>,
    /// Colleo's own screen, with what is left open there.
    pub kept: Option<Kept>,
}

static HIDDEN: std::sync::Mutex<Vec<[f64; 4]>> = std::sync::Mutex::new(Vec::new());

/// Where the interface's own windows are, for a capture that leaves them out.
pub fn hidden() -> Vec<[f64; 4]> {
    HIDDEN.lock().unwrap_or_else(|e| e.into_inner()).clone()
}

/// Builds the OS side for `hello`, or says why it can not.
pub type Build = fn(&Hello) -> Result<Parts, String>;

type Emit = Rc<dyn Fn(Value)>;

pub fn main(client_name: &str, build: Build) -> i32 {
    let (tx, rx) = channel();
    std::thread::spawn(move || {
        for line in std::io::stdin().lock().lines() {
            let Ok(line) = line else { break };
            if !line.trim().is_empty()
                && tx
                    .send(serde_json::from_str::<Op>(&line).map_err(|e| e.to_string()))
                    .is_err()
            {
                return;
            }
        }
        // Dropping the sender is the quit. A start that waits for the user in
        // a dialog of the desktop does not hear it, so nothing outlives the
        // interface by more than this.
        drop(tx);
        std::thread::sleep(std::time::Duration::from_secs(4));
        std::process::exit(0);
    });
    serve(client_name, build, Rc::new(rx), Rc::new(|v: Value| print(&v)));
    0
}

/// One event for the interface. When it is gone nothing reads this, and the
/// closed stdin ends the session next.
pub fn print(v: &Value) {
    use std::io::Write;
    let mut out = std::io::stdout().lock();
    let _ = writeln!(out, "{v}").and_then(|()| out.flush());
}

type Ops = Rc<Receiver<Result<Op, String>>>;

/// Sessions one after another, until `quit`.
fn serve(client_name: &str, build: Build, ops: Ops, emit: Emit) {
    let mut next: Option<Hello> = None;
    loop {
        let hello = match next.take() {
            Some(h) => h,
            None => match ops.recv() {
                Ok(Ok(Op::Hello(h))) => h,
                Ok(Ok(Op::Quit)) | Err(_) => return,
                Ok(Ok(_)) => continue, // nothing is open
                Ok(Err(e)) => {
                    emit(json!({ "event": "log", "text": format!("bad operation: {e}") }));
                    continue;
                }
            },
        };
        match open(client_name, build, &hello, &ops, &emit) {
            Ok(End::Quit) => return,
            Ok(End::Again(h)) => next = Some(*h),
            Err(why) => emit(json!({ "event": "closed", "error": why, "n": hello.n })),
        }
    }
}

/// None of this computer: no screen, no apps, no input, no watching the user.
fn nothing() -> Parts {
    Parts {
        backends: fakes::backends(None).0,
        target: None,
        monitor: Box::new(Vec::new),
        opener: None,
        hands: None,
        desktop: None,
        takeover: false,
        kept: None,
    }
}

#[derive(Debug)]
pub enum End {
    Quit,
    Again(Box<Hello>),
}

fn open(client_name: &str, build: Build, hello: &Hello, ops: &Ops, emit: &Emit) -> Result<End, String> {
    if let Some(why) = hello.refusal() {
        return Err(why.into());
    }
    let parts = if hello.look { nothing() } else { build(hello)? };
    let transport = WsTransport::connect(&hello.brain, CONNECT_WAIT)?;
    let token = owner::from_env(&hello.brain);
    session(
        client_name,
        hello,
        parts,
        transport,
        token,
        consent::default_path(),
        ops,
        emit,
    )
}

#[allow(clippy::too_many_arguments)]
fn session<T: Transport>(
    client_name: &str,
    hello: &Hello,
    parts: Parts,
    transport: T,
    token: Option<String>,
    consent_file: Option<std::path::PathBuf>,
    ops: &Ops,
    emit: &Emit,
) -> Result<End, String> {
    let mut cfg = ClientConfig::new(client_name);
    let verified = token.is_some();
    cfg.owner_token = token;
    cfg.mode = hello.mode;
    cfg.drive_consent = hello.drive_consent;
    cfg.confirm = ConfirmPolicy::Ask;
    cfg.own_screen = hello.own_screen;
    cfg.ui = Some(Ui {
        capabilities: hello
            .capabilities
            .iter()
            .filter(|c| UI_CAPABILITIES.contains(&c.as_str()))
            .cloned()
            .collect(),
        takeover: hello.takeover && parts.takeover,
        app_notes: hello.app_notes,
        confirmations: hello.confirmations,
        colleague: hello.colleague.clone(),
    });
    if let Some(name) = hello.private_name.as_ref().or(hello.private.as_ref()) {
        cfg.scope = CaptureScope::Private {
            display: 1,
            binding: parts.target.ok_or_else(|| format!("{name} is not open"))?,
            name: name.clone(),
        };
    }
    let mut c = Client::new(cfg, transport, parts.backends);
    c.set_user_monitor(parts.monitor);
    let kept = parts.kept;
    if let Some(h) = parts.hands {
        c.set_hands(h);
    }
    if let Some(o) = parts.opener {
        c.set_opener(o);
    }
    if let Some(d) = parts.desktop {
        c.set_desktop(d);
    }
    let created = c.start(CONNECT_WAIT)?;
    // Before the first frame, the user accepts who receives it.
    let mut recipients = disclosure::recipients(&created, &disclosure::env_base_url);
    disclosure::also(&mut recipients, &hello.also, &disclosure::env_base_url);
    recipients.extend(disclosure::brain_recipient(&hello.brain));
    if hello.look && !recipients.is_empty() {
        return Err("The first look needs a brain that sends nothing anywhere.".into());
    }
    let again = Rc::new(std::cell::RefCell::new(None));
    let ask = {
        let (ops, emit, names, again) = (ops.clone(), emit.clone(), recipients.clone(), again.clone());
        Box::new(move |question: &str| {
            emit(json!({ "event": "consent", "recipients": names, "question": question }));
            loop {
                match ops.recv() {
                    Ok(Ok(Op::Consent { ok })) => return Some(if ok { "y" } else { "n" }.to_string()),
                    Ok(Ok(Op::Hello(h))) => {
                        *again.borrow_mut() = Some(End::Again(Box::new(h)));
                        return Some("n".into());
                    }
                    Ok(Ok(Op::Quit)) | Err(_) => {
                        *again.borrow_mut() = Some(End::Quit);
                        return None;
                    }
                    Ok(_) => {} // nothing is sent before the answer
                }
            }
        })
    };
    let checked = {
        let mut log = |text: String| emit(json!({ "event": "log", "text": text }));
        Gate::new(consent_file, false, ask).check(&recipients, &mut log)
    };
    if let Err(why) = checked {
        return match again.borrow_mut().take() {
            Some(end) => Ok(end),
            None => Err(why),
        };
    }
    emit(json!({
        "event": "ready", "session": created.session, "brain": created.brain, "verified": verified,
        "provider": created.provider, "decider": created.decider, "stt": created.stt,
        "voice_local": created.voice_local, "recipients": recipients,
        "target_pid": c.binding().map(|b| b.pid),
        "takeover": c.cfg.ui.as_ref().is_some_and(|u| u.takeover) && hello.mode == Mode::Background,
    }));
    run(&mut c, ops, emit, kept)
}

/// The loop's own state.
struct Loop {
    /// A task runs or was just asked for.
    busy: bool,
    live: bool,
    watch: bool,
    /// What the brain says about pictures: it knows when nothing looks at them.
    wanted: Option<bool>,
    /// How often the preview wants a picture.
    preview: Option<Duration>,
    next_peek: Instant,
    next_follow: Instant,
    /// Where the followed elements were at the last look.
    places: Vec<(String, Option<[f64; 4]>)>,
    next_frame: Instant,
    next_state: Instant,
    /// The last capture problem, said once.
    problem: Option<String>,
    kept: Option<Kept>,
}

fn run<T: Transport>(c: &mut Client<T>, ops: &Ops, emit: &Emit, kept: Option<Kept>) -> Result<End, String> {
    let now = Instant::now();
    let mut l = Loop {
        busy: false,
        live: false,
        watch: false,
        wanted: None,
        preview: None,
        next_peek: now,
        next_follow: now,
        places: Vec::new(),
        next_frame: now,
        next_state: now,
        problem: None,
        kept,
    };
    loop {
        loop {
            match ops.recv_timeout(Duration::ZERO) {
                Ok(Ok(op)) => {
                    if let Some(end) = l.operate(c, op, emit)? {
                        return Ok(end);
                    }
                }
                Ok(Err(e)) => emit(json!({ "event": "log", "text": format!("bad operation: {e}") })),
                Err(RecvTimeoutError::Timeout) => break,
                Err(RecvTimeoutError::Disconnected) => return Ok(End::Quit),
            }
        }
        c.poll_user()?;
        c.pump(Duration::from_millis(
            if l.looking() || l.preview.is_some() || c.has_hands() {
                15
            } else {
                40
            },
        ))?;
        for f in c.take_feed() {
            l.hear(&f);
            emit(wire(f));
        }
        let now = Instant::now();
        if c.underway() {
            // A stroke and a `react` line need every moment.
            l.next_frame = l.next_frame.max(now + FRAME_AFTER_COMMAND);
            l.next_peek = l.next_peek.max(now + PEEK_EVERY);
        }
        let wanted = c.screen_wanted();
        l.wanted = wanted;
        if (l.looking() || c.has_hands()) && now >= l.next_frame {
            l.frame(c, emit);
            if c.has_hands() {
                l.next_frame = now + HANDS_EVERY;
            } else if let Some(pace) = c.screen_pace() {
                l.next_frame = l.next_frame.max(now + pace);
            }
        }
        if let Some(every) = l.preview
            && now >= l.next_peek
        {
            // What is wrong with a frame is said by the frames that are sent.
            if let Ok(Some(p)) = c.peek() {
                emit(json!({
                    "event": "peek", "jpeg": base64(&p.jpeg), "region": p.region, "window": p.window, "covered": p.covered,
                }));
            }
            l.next_peek = Instant::now() + every;
        }
        if now >= l.next_follow {
            let places = c.followed();
            if !places.is_empty() && places != l.places {
                emit(json!({ "event": "followed", "places": places }));
                l.places = places;
            }
            l.next_follow = Instant::now() + FOLLOW_EVERY;
        }
        if now >= l.next_state {
            c.publish_state()?;
            l.next_state = now + STATE_EVERY;
        }
        for text in c.log.drain(..) {
            emit(json!({ "event": "log", "text": text }));
        }
        // The headless runner prints these at the end; nothing reads them here.
        c.said.clear();
        c.labels.clear();
        c.results.clear();
    }
}

impl Loop {
    fn looking(&self) -> bool {
        self.wanted.unwrap_or(self.busy || self.live || self.watch)
    }

    fn frame<T: Transport>(&mut self, c: &mut Client<T>, emit: &Emit) {
        self.next_frame = Instant::now() + FRAME_EVERY;
        // A frame that fails (a closed window, a portal that ended) is a
        // problem to show, not the end of the session.
        let problem = match c.capture_once() {
            Ok(true) => None,
            Ok(false) => c.log.last().cloned(),
            Err(e) => Some(e),
        };
        if problem != self.problem {
            emit(json!({ "event": "capture", "problem": problem }));
            self.problem = problem;
        }
    }

    fn operate<T: Transport>(&mut self, c: &mut Client<T>, op: Op, emit: &Emit) -> Result<Option<End>, String> {
        match op {
            Op::Quit => return Ok(Some(End::Quit)),
            Op::Hello(h) => return Ok(Some(End::Again(Box::new(h)))),
            Op::Consent { .. } => {}
            Op::Text { text, replay } => {
                if text.trim().is_empty() {
                    return Ok(None);
                }
                c.resume();
                self.busy = true;
                self.frame(c, emit); // the brain plans on a picture of now
                c.send_user(ev::INPUT_TEXT_APPEND, &json!({ "text": text, "replay": replay }))?;
            }
            Op::Send { kind, data, go } => {
                if !USER_EVENTS.contains(&kind.as_str()) || !data.is_object() {
                    emit(json!({ "event": "log", "text": format!("not sent: {kind}") }));
                    return Ok(None);
                }
                if go || STARTS_WORK.contains(&kind.as_str()) || kind == ev::INPUT_AUDIO_END {
                    c.resume();
                    self.busy = true;
                    self.frame(c, emit);
                }
                c.send_user(&kind, &data)?;
            }
            Op::Audio { pcm } => match unbase64(&pcm) {
                Some(pcm) => c.send_audio(&pcm)?,
                None => emit(json!({ "event": "log", "text": "bad audio" })),
            },
            Op::Stop => {
                c.stop()?;
                self.busy = false;
            }
            Op::Windows { rects, focused, hide } => {
                *HIDDEN.lock().unwrap_or_else(|e| e.into_inner()) = hide;
                c.set_own_windows(rects, focused);
            }
            Op::Drawn { cmd_id, error } => c.drawn(cmd_id, error)?,
            Op::Follow { cmds } => c.follow(cmds),
            Op::StopHands => c.stop_hands("Stopped on your Mac.")?,
            // Places of the user's screens, which are none of its own.
            Op::Screens { .. } if c.cfg.own_screen => {}
            Op::Screens { reserved } => c.set_reserved(reserved),
            Op::Front { on } => c.set_colleague_on_screen(on),
            Op::Watch { on } => self.watch = on,
            Op::Kept { close } => {
                if let Some(kept) = &mut self.kept {
                    kept(close);
                }
            }
            Op::Preview { on, large } => self.preview = on.then_some(if large { PEEK_LARGE } else { PEEK_EVERY }),
        }
        Ok(None)
    }

    fn hear(&mut self, f: &Feed) {
        match f {
            Feed::Brain { kind, data } if kind == ev::LABEL_UPDATED => {
                // "Listening" is the brain's resting label.
                self.busy = !matches!(data["label"].as_str(), Some("Listening" | "Paused" | "Stopped"));
            }
            Feed::Brain { kind, data } if kind == ev::LIVE_STATE => self.live = data["on"] == json!(true),
            Feed::Done { .. } => self.next_frame = Instant::now() + FRAME_AFTER_COMMAND,
            Feed::User(Decision::KillAll) => self.busy = false,
            _ => {}
        }
    }
}

fn wire(f: Feed) -> Value {
    match f {
        Feed::Brain { kind, data } => json!({ "event": "brain", "type": kind, "data": data }),
        Feed::Line {
            cmd_id,
            line,
            region,
            frame,
            element,
            covered,
        } => {
            json!({
                "event": "line", "cmd_id": cmd_id, "line": line, "region": region, "frame": frame, "element": element,
                "covered": covered,
            })
        }
        Feed::Done { cmd_id, ok, error } => json!({ "event": "done", "cmd_id": cmd_id, "ok": ok, "error": error }),
        Feed::Hands { name } => json!({ "event": "hands", "name": name }),
        Feed::Voice(pcm) => json!({ "event": "voice", "pcm": base64(&pcm) }),
        Feed::Copy { cmd_id, png } => json!({ "event": "copy", "cmd_id": cmd_id, "png": png }),
        Feed::Escape => json!({ "event": "user", "what": "escape" }),
        Feed::User(d) => {
            json!({ "event": "user", "what": if d == Decision::KillAll { "stop" } else { "interrupt" } })
        }
    }
}

const ALPHABET: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";

fn base64(bytes: &[u8]) -> String {
    let mut out = String::with_capacity(bytes.len().div_ceil(3) * 4);
    for chunk in bytes.chunks(3) {
        let n = chunk.iter().fold(0u32, |n, b| n << 8 | *b as u32) << (8 * (3 - chunk.len()));
        for i in 0..4 {
            out.push(if i <= chunk.len() {
                ALPHABET[(n >> (18 - 6 * i) & 63) as usize] as char
            } else {
                '='
            });
        }
    }
    out
}

fn unbase64(text: &str) -> Option<Vec<u8>> {
    let text = text.trim_end_matches('=').as_bytes();
    let mut out = Vec::with_capacity(text.len() * 3 / 4);
    for chunk in text.chunks(4) {
        if chunk.len() == 1 {
            return None;
        }
        let mut n = 0u32;
        for b in chunk {
            n = n << 6 | ALPHABET.iter().position(|a| a == b)? as u32;
        }
        n <<= 6 * (4 - chunk.len());
        out.extend_from_slice(&n.to_be_bytes()[1..chunk.len()]);
    }
    Some(out)
}

#[cfg(test)]
#[path = "app_tests.rs"]
mod tests;
