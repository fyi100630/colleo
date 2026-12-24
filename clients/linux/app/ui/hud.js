"use strict";
// The orb at the top of the screen and the bar it opens into (PopoverView.swift).

const EXTRA = location.hash === "#extra"; // one more bar, by Ctrl+N
const stage = h("div.stage"), still = matchMedia("(prefers-reduced-motion: reduce)");
// What a screen reader says by itself: Colleo's state when it changes, and a question at once.
const spoken = ["polite", "assertive"].map((how) => h("div", { "aria-live": how, style: { position: "absolute", width: "1px", height: "1px", overflow: "hidden", "clip-path": "inset(50%)" } }));
document.body.append(stage, ...(EXTRA ? [] : spoken));
watchRects(stage);

const WAVE = [
  0.14, 0.19, 0.2, 0.28, 0.34, 0.3, 0.42, 0.39, 0.31, 0.43, 0.43, 0.41, 0.7, 0.65, 0.56, 0.76, 0.53, 0.41, 0.5, 0.39, 0.43, 0.67,
  0.54, 0.56, 0.69, 0.44, 0.45, 0.58, 0.47, 0.65, 0.92, 0.67, 0.89, 1, 0.6, 0.69, 0.63, 0.39, 0.5, 0.55, 0.44, 0.66, 0.63, 0.42,
  0.53, 0.45, 0.37, 0.6, 0.63, 0.57, 0.48, 0.68, 0.44, 0.52, 0.4, 0.36, 0.28, 0.32, 0.26, 0.22, 0.19, 0.17, 0.16, 0.15, 0.14, 0.14,
];
let shape = "";
let field = null;
let wave = null;
let clock = 0;
let focused = 0;
let recalled = -1;
let draft = "";

function waveform() {
  wave = h("canvas", { onclick: () => S.call || post("voice") });
  if (!clock) clock = requestAnimationFrame(paint);
  return wave;
}

function paint(ms) {
  clock = 0;
  if (!wave || !wave.isConnected) return;
  const w = wave.clientWidth, d = devicePixelRatio, c = wave.getContext("2d");
  wave.width = w * d;
  wave.height = 32 * d;
  c.scale(d, d);
  c.fillStyle = getComputedStyle(document.documentElement).getPropertyValue("--ink");
  const active = !(S.call && S.muted), moves = active && !still.matches, t = ms / 1000;
  const n = Math.max(12, Math.floor((w + 5.4) / 8)), left = (w - (n - 1) * 8 - 2.6) / 2;
  const energy = active ? Math.min(1, 0.74 + mic * 0.55) : 0.3;
  for (let i = 0; i < n; i++) {
    const f = i / (n - 1);
    const taper = 1 - 0.18 * Math.abs((f - 0.5) * 2) ** 2.2;
    const move = moves ? 0.76 + 0.22 * Math.sin(t * 7.2 + i * 0.52) + 0.12 * Math.cos(t * 3.8 - i * 0.31) + 0.08 * Math.sin(t * 11.4 + i * 0.85) : 1;
    const high = Math.max(3.8, Math.min(30, WAVE[Math.floor(f * 65)] * energy * move * taper * 30));
    c.globalAlpha = active ? 0.62 + (0.38 * high) / 30 : 0.38;
    c.beginPath();
    c.roundRect(left + i * 8, 16 - high / 2, 2.6, high, 1.3);
    c.fill();
  }
  clock = requestAnimationFrame(paint);
}

function orb(s) {
  const state = s.orb;
  const color = { waiting: "var(--hold)", paused: "var(--hold)", done: "var(--landed)", error: "var(--cutaway)" }[state];
  const pause = () => h("span.bars", { style: { color } }, h("i"), h("i"));
  const mark = {
    listening: () => [h("span.pulse"), icon.mic(21)],
    done: () => { const i = icon.confirm(17, 2.2); i.style.color = "var(--ok)"; return i; },
    error: () => h("span.bang", "!"), paused: pause, waiting: pause, thinking: () => h("span.dot"),
  }[state] || (() => { const i = icon.cursor(21); if (state === "idle") i.style.opacity = .85; return i; });
  const busy = ["connecting", "thinking", "working"].includes(state);
  const edge = busy ? ring(state === "thinking" ? 0.34 : 0.26, "var(--ink)", 1.9) : color ? ring(1, color, 1.7) : null;
  if (edge) edge.classList.add(...(busy ? ["turn", ...(state === "thinking" ? ["fast"] : [])] : ["whole"]));
  const tip = "Colleo · " + (s.task ? s.task.title : s.doing);
  // The app follows the mouse from here: a drag along the top of the screen, or a click, also when this is drawn anew meanwhile.
  return h("button.orb.glass" + (busy || state === "listening" ? ".solid-edge" : "") + (["thinking", "listening"].includes(state) ? ".busy" : ""),
    { "data-hit": true, title: tip, "aria-label": tip, onmousedown: (e) => { if (e.button === 0) post("drag", { click: "orb" }); }, onclick: (e) => e.detail || post("orb"), oncontextmenu: () => post("menu") }, edge, mark());
}

const lead = (s) => h("button.lead", { title: T(s.voice ? "Switch to typing" : "Switch to voice"), "aria-label": T(s.voice ? "Switch to typing" : "Switch to voice"), onclick: () => post("voice") }, s.voice ? [h("span.hum"), icon.mic()] : icon.cursor());

function placeholder(s) {
  if (s.plan && s.plan.state === "review") return T("Say what to change, or “go ahead”…");
  if (s.plan && s.plan.steps.length && ["running", "fixing", "waiting"].includes(s.plan.state)) return T("Add to the plan, or ask…");
  return (s.task && s.task.title) || (s.answer && s.answer.split("\n")[0]) || s.note || T("Ask Colleo…");
}

function submit() {
  const text = field.value.trim();
  if (!text) return;
  field.value = draft = "";
  recalled = -1;
  post("ask", { text });
  if (EXTRA) post("shut");
}

function typed(e) {
  if (e.isComposing) return; // the input method's own Return and arrows
  if (e.key === "Enter") submit();
  else if (e.key === "Escape") {
    if (field.value) { field.value = ""; recalled = -1; } else post(EXTRA ? "shut" : "collapse");
  } else if (e.key === "ArrowUp" || e.key === "ArrowDown") {
    const up = e.key === "ArrowUp";
    if (recalled < 0) {
      if (!up || !S.recent.length || (field.value && !S.recent.includes(field.value))) return;
      draft = field.value;
    }
    recalled = Math.max(-1, Math.min(S.recent.length - 1, recalled + (up ? 1 : -1)));
    field.value = recalled < 0 ? draft : S.recent[recalled];
  } else return;
  e.preventDefault();
}

function bar(s) {
  const pill = h("div.pill.glass" + (s.voice || ["thinking", "working"].includes(s.orb) ? ".busy.solid-edge" : ""), { "data-hit": true, onmousedown: (e) => { if (EXTRA && e.button === 0 && !e.target.closest("button, input")) post("drag"); } }, lead(s));
  const tool = (on, name, title, say, act, more) => h("button.tool" + (on ? ".on" : ""), { title, "aria-label": say, onclick: () => post(act), ...more }, sym(name, 13, "semibold"));
  if (s.call) {
    const key = (cls, name, say, act) => h("button" + cls, { title: T(say), "aria-label": T(say), onclick: () => post(act) }, sym(name, 13, "semibold"));
    pill.append(waveform(), h("span.calls", h("time", { id: "calltime", "aria-label": T("Call time") }),
      key(s.muted ? ".on" : "", s.muted ? "mic.slash.fill" : "mic.fill", s.muted ? "Unmute" : "Mute", "mute"), key(".end", "phone.down.fill", "Hang up", "call")));
  } else if (s.voice) pill.append(waveform());
  else {
    field = h("input", { onkeydown: typed, oninput: () => S.plan && post("plan_hold"), value: field ? field.value : "", "aria-label": T("Ask Colleo"), spellcheck: "false" });
    pill.append(field, h("span.tools",
      tool(false, "phone.fill", T("Start a call{0}", s.callKey ? ` (${s.callKey})` : ""), T("Start a call"), "call"),
      tool(s.planNext, "list.bullet.clipboard", T(s.planNext ? "The next request gets a plan first. Click to turn that off." : "Make a plan for the next request"), T("Make a plan first"), "plan_next", { "aria-pressed": String(!!s.planNext), disabled: !s.planPossible }),
      tool(s.takeover, s.takeover ? "cursorarrow.motionlines" : "cursorarrow", T(s.takeover ? "Colleo uses your mouse for this task. Click to stop that." : "Let Colleo use your mouse and keyboard for this task"), T("Let Colleo use my mouse and keyboard"), "takeover", { "aria-pressed": String(!!s.takeover) })));
  }
  return pill;
}

function round(label, glyph, value, counts) {
  const b = h("button.round.glass" + (counts ? ".sure" : ""), { "data-hit": true, title: label, "aria-label": label, "data-value": String(value), onclick: () => answer(value, b) }, h("i.veil"), counts ? h("span.count") : null, glyph);
  return b;
}

function answer(value, button) {
  if (button) { button.classList.add("flash"); setTimeout(() => button.classList.remove("flash"), 160); }
  post("reply", { id: S.prompt.id, value });
}

function question(s) {
  const q = s.prompt, long = q.text.length > 62;
  const said = h("span.text" + (long && q.kind === "decision" ? ".long" : ""), { title: q.text }, q.text);
  const over = { onmouseenter: () => post("hover", { on: true }), onmouseleave: () => post("hover", { on: false }) };
  if (q.kind === "clarify") {
    field = h("input", { placeholder: q.text, title: q.text, "aria-label": q.text, onkeydown: (e) => {
      if (e.isComposing) return;
      if (e.key === "Enter" && field.value.trim()) post("reply", { id: q.id, value: field.value });
      else if (e.key === "Escape") { if (field.value) field.value = ""; else post("reply", { id: q.id, value: null }); }
    } });
    return h("div.asked", over, h("div.pill.glass.busy.solid-edge", { "data-hit": true }, lead(s), s.voice ? waveform() : field));
  }
  if (q.kind === "decision") {
    return h("div.asked", { ...over, role: "alertdialog", "aria-label": T("Colleo asks: {0}", q.text) },
      h("div.pill.glass", { "data-hit": true }, lead(s), said, h("button.cross", { title: T("Close without choosing (Esc)"), "aria-label": T("Cancel choice"), onclick: () => answer(null) }, sym("xmark", 12, "semibold"))),
      h("div.options", q.options.map((label, i) => h("button.option", { "aria-label": T("Option {0}: {1}", i + 1, label), "data-value": String(i + 1), style: { "animation-delay": `${i * 32}ms` }, onclick: (e) => answer(i + 1, e.currentTarget) },
        h("span.number.glass", { "data-hit": true }, h("i.veil"), icon.digit(i + 1), h("span.count")), h("span.name.glass", { "data-hit": true }, h("span", label), h("kbd", { "aria-hidden": "true" }, "↩"))))));
  }
  return h("div.asking", { ...over, role: "alertdialog", "aria-label": T("Colleo asks to {0}. Allow it within {1} seconds?", q.text, Math.ceil(q.left)) }, h("div.pill.glass", { "data-hit": true }, s.voice ? [lead(s), waveform()] : [lead(s), said]),
    round(T("Cancel"), icon.cancel(), false), round(T("Confirm"), icon.confirm(), true, true));
}

// Only what counts down changes between two builds.
function tick() {
  const q = S && S.prompt;
  if (!q) return;
  const left = (q.held ? q.left : Math.max(0, q.left - (performance.now() - q.at) / 1000)) / q.total;
  for (const count of document.querySelectorAll(".stage > :not(.away) .count")) {
    const row = q.kind === "decision";
    count.replaceChildren(ring(left, row ? "var(--surface)" : q.held ? "var(--hold)" : "var(--ink)", 2, row ? 48 : 54));
  }
}
setInterval(tick, 100);

const two = (n) => String(Math.floor(n)).padStart(2, "0");
const timer = (s) => (s < 3600 ? "" : `${Math.floor(s / 3600)}:`) + (s < 3600 ? Math.floor(s / 60) : two((s / 60) % 60)) + `:${two(s % 60)}`;
let called = 0;
setInterval(() => {
  const e = document.getElementById("calltime");
  if (!S || !S.call) called = 0;
  else if (!called) called = Date.now();
  if (e) e.textContent = timer((Date.now() - (called || Date.now())) / 1000);
}, 500);

let told = "", asked = "";
function speak(s) {
  const q = s.prompt, ask = q ? q.id : "";
  if (ask !== asked) spoken[1].textContent = !q ? "" : q.kind === "confirm" ? T("Colleo asks to {0}. Allow it within {1} seconds?", q.text, Math.ceil(q.left)) : T("Colleo asks: {0}", q.text);
  if (s.orb !== told && !q) spoken[0].textContent = told ? T("Colleo is {0}", s.doing) : ""; // not at the start
  if (!q) told = s.orb;
  asked = ask;
}

// What was there goes while the next one comes.
function leave(old) {
  for (const e of [old, ...old.querySelectorAll("*")]) { e.removeAttribute("data-hit"); e.removeAttribute("data-value"); e.removeAttribute("id"); }
  old.classList.add("away");
  old.inert = true;
  stage.prepend(old);
  setTimeout(() => old.remove(), 440);
}

window.rise = (up) => { // it goes into the desktop's bar
  stage.classList.toggle("up", up);
  if (!up && !stage.dataset.met) { stage.dataset.met = "1"; stage.classList.add("first"); } // the first time it also grows
};
stage.addEventListener("animationend", (e) => { if (e.target === stage) stage.classList.remove("first"); });

render = (s, again) => {
  speak(s);
  if (s.prompt) s.prompt.at = performance.now();
  const q = s.prompt;
  const next = JSON.stringify(q ? ["q", q.id, s.voice] : s.bar ? ["bar", s.voice, s.call, s.muted, s.planNext, s.takeover, s.planPossible, ["thinking", "working"].includes(s.orb)] : ["orb", s.orb]);
  if (next !== shape || again) {
    const [was, now] = [shape, next].map((x) => JSON.parse(x || "[]")), old = stage.lastChild;
    if (was[0] === "bar" && now[0] === "bar" && field) draft = field.value;
    shape = next;
    wave = null;
    const e = q ? question(s) : s.bar ? bar(s) : orb(s), same = was[0] === now[0] && (now[0] !== "q" || was[1] === now[1]);
    if (same) e.classList.add("same");
    if (same && was[was[0] === "q" ? 2 : 1] !== now[now[0] === "q" ? 2 : 1] && now[0] !== "orb") e.querySelector(".lead").classList.add("turned");
    stage.replaceChildren(e);
    if (old && !same && !still.matches) leave(old);
    if (field && field.isConnected) field.focus();
  }
  if (!s.bar) { field = null; recalled = -1; }
  if (field && field.isConnected && !q) field.placeholder = placeholder(s);
  const o = stage.querySelector(".orb:not(.away)");
  if (o) o.title = "Colleo · " + (s.task ? s.task.title : s.doing);
  for (const b of stage.querySelectorAll("[data-value]")) {
    const v = JSON.parse(b.dataset.value);
    b.classList.toggle("picked", q && (q.kind === "decision" ? v === s.highlight : s.highlight !== null && v === (s.highlight === 1)));
  }
  if (s.focus !== focused) { focused = s.focus; if (field && field.isConnected) field.focus(); }
  tick();
  rects();
};

// A question on screen owns the keyboard: Return, Esc, the arrows and 1-4.
document.addEventListener("keydown", (e) => {
  const q = S && S.prompt;
  if (!q || q.kind === "clarify" || e.isComposing) return;
  const n = q.kind === "decision" ? q.options.length : 1;
  const low = q.kind === "decision" ? 1 : 0;
  if (e.key === "Escape") post("reply", { id: q.id, value: q.kind === "decision" ? null : false });
  else if (e.key === "Enter") post("reply", { id: q.id, value: q.kind === "decision" ? S.highlight : S.highlight === 1 });
  else if (q.kind === "decision" && /^[1-4]$/.test(e.key)) post("reply", { id: q.id, value: Number(e.key) });
  else if (["ArrowDown", "ArrowRight", "Tab"].includes(e.key)) post("highlight", { value: S.highlight >= n ? low : S.highlight + 1 });
  else if (["ArrowUp", "ArrowLeft"].includes(e.key)) post("highlight", { value: S.highlight <= low ? n : S.highlight - 1 });
  else return;
  e.preventDefault();
});
window.settle = () => { if (field && field.isConnected) field.focus(); };
