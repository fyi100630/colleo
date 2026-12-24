"use strict";
// What Colleo does now, what it asks and its plan, in a small window of its own
// (OrbDialogueView.swift, PlanViews.swift).

const talk = h("div.talk", { onmousedown: (e) => { if (e.button === 0 && !e.target.closest("button:not(.capsule), input, select, .step")) post("drag", { click: e.target.closest(".capsule") ? "open" : null }); } });
document.body.append(talk);
watchRects(talk);
const still = matchMedia("(prefers-reduced-motion: reduce)");
let shape = "";
let said = "";
let speak = 0;

const chip = (title, act, o = {}) => h("button.chip" + (o.filled ? ".filled" : ".glass"), { "data-hit": true, onclick: act }, title, o.key ? h("kbd", { "aria-hidden": "true" }, o.key) : null);

function capsule(s) {
  const color = s.orb === "error" ? "var(--cutaway)" : ["waiting", "paused"].includes(s.orb) ? "var(--hold)" : s.busy || s.orb === "done" ? "var(--ok)" : "color-mix(in srgb, var(--ink2) 65%, transparent)";
  return h("div.doing",
    h("button.capsule.glass" + (s.busy ? ".busy" : ""), { "data-hit": true, title: T("Click to open the Colleo bar"), "aria-label": s.doing, onclick: (e) => e.detail || post("open") },
      h("span.state" + (s.busy ? ".beat" : ""), { style: { background: color } }), h("span.words"), s.task ? h("span.since") : null),
    s.busy ? h("button.stopper.glass", { "data-hit": true, title: T("Stop task"), "aria-label": T("Stop task"), onclick: () => post("stop") }, sym("stop.fill", 9, "bold")) : null);
}

// Word by word, the newest one lit (StreamingWordText). A line moves along with it, and a long one starts over.
function stream(text, every) {
  const line = talk.querySelector(".words, .said");
  clearInterval(speak);
  if (!line) return;
  const list = text.split(" ").filter(Boolean), flows = line.className === "words";
  const all = list.map((w) => h("span", w));
  line.replaceChildren(...all.flatMap((e, i) => (i && !flows ? [" ", e] : [e])));
  const light = (at) => {
    all.forEach((e, i) => { e.className = i === at ? "now" : i < at ? "was" : ""; });
    if (!flows || !all[at]) return;
    const e = all[at];
    line.scrollTo({ left: at || still.matches ? e.offsetLeft - line.offsetLeft - line.clientWidth / 2 + e.offsetWidth / 2 : 0, behavior: still.matches ? "auto" : "smooth" });
  };
  if (still.matches || all.length < 2) return light(all.length - 1);
  let at = 0, rest = 0;
  const step = all.length > 24 ? Math.max(115, every - 70) : every;
  light(0);
  speak = setInterval(() => {
    if (rest) { if (!--rest) light(at = 0); } else if (at < all.length - 1) light(++at);
    if (at === all.length - 1 && !rest) { if (all.length > 14) rest = Math.ceil(1600 / step); else clearInterval(speak); }
  }, step);
}

const bubble = (text, o = {}) => h("div.bubble.glass.solid-edge" + (o.error ? ".error" : "") + (text.split(" ").filter(Boolean).length > 14 ? ".flows" : ""),
  { "data-hit": true, "aria-label": text, ...o.over }, text.split(" ").filter(Boolean).length > 14 ? h("div.words") : h("div.said"), o.over ? h("span.left") : null);

function question(s) {
  const q = s.prompt, reply = (value) => () => post("reply", { id: q.id, value });
  const over = { onmouseenter: () => post("hover", { on: true }), onmouseleave: () => post("hover", { on: false }) };
  if (q.kind === "clarify") {
    const field = h("input", { placeholder: T("Reply…"), "aria-label": T("Reply…"), onfocus: () => post("typing"), oninput: () => { go.disabled = !field.value.trim(); }, onkeydown: (e) => {
      if (e.isComposing) return;
      if (e.key === "Enter" && field.value.trim()) reply(field.value)();
      if (e.key === "Escape") { if (field.value) { field.value = ""; go.disabled = true; } else reply(null)(); }
    } });
    const go = h("button.sendoff", { title: T("Send"), "aria-label": T("Send"), disabled: true, onclick: () => field.value.trim() && reply(field.value)() }, sym("arrow.up", 10, "bold"));
    const asks = bubble(q.text, { over });
    asks.querySelector(".left").remove(); // only a yes or no runs out where people can see it
    return [asks, h("div.replybox.glass", { "data-hit": true, onclick: () => field.focus() }, field, go)];
  }
  return [bubble(q.text, { over }), h("div.chips", chip(T("No"), reply(false), { key: "esc" }), chip(T("Approve"), reply(true), { key: "↩", filled: true }))];
}

// ---- the plan card

let edits = null; // the waiting steps as the user is changing them
let open = new Set();
let change = "";
let planId = "";
const waiting = (p) => edits || p.steps.filter((x) => x.status === "pending").map((x) => ({ id: x.id, title: x.title, ...(x.who ? { who: x.who } : {}), ...(x.engine ? { engine: x.engine, model: x.model || "" } : {}) }));
const kept = (rows) => rows.filter((x) => x.title.trim());
const MARK = { done: "checkmark.circle.fill", active: "circle.dotted.circle", failed: "xmark.circle", skipped: "minus.circle", pending: "circle" };
const MARK_SAYS = { done: "Done", active: "Working on it", failed: "Did not work", skipped: "Skipped", pending: "Not started" };
window.stepMenu = (id, does) => {
  const at = S.plan ? waiting(S.plan).findIndex((x) => x.id === id) : -1;
  if (at >= 0) changeRows(S.plan, (r) => (does ? r.splice(at + does, 0, ...r.splice(at, 1)) : r.splice(at, 1)), true);
};

function saveEdits(p) {
  if (!["review", "drafting"].includes(p.state) && edits) post("plan_edit", { steps: kept(edits), rev: p.rev });
}
function changeRows(p, fn, save) {
  const rows = waiting(p).map((x) => ({ ...x }));
  fn(rows);
  edits = rows;
  post("plan_hold");
  if (save) { saveEdits(p); shape = ""; render(S); }
}

// Who does the step, and with what when it is not their own model; a click changes both.
function whoDoes(p, x, title, at) {
  const now = at === null ? x : waiting(p)[at], who = now.who || x.who, c = S.people.find((y) => y.id === who);
  if (!who) return null;
  const engine = now.engine || "", model = now.model || "", own_ = engine ? modelName(engine, model) : "";
  const label = [h("span", c ? c.name : "", own_ ? h("b", own_) : null), orb(c && c.color, 22)];
  if (at === null) return h("span.does", label);
  const give = (w, e, m) => changeRows(p, (r) => { const y = r.find((z) => z.id === x.id); if (y) Object.assign(y, { who: w, engine: e, model: m }); }, true);
  return h("button.does", { title: T("Change who does this step, or the model for it"), "aria-haspopup": "menu", "aria-label": T("{0} is done by {1}. Change", title, c ? c.name : T("nobody")) + (own_ ? `, ${own_}` : ""), onclick: (e) => choose(workerRows(S.people, who, engine, model, false, give), e) }, label);
}

function planRow(p, x, title, at) {
  const shown = open.has(x.id) || x.status === "active";
  const details = title === x.title ? x.details || [] : [];
  const move = (by) => changeRows(p, (r) => r.splice(at + by, 0, ...r.splice(at, 1)), true);
  const calm = p.state === "review" || x.status === "pending", last = at !== null && at === waiting(p).length - 1;
  const e = h("div.step." + x.status, { oncontextmenu: () => { if (at !== null) post("step_menu", { id: x.id, first: !at, last }); } }, h("div.row",
    h("span.grip", { title: at === null ? null : T("Drag to reorder"), "aria-hidden": "true" }, at === null ? "" : sym("line.3.horizontal", 10, "semibold")),
    h("button.turn" + (shown && calm ? ".open" : "") + (calm && !details.length ? ".bare" : ""), { "aria-label": `${title}, ${T(MARK_SAYS[x.status])}`, "aria-description": details.length ? T("Shows the details") : null, onclick: () => { post("plan_hold"); if (!open.delete(x.id)) open.add(x.id); shape = ""; render(S); } }, calm ? sym("arrowtriangle.right.fill", 8, "regular", "tri") : sym(MARK[x.status], 13, "semibold")),
    at === null ? h("span.title", title) : h("input", { value: title, "aria-label": T("Step"), onfocus: () => post("typing"), oninput: (ev) => { const v = ev.target.value; changeRows(p, (r) => { r[at].title = v; }); }, onchange: () => saveEdits(p),
      onkeydown: (ev) => { if (ev.altKey && ev.key === "ArrowUp" && at) move(-1); if (ev.altKey && ev.key === "ArrowDown" && at < waiting(p).length - 1) move(1); if (ev.key === "Enter" && !ev.isComposing) ev.target.blur(); } }),
    ["fix", "added"].includes(x.origin) ? h("span.tag", T(x.origin)) : null,
    whoDoes(p, x, title, at),
    at === null ? null : h("button.bin", { title: T("Remove this step"), "aria-label": T("Remove {0}", title), onclick: () => changeRows(p, (r) => r.splice(at, 1), true) }, sym("trash", 11))),
  shown && details.length ? h("ul", details.map((d) => h("li" + (d.done ? ".done" : ""), h("i", d.done ? "✓" : "•"), d.text))) : null);
  if (at !== null) {
    e.querySelector(".grip").onpointerdown = (down) => {
      let from = down.clientY, now = at;
      e.classList.add("dragging");
      e.setPointerCapture(down.pointerId);
      e.onpointermove = (m) => {
        const by = m.clientY - from > 22 ? 1 : m.clientY - from < -22 ? -1 : 0;
        const rows = waiting(p);
        if (!by || !rows[now + by]) return;
        changeRows(p, (r) => r.splice(now + by, 0, ...r.splice(now, 1)));
        const other = by > 0 ? e.nextElementSibling : e.previousElementSibling;
        if (by > 0) other.after(e); else other.before(e);
        now += by;
        from += by * 32;
      };
      e.onpointerup = () => { e.onpointermove = null; saveEdits(p); shape = ""; render(S); };
    };
  }
  return e;
}

function plan(s) {
  const p = s.plan, review = p.state === "review", drafting = p.state === "drafting";
  const counted = p.steps.filter((x) => x.status !== "skipped");
  const done = counted.filter((x) => x.status === "done").length;
  const rows = waiting(p);
  const start = () => { post("plan_start", edits ? { steps: kept(edits) } : {}); edits = null; };
  return h("div.plan.glass.solid-edge" + (drafting ? ".busy" : ""), { "data-hit": true, role: "group", "aria-label": T(review ? "Proposed plan" : "Plan"), inert: drafting, onpointerdown: () => post("plan_hold") },
    h("header", h("div", h("h1", p.title), h("button.x", { title: T(review ? "Drop this plan (Esc)" : "Close the plan"), "aria-label": T(review ? "Drop this plan" : "Close the plan"), onclick: () => (review ? post("plan_cancel") : post("plan_open", { on: false })) }, sym(review ? "xmark" : "chevron.up", 12, "semibold"))),
      h("p", drafting ? T("Changing the plan…") : p.note || (review ? p.summary : T("{0} of {1} done", done, counted.length)))),
    h("div.steps", p.steps.filter((x) => x.status !== "pending").map((x) => planRow(p, x, x.title, null)),
      rows.map((r, i) => { const x = p.steps.find((y) => y.id === r.id); return x ? planRow(p, x, r.title, i) : null; }),
      review && p.assumptions.length ? h("div.assumed", sym("lightbulb", 12), h("span", T("I assumed:") + " " + p.assumptions.join(" · "))) : null),
    h("footer", h("input", { value: change, placeholder: T(review ? "Ask for a change…" : "Add something…"), onfocus: () => post("typing"), oninput: (e) => { change = e.target.value; post("plan_hold"); },
      onkeydown: (e) => { if (e.key === "Enter" && !e.isComposing && change.trim()) { if (edits) post("plan_edit", { steps: kept(edits), rev: p.rev }); post("plan_revise", { text: change }); change = ""; e.target.value = ""; } } }),
    review || drafting ? h("button.main.picked", { id: "start", disabled: !kept(rows).length || drafting, onclick: start }, h("span", T("Start")), h("kbd", "↩"))
      : h("button.main", { onclick: () => post(s.run.paused ? "resume" : "pause") }, T(s.run.paused ? "Resume" : "Pause"))));
}

function build(s) {
  if (s.prompt && s.prompt.kind !== "decision") return question(s); // the bar has the choices
  // Only here: the desktop's own Share dialog is behind the user's app.
  if (s.desk) return [h("div.bubble.told.glass.solid-edge", { "data-hit": true }, s.desk), h("div.chips", chip(T("Dismiss"), () => post("dismiss")))];
  if (s.wrong) return [bubble(s.wrong, { error: true }), h("div.chips", chip(T("Dismiss"), () => post("dismiss")))];
  if (s.planCard) return [plan(s)];
  const out = [capsule(s)], p = s.plan;
  if (p && p.steps.length && ["running", "fixing", "waiting"].includes(p.state)) {
    const counted = p.steps.filter((x) => x.status !== "skipped");
    out.push(chip(T("Plan · {0} of {1}", counted.filter((x) => x.status === "done").length, counted.length), () => post("plan_open", { on: true })));
  }
  if (s.run.paused) out.push(h("div.chips", chip(T("Stop"), () => post("stop")), s.handsOn ? chip(T("Hand back"), () => post("preview_take"), { filled: true }) : chip(T("Resume"), () => post("resume"), { filled: true })));
  else if (s.run.takeover) out.push(h("div.hint.glass", { "data-hit": true }, s.stopKey ? T("{0} stops everything", s.stopKey) : T("Move the mouse to pause · Esc twice stops")));
  return out;
}

render = (s, again) => {
  if (s.prompt) s.prompt.at = performance.now();
  s.at = performance.now();
  const p = s.plan;
  if (p && `${p.plan_id}#${p.rev}` !== planId) { planId = `${p.plan_id}#${p.rev}`; if (p.state === "review" || !talk.contains(document.activeElement)) edits = null; }
  const typing = talk.contains(document.activeElement) && document.activeElement.localName === "input";
  const next = JSON.stringify([s.desk, s.prompt && s.prompt.id, s.wrong, s.planCard && p, s.orb, s.busy, s.run, s.handsOn, !!s.task, p && !s.planCard && p.steps.map((x) => x.status)]);
  if ((next !== shape && !(typing && s.planCard && !again && !JSON.parse(shape || "[]")[0])) || again) {
    shape = next;
    said = "";
    talk.replaceChildren(...build(s));
  }
  const text = s.prompt ? s.prompt.text : s.wrong || s.doing;
  if (text !== said) stream(said = text, s.prompt || s.wrong ? 44 : 210);
  if (s.prompt) talk.querySelectorAll(".chip").forEach((e, i) => e.classList.toggle("picked", s.highlight === i));
  tick();
  rects();
};

function tick() {
  if (!S) return;
  const gone = (performance.now() - S.at) / 1000;
  const q = S.prompt, left = talk.querySelector(".left");
  if (q && left) left.style.transform = `scaleX(${Math.max(0, q.held ? q.left : q.left - gone) / q.total})`;
  const time = talk.querySelector(".since");
  if (time && S.task) time.textContent = since(S.task.for + gone);
  const start = document.querySelector("#start span");
  if (start) start.textContent = S.planLeft === null ? T("Start") : T("Start in {0} s", Math.max(0, Math.ceil(S.planLeft - gone)));
}
setInterval(tick, 200);

document.addEventListener("keydown", (e) => {
  if (!S || e.isComposing || e.target.localName === "input") return;
  if (S.prompt) {
    if (S.prompt.kind === "clarify") return;
    const pick = S.prompt.kind === "decision";
    if (e.key === "Escape") post("reply", { id: S.prompt.id, value: pick ? null : false });
    else if (e.key === "Enter") post("reply", { id: S.prompt.id, value: pick ? S.highlight : S.highlight === 1 });
  } else if (S.planCard && S.plan.state === "review") {
    if (e.key === "Escape") post("plan_cancel");
    else if (e.key === "Enter") document.getElementById("start").click();
  }
});
