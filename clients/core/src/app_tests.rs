//! An app session against a scripted brain in memory, with the fake OS side.

use super::*;
use crate::fakes::{self, FakeHandles};
use crate::media::{self, MediaKind};
use crate::transport::{Incoming, MemTransport, mem_pair};
use std::cell::RefCell;
use std::sync::mpsc::Sender;

const APP: TargetBinding = TargetBinding {
    pid: 4242,
    start_time: 1,
};

struct Rig {
    brain: MemTransport,
    ops: Sender<Result<Op, String>>,
    said: Rc<RefCell<Vec<Value>>>,
    handles: FakeHandles,
    run: Box<dyn FnOnce() -> Result<End, String>>,
}

fn op(v: Value) -> Result<Op, String> {
    serde_json::from_value(v).map_err(|e| e.to_string())
}

fn hello(v: Value) -> Hello {
    match op(v).unwrap() {
        Op::Hello(h) => h,
        other => panic!("{other:?}"),
    }
}

fn rig(h: Value) -> Rig {
    let hello = hello(h);
    let (mine, mut brain) = mem_pair();
    let target = hello.private.as_ref().map(|_| APP);
    let (backends, handles) = fakes::backends(target);
    let parts = Parts {
        backends,
        target,
        monitor: Box::new(Vec::new),
        opener: Some(Box::new(|name| {
            if name == "Files" {
                Ok(("app", Some("Files".into())))
            } else {
                Err("open_not_found".into())
            }
        })),
        desktop: Some(Box::new(|| {
            (crate::protocol::Point { x: 0.0, y: 0.0 }, Some(APP), None)
        })),
        takeover: true,
        hands: None,
        kept: None,
    };
    tell(
        &mut brain,
        "session.created",
        json!({"session": "s_1", "brain": "colleo/0.2", "provider": "openai:x", "decider": "local", "stt": "whisper-local"}),
    );
    let (ops, rx) = channel();
    let said = Rc::new(RefCell::new(Vec::new()));
    let sink = said.clone();
    let emit: Emit = Rc::new(move |v| sink.borrow_mut().push(v));
    let run = Box::new(move || session("colleo-linux/0.1", &hello, parts, mine, None, None, &Rc::new(rx), &emit));
    Rig {
        brain,
        ops,
        said,
        handles,
        run,
    }
}

fn tell(brain: &mut MemTransport, kind: &str, data: Value) {
    brain
        .send_text(json!({"type": kind, "id": "e", "session": "s_1", "ts": 1.0, "data": data}).to_string())
        .unwrap();
}

/// What the client sent: (type, data), media as ("media", kind).
fn sent(brain: &mut MemTransport) -> Vec<(String, Value)> {
    let mut out = Vec::new();
    while let Ok(Some(m)) = brain.recv(Duration::from_millis(5)) {
        match m {
            Incoming::Text(t) => {
                let v: Value = serde_json::from_str(&t).unwrap();
                out.push((v["type"].as_str().unwrap().into(), v["data"].clone()));
            }
            Incoming::Binary(b) => out.push(("media".into(), json!(media::decode(&b).unwrap().0 as u8))),
            Incoming::Closed => break,
        }
    }
    out
}

fn kinds(sent: &[(String, Value)]) -> Vec<&str> {
    sent.iter().map(|(k, _)| k.as_str()).collect()
}

#[test]
fn nothing_leaves_before_the_user_accepts() {
    let mut r = rig(json!({"op": "hello", "mode": "dry-run"}));
    r.ops.send(op(json!({"op": "text", "text": "too early"}))).unwrap();
    r.ops.send(op(json!({"op": "consent", "ok": false}))).unwrap();
    let why = (r.run)().unwrap_err();
    assert!(why.contains("you did not accept"), "{why}");
    assert_eq!(kinds(&sent(&mut r.brain)), ["session.create"], "no frame, no text");
    let said = r.said.borrow();
    assert_eq!(said[0]["event"], "consent");
    assert_eq!(said[0]["recipients"], json!(["OpenAI"]));
    assert!(!said.iter().any(|v| v["event"] == "ready"));
}

#[test]
fn a_first_look_sees_nothing_of_this_computer_and_sends_to_nobody() {
    // The rig's brain reports OpenAI, so even with the user's word nothing goes out.
    let mut r = rig(json!({"op": "hello", "mode": "dry-run", "look": true}));
    r.ops.send(op(json!({"op": "consent", "ok": true}))).unwrap();
    assert!((r.run)().unwrap_err().contains("sends nothing"));
    assert_eq!(kinds(&sent(&mut r.brain)), ["session.create"]);
    assert!(
        hello(json!({"op": "hello", "mode": "background", "private": "Files", "look": true}))
            .refusal()
            .is_some()
    );
    assert!(
        hello(json!({"op": "hello", "mode": "guide", "look": true}))
            .refusal()
            .is_some()
    );
    let none = nothing();
    assert!(none.target.is_none() && !none.takeover && none.desktop.is_none() && none.opener.is_none());
}

#[test]
fn whoever_takes_over_a_chore_is_named_before_anything_leaves() {
    let mut r = rig(json!({"op": "hello", "mode": "dry-run",
        "also": ["claude-plan:haiku", "chatgpt:default", "colleo:z-ai/glm-5.3-flash"]}));
    r.ops.send(op(json!({"op": "consent", "ok": false}))).unwrap();
    (r.run)().unwrap_err();
    assert_eq!(kinds(&sent(&mut r.brain)), ["session.create"]);
    let names = r.said.borrow()[0]["recipients"].clone();
    assert_eq!(
        names,
        json!(["OpenAI", "Anthropic", "Colleo and OpenRouter (Zhipu AI model)"])
    );
}

#[test]
fn a_request_goes_out_after_a_fresh_frame_and_the_brain_is_heard() {
    let mut r =
        rig(json!({"op": "hello", "mode": "dry-run", "capabilities": ["plan", "ax.query", "takeover", "made.up"]}));
    r.ops.send(op(json!({"op": "consent", "ok": true}))).unwrap();
    r.ops.send(op(json!({"op": "text", "text": "hi"}))).unwrap();
    tell(&mut r.brain, "say", json!({"text": "hello"}));
    tell(
        &mut r.brain,
        "confirm.request",
        json!({"confirm_id": "c1", "summary": "Send?", "countdown_s": 10}),
    );
    r.brain
        .send_binary(media::encode(MediaKind::VoiceOut, 0.0, 1, b"abc"))
        .unwrap();
    let ops = r.ops.clone();
    std::thread::spawn(move || {
        std::thread::sleep(Duration::from_millis(250));
        let _ = ops.send(op(
            json!({"op": "send", "kind": "confirm.reply", "data": {"confirm_id": "c1", "approved": true}}),
        ));
        let _ = ops.send(op(json!({"op": "quit"})));
    });
    assert!(matches!((r.run)(), Ok(End::Quit)));
    let sent = sent(&mut r.brain);
    let create = &sent[0].1;
    assert_eq!(
        create["capabilities"],
        json!(["ax.query", "drag.path", "plan", "screen.rest"]),
        "only what an interface may claim"
    );
    let k = kinds(&sent);
    let text = k.iter().position(|k| *k == "input.text.append").unwrap();
    assert!(k[..text].contains(&"media"), "{k:?}");
    let replies: Vec<&Value> = sent
        .iter()
        .filter(|(k, _)| k == "confirm.reply")
        .map(|(_, d)| d)
        .collect();
    assert_eq!(
        replies,
        [&json!({"confirm_id": "c1", "approved": true})],
        "only the user answers"
    );
    let said = r.said.borrow();
    assert!(said.contains(&json!({"event": "brain", "type": "say", "data": {"text": "hello"}})));
    assert!(said.contains(&json!({"event": "voice", "pcm": "YWJj"})));
}

#[test]
fn the_brain_hears_which_colleague_a_session_works_for() {
    for who in [Some("mia"), None] {
        let mut h = json!({"op": "hello", "mode": "background", "private": "FixtureApp"});
        if let Some(who) = who {
            h["colleague"] = who.into();
        }
        let mut r = rig(h);
        r.ops.send(op(json!({"op": "quit"}))).unwrap();
        (r.run)().unwrap();
        let sent = sent(&mut r.brain);
        assert_eq!(sent[0].0, "session.create");
        assert_eq!(sent[0].1.get("colleague").and_then(Value::as_str), who);
        assert_eq!(sent[0].1["target_app"], "FixtureApp");
    }
}

#[test]
fn a_colleagues_task_finds_the_elements_with_its_first_frame() {
    for (who, order) in [("mia", ["ax.elements", "media"]), ("", ["media", "ax.elements"])] {
        let mut h = json!({"op": "hello", "mode": "background", "private": "FixtureApp"});
        if !who.is_empty() {
            h["colleague"] = who.into();
        }
        let mut r = rig(h);
        r.ops.send(op(json!({"op": "consent", "ok": true}))).unwrap();
        r.ops.send(op(json!({"op": "text", "text": "go"}))).unwrap();
        let ops = r.ops.clone();
        std::thread::spawn(move || {
            std::thread::sleep(Duration::from_millis(300));
            let _ = ops.send(op(json!({"op": "quit"})));
        });
        (r.run)().unwrap();
        let sent = sent(&mut r.brain);
        let first: Vec<_> = kinds(&sent).into_iter().filter(|k| order.contains(k)).take(2).collect();
        assert_eq!(first, order, "{who}");
    }
}

#[test]
fn the_interface_can_not_speak_for_this_side() {
    let mut r = rig(json!({"op": "hello", "mode": "dry-run"}));
    r.ops.send(op(json!({"op": "consent", "ok": true}))).unwrap();
    for kind in [
        "computer.command.results",
        "session.create",
        "ax.elements",
        "client.state",
        "input.text.append",
    ] {
        assert!(!USER_EVENTS.contains(&kind));
        r.ops.send(op(json!({"op": "send", "kind": kind, "data": {}}))).unwrap();
    }
    r.ops.send(op(json!({"op": "quit"}))).unwrap();
    (r.run)().unwrap();
    assert_eq!(kinds(&sent(&mut r.brain)), ["session.create"]);
}

#[test]
fn a_mode_the_user_did_not_set_up_does_not_start() {
    let h = |v| hello(v).refusal();
    assert!(h(json!({"op": "hello", "mode": "drive"})).unwrap().contains("Drive"));
    assert!(
        h(json!({"op": "hello", "mode": "background"}))
            .unwrap()
            .contains("Choose the app")
    );
    assert!(h(json!({"op": "hello", "mode": "background", "own_screen": true})).is_none());
    assert!(h(json!({"op": "hello", "mode": "drive", "drive_consent": true, "own_screen": true})).is_some());
    assert!(h(json!({"op": "hello", "mode": "background", "private": "Files", "own_screen": true})).is_some());
    assert_eq!(h(json!({"op": "hello", "mode": "drive", "drive_consent": true})), None);
    assert_eq!(h(json!({"op": "hello", "mode": "guide"})), None);
}

/// Drive in full screen: the scripted commands run after the first request.
fn drive(setup: &[Value], cmds: Value) -> (Vec<Value>, FakeHandles) {
    let mut r = rig(json!({"op": "hello", "mode": "drive", "drive_consent": true}));
    r.ops.send(op(json!({"op": "consent", "ok": true}))).unwrap();
    for s in setup {
        r.ops.send(op(s.clone())).unwrap();
    }
    r.ops.send(op(json!({"op": "text", "text": "go"}))).unwrap();
    tell(&mut r.brain, "computer.commands", json!({ "cmds": cmds }));
    let ops = r.ops.clone();
    std::thread::spawn(move || {
        std::thread::sleep(Duration::from_millis(300));
        let _ = ops.send(op(json!({"op": "quit"})));
    });
    (r.run)().unwrap();
    let results = sent(&mut r.brain)
        .into_iter()
        .filter(|(k, _)| k == "computer.command.results")
        .flat_map(|(_, d)| d["results"].as_array().unwrap().clone())
        .collect();
    (results, r.handles)
}

#[test]
fn the_agent_never_uses_colleos_own_windows() {
    let click = json!([{"cmd_id": "c1", "line": "click 100 100", "frame_seq": 1, "mode": "drive"}]);
    let whole = json!({"op": "windows", "rects": [[0, 0, 5000, 5000]]});
    let (r, h) = drive(&[whole], click.clone());
    assert!(r[0]["error"].as_str().unwrap().contains("Colleo's own window"), "{r:?}");
    assert!(h.posted.borrow().is_empty(), "nothing was posted");
    let (r, _) = drive(&[json!({"op": "windows", "rects": []})], click);
    assert_eq!(r[0]["ok"], true, "{r:?}");
    let key = json!([{"cmd_id": "c1", "line": "press enter", "frame_seq": 1, "mode": "drive"}]);
    let (r, _) = drive(&[json!({"op": "windows", "rects": [], "focused": true})], key.clone());
    assert!(r[0]["error"].as_str().unwrap().contains("has the keyboard"), "{r:?}");
    let (r, _) = drive(&[], key);
    assert_eq!(r[0]["ok"], true, "{r:?}");
}

#[test]
fn a_screen_the_user_keeps_is_neither_seen_nor_used() {
    let click = json!([{"cmd_id": "c1", "line": "click 100 100", "frame_seq": 1, "mode": "drive"}]);
    // Set aside after the frame the click was planned on.
    let mut r = rig(json!({"op": "hello", "mode": "drive", "drive_consent": true}));
    for o in [
        json!({"op": "consent", "ok": true}),
        json!({"op": "text", "text": "go"}),
        json!({"op": "screens", "reserved": [[0, 0, 1280, 800]]}),
    ] {
        r.ops.send(op(o)).unwrap();
    }
    tell(&mut r.brain, "computer.commands", json!({ "cmds": click }));
    let ops = r.ops.clone();
    std::thread::spawn(move || {
        std::thread::sleep(Duration::from_millis(300));
        let _ = ops.send(op(json!({"op": "quit"})));
    });
    (r.run)().unwrap();
    let all = sent(&mut r.brain);
    let result = all.iter().find(|(k, _)| k == "computer.command.results").unwrap();
    let error = result.1["results"][0]["error"].as_str().unwrap();
    assert!(error.starts_with("user_screen"), "{error}");
    assert!(r.handles.posted.borrow().is_empty());
    // Set aside from the start: no picture of it leaves this computer.
    let (results, h) = drive(&[json!({"op": "screens", "reserved": [[0, 0, 1280, 800]]})], click);
    assert_eq!(results[0]["error"], "no_frame_mapping");
    assert_eq!(*h.grabs.borrow(), 0);
}

#[test]
fn an_app_opens_by_name_and_drawings_are_the_interfaces() {
    let (r, _) = drive(
        &[json!({"op": "drawn", "cmd_id": "c3"})],
        json!([
            {"cmd_id": "c1", "line": "open \"Files\"", "frame_seq": 1, "mode": "drive"},
            {"cmd_id": "c2", "line": "open \"Nothing\"", "frame_seq": 1, "mode": "drive"},
            {"cmd_id": "c3", "line": "box 1 2 30 40 \"here\"", "frame_seq": 1, "mode": "drive"},
        ]),
    );
    assert_eq!(
        r[0]["observed"],
        json!({"via": "workspace", "open": "app", "opened_app": "Files"})
    );
    assert_eq!(r[1]["error"], "open_not_found");
    assert_eq!(r[2]["observed"], json!({"via": "overlay"}));
}

#[test]
fn the_brain_hears_why_a_drawing_was_refused_and_the_rest_goes_on() {
    let (r, _) = drive(
        &[json!({"op": "drawn", "cmd_id": "c1", "error": "draw_limit: at most 8 kept drawings"})],
        json!([
            {"cmd_id": "c1", "line": "box 1 2 30 40 keep", "frame_seq": 1, "mode": "drive"},
            {"cmd_id": "c2", "line": "click 100 100", "frame_seq": 1, "mode": "drive"},
        ]),
    );
    assert_eq!(r[0]["error"], "draw_limit: at most 8 kept drawings");
    assert_eq!(r[1]["ok"], true);
}

#[test]
fn the_pointer_is_lent_only_when_the_user_said_so_here() {
    let cmds = json!({"cmds": [{"cmd_id": "c1", "line": "click 100 100", "frame_seq": 1, "mode": "drive"}]});
    for allowed in [false, true] {
        let mut r = rig(json!({"op": "hello", "mode": "background", "private": "FixtureApp", "takeover": true}));
        r.ops.send(op(json!({"op": "consent", "ok": true}))).unwrap();
        r.ops.send(op(json!({"op": "text", "text": "go"}))).unwrap();
        if allowed {
            r.ops
                .send(op(
                    json!({"op": "send", "kind": "takeover.reply", "data": {"takeover_id": "t", "approved": true}}),
                ))
                .unwrap();
        }
        // The brain says it has the pointer either way.
        tell(&mut r.brain, "run.state", json!({"paused": false, "takeover": true}));
        tell(&mut r.brain, "computer.commands", cmds.clone());
        let ops = r.ops.clone();
        std::thread::spawn(move || {
            std::thread::sleep(Duration::from_millis(300));
            let _ = ops.send(op(json!({"op": "quit"})));
        });
        (r.run)().unwrap();
        let sent = sent(&mut r.brain);
        assert_eq!(sent[0].1["modes"], json!(["dry-run", "background", "drive"]));
        assert!(
            sent[0].1["capabilities"]
                .as_array()
                .unwrap()
                .contains(&json!("takeover"))
        );
        let result = sent.iter().find(|(k, _)| k == "computer.command.results").unwrap();
        let first = &result.1["results"][0];
        assert_eq!(first["ok"], allowed, "{first}");
    }
}

#[test]
fn a_stop_ends_the_run_and_the_next_request_starts_again() {
    let mut r = rig(json!({"op": "hello", "mode": "drive", "drive_consent": true}));
    r.ops.send(op(json!({"op": "consent", "ok": true}))).unwrap();
    r.ops.send(op(json!({"op": "text", "text": "one"}))).unwrap();
    r.ops.send(op(json!({"op": "stop"}))).unwrap();
    r.ops.send(op(json!({"op": "text", "text": "two"}))).unwrap();
    tell(
        &mut r.brain,
        "computer.commands",
        json!({"cmds": [{"cmd_id": "c1", "line": "click 100 100", "frame_seq": 1, "mode": "drive"}]}),
    );
    let ops = r.ops.clone();
    std::thread::spawn(move || {
        std::thread::sleep(Duration::from_millis(300));
        drop(ops.send(op(json!({"op": "quit"}))));
    });
    (r.run)().unwrap();
    let sent = sent(&mut r.brain);
    let nack = sent.iter().find(|(k, _)| k == "computer.input.nack").unwrap();
    assert_eq!(nack.1["scope"], "escape");
    let result = sent.iter().find(|(k, _)| k == "computer.command.results").unwrap();
    assert_eq!(result.1["results"][0]["ok"], true, "{result:?}");
}

#[test]
fn base64_round_trips() {
    for n in 0..10usize {
        let bytes: Vec<u8> = (0..n as u8).map(|b| b.wrapping_mul(91).wrapping_add(200)).collect();
        assert_eq!(unbase64(&base64(&bytes)), Some(bytes));
    }
    assert_eq!(base64(b"hello"), "aGVsbG8=");
    assert_eq!(unbase64("*"), None);
}

#[test]
fn a_copied_picture_goes_to_the_interface_which_has_the_clipboard() {
    let copy = |png: &str| json!([{"cmd_id": "c1", "line": "copy 10 10 100 50", "frame_seq": 1, "mode": "drive", "image": {"png": png}}]);
    let done = json!({"op": "drawn", "cmd_id": "c1"});
    let (r, _) = drive(std::slice::from_ref(&done), copy("iVBORw0KGgoAAAA"));
    assert_eq!(r[0]["observed"], json!({"via": "clipboard", "copied": "picture"}));
    let refused = json!({"op": "drawn", "cmd_id": "c1", "error": "copy_failed"});
    assert_eq!(drive(&[refused], copy("iVBORw0KGgoAAAA")).0[0]["error"], "copy_failed");
    let (r, _) = drive(&[done], copy("R0lGODlh"));
    assert_eq!(r[0]["error"], "bad_command: copy came without a picture");
}

#[test]
fn the_brain_hears_what_a_key_would_press_and_after_which_command() {
    let mut r = rig(json!({"op": "hello", "mode": "background", "private": "FixtureApp"}));
    *r.handles.focus.borrow_mut() = Some(crate::backend::Focus {
        role: "button".into(),
        title: "Delete".into(),
        context: "Delete the report?".into(),
    });
    r.ops.send(op(json!({"op": "consent", "ok": true}))).unwrap();
    r.ops.send(op(json!({"op": "text", "text": "go"}))).unwrap();
    let ops = r.ops.clone();
    std::thread::spawn(move || {
        std::thread::sleep(Duration::from_millis(400));
        let _ = ops.send(op(json!({"op": "quit"})));
    });
    (r.run)().unwrap();
    let states: Vec<Value> = sent(&mut r.brain)
        .into_iter()
        .filter(|(k, _)| k == "client.state")
        .map(|(_, d)| d["ax_focus"].clone())
        .collect();
    let focus = json!({"role": "button", "title": "Delete", "context": "Delete the report?"});
    assert!(states.contains(&focus), "{states:?}");
}
