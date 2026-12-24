"use strict";
// The team's windows: #dashboard, #chat, #meeting, #wall, #island, #bubbles,
// #walkie and #frame (TeamDashboard.swift, TeamBoard.swift, TeamChat.swift,
// TeamViews.swift, TeamWindows.swift). A page is built whole and laid over the
// one that is there, so whatever moves, plays or is typed goes on.

const PAGE = location.hash.slice(1);
const root = h("div.team." + PAGE);
if (["dashboard", "chat", "meeting"].includes(PAGE)) frame(root, { zooms: true });
else document.body.append(root);
const again = () => S && render(S);
const team = (action, more) => post("team", { action, ...more });
const lang = () => document.documentElement.lang || "en";

// ---- who and what

const cast = () => (S.team && S.team.colleagues) || [];
const colleague = (id) => cast().find((c) => c.id === id);
const color = (id) => (colleague(id) || {}).color;
const nameOf = (id) => (colleague(id) || {}).name || T({ you: "You", everyone: "Everyone", coordinator: "Coordinator" }[id] || "Colleo");
const shown = () => S.team && S.team.project;
const isOn = (p) => ["running", "paused", "ready"].includes(p.state);
const isOpen = (p) => isOn(p) || p.state === "merged"; // people can talk, meet and get more work: also after a merge
const underWay = () => (S.team ? [S.team.project, ...S.team.others].filter((p) => p && (isOn(p) || p.asks.length)) : []);
const atWork = (p) => p.colleagues.filter((d) => p.steps.some((s) => s.who === d.id));
const crew = () => { const p = shown(); return p ? cast().filter((c) => p.colleagues.some((d) => d.id === c.id)) : cast(); };
const seat = (id) => Math.max(0, cast().findIndex((c) => c.id === id));
const mood = (id) => S.moods[id] || "calm";
const doneOf = (p) => p.steps.filter((s) => s.status === "done").length;
const percent = (p) => `${Math.round(p.progress * 100)}%`;
const web = (link) => { try { const u = new URL(link); return ["http:", "https:"].includes(u.protocol) ? u : null; } catch { return null; } };
const file = (path) => "colleo://app/board/" + encodeURIComponent(path);
const inFolder = (path) => path.replace(/\/+$/, "").split("/").pop();

function doing(d) {
  if (d.state === "meeting") return T("In a meeting");
  if (d.state === "paused") return T("Paused");
  if (d.state === "stuck") return d.doing || T("Stuck");
  if (d.state === "working") return d.doing || T("Working");
  return T("Free");
}
function planLine(p) {
  if (p.state === "new") return T("The team is ready. Tell them below what to do; you see a plan before anyone starts.");
  if (p.state === "paused") return T("Paused. Nobody works until you resume.");
  if (p.state === "merged") return T("Merged into your folder. The team is still here: talk to them, or tell them what comes next.");
  if (p.state === "stopped") return T("Stopped after {0} of {1} steps.", doneOf(p), p.steps.length);
  return "";
}
const lineOf = (p) => planLine(p) || (p.state === "ready" ? T("Every step is done. Look at the changes, then merge them.") : T("{0} of {1} steps done.", doneOf(p), p.steps.length));

// Everything about all projects in one line.
function headline(on, asks, ready) {
  const words = ["No", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine"], count = (n) => words[n] || String(n);
  if (!on) return T("Nothing under way");
  // "two need you" is English grammar. Other languages get plain counts, which are right for every number.
  if (!lang().startsWith("en")) return T("Projects under way: {0}", on) + (asks ? T(" · Waiting for you: {0}", asks) : ready ? T(" · Ready to look at: {0}", ready) : "");
  const all = `${count(on)} project${on === 1 ? "" : "s"}`;
  if (asks) return on === 1 ? "One project, and it needs you" : `${all}, ${count(asks).toLowerCase()} need${asks === 1 ? "s" : ""} you`;
  if (ready) return on === 1 ? "One project, ready for you" : `${all}, ${count(ready).toLowerCase()} ready for you`;
  return `${all} going well`;
}

// Where everyone stands: on the step they work on, or wait at.
function stands(p) {
  const taken = new Set(), out = [];
  for (const d of p.colleagues) {
    if (d.state === "idle") continue;
    const tests = [(s) => s.id === d.step, (s) => s.who === d.id && s.status === "working", (s) => s.who === d.id && s.status !== "done"];
    const i = tests.map((t) => p.steps.findIndex(t)).find((n) => n >= 0);
    if (i === undefined || taken.has(i)) continue;
    taken.add(i);
    const asks = p.asks.some((a) => a.who === d.id);
    out.push({ step: i, who: d.id, stuck: asks || d.state === "stuck", says: asks ? T("I need a decision") : doing(d) });
  }
  return out;
}

const goes_ = (id, o = {}) => ({ "data-go": id, "data-order": o.order || null, "data-delay": o.delay || null, "data-from": o.from ?? null, "data-size": o.size || null, "data-corner": o.corner ? "" : null });
const corner = (id, size = 1, o = {}) => goes_(id, { ...o, size, corner: true });
const arrives = (id, order = 0) => corner(id, 1, { order, delay: 0.16, from: "" });
const roaming = (id, who, size, state = "calm", order = 0) => orb(color(who), size, state, { go: id, order, style: { "--g": "1" } });

// ---- the field where the user writes

const typed = {}; // each field's text, cursor and open list of names
const writing = (key) => (typed[key] ||= { text: "", cursor: 0, picked: 0, closedAt: -1, sent: null });

// The unfinished name just before the cursor. An address such as anna@example is none.
function openName(text, cursor) {
  const before = text.slice(0, cursor), at = before.lastIndexOf("@");
  if (at < 0) return null;
  const query = before.slice(at + 1);
  if (query.length > 20 || !/^[\p{L}\p{N}\-'_]*$/u.test(query) || /[A-Za-z0-9.]$/.test(before.slice(0, at))) return null;
  return { at, query };
}
const plain = (t) => t.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();
function fitting(query, names) {
  const q = plain(query), first = names.filter((n) => plain(n).startsWith(q));
  return q ? [...first, ...names.filter((n) => !first.includes(n) && plain(n).includes(q))] : names;
}
const calls = (text, names) => [...names, "everyone"].some((n) => text.toLowerCase().includes("@" + n.toLowerCase()));

function composer(key, o) {
  const c = writing(key), blank = !c.text.trim();
  if (c.sent !== null) { // kept when it could not be sent
    if (S.problem && blank) { c.text = c.sent; c.cursor = c.text.length; }
    c.sent = null;
  }
  const open = openName(c.text, c.cursor), names = o.names.map((x) => x.name);
  const list = open && open.at !== c.closedAt ? fitting(open.query, names.length > 1 ? [...names, "everyone"] : names).slice(0, 6) : [];
  const at = Math.min(c.picked, list.length - 1);
  const choose = (name) => {
    const rest = c.text.slice(c.cursor), spaced = rest.startsWith(" "), word = "@" + name + (spaced ? "" : " ");
    c.text = c.text.slice(0, open.at) + word + rest;
    c.cursor = open.at + word.length + (spaced ? 1 : 0);
    c.picked = 0;
    c.moved = true;
    again();
  };
  const run = (act) => {
    const text = c.text.trim();
    if (!text) return;
    act.run(text);
    Object.assign(c, { text: "", cursor: 0, closedAt: -1, sent: text, moved: true });
    S.problem = "";
    again();
  };
  const follow = (e) => { const f = e.target; if (c.text === f.value && c.cursor === f.selectionStart) return; if (openName(f.value, f.selectionStart)?.query !== open?.query) c.picked = 0; c.text = f.value; c.cursor = f.selectionStart; again(); };
  const keys = (e) => {
    if (e.isComposing) return;
    if (list.length && ["ArrowUp", "ArrowDown"].includes(e.key)) { c.picked = (at + (e.key === "ArrowUp" ? list.length - 1 : 1)) % list.length; again(); }
    else if (list.length && ["Enter", "Tab"].includes(e.key)) choose(list[at]);
    else if (list.length && e.key === "Escape") { c.closedAt = open.at; again(); }
    else if (e.key === "Enter" && !e.shiftKey) run(o.main);
    else return;
    e.preventDefault();
  };
  const hold = (on) => { if (!!c.holding === on) return; c.holding = on; post("talk", { on, why: "walkie" }); again(); };
  return h("div.composer" + (o.bar ? ".large" : ""), { "data-id": "composer" },
    list.length ? h("div.names", { "data-id": "names" }, list.map((n, i) => {
      const x = o.names.find((y) => y.name === n);
      return h("button" + (i === at ? ".on" : ""), { "data-id": n, onmousedown: (e) => { e.preventDefault(); choose(n); }, onmouseenter: () => { if (c.picked !== i) { c.picked = i; again(); } } },
        x ? orb(x.color, 26) : h("i.many", sym("person.3.fill", 11)), h("b", x ? n : T("Everyone")), h("small", x ? x.role || "" : T("The whole team")));
    })) : null,
    S.problem ? h("p.why", { "data-id": "why" }, S.problem) : null,
    h("div.writes", { "data-id": "writes" },
      h("textarea", { "data-id": "msg", "data-field": key, rows: 1, placeholder: T(o.hint), "aria-label": T("Message to the team"), disabled: !!o.off, oninput: follow, onkeyup: follow, onmouseup: follow, onkeydown: keys }),
      h("span.ends", { "data-id": "ends" }, blank && o.attach ? h("button.tool2", { "data-id": "clip", title: T("Put a picture, video or PDF on the board"), "aria-label": T("Put a picture, video or PDF on the board"), onclick: o.attach }, sym("paperclip", 14, "medium")) : null,
      (blank || c.holding) && o.talk ? h("button.tool2" + (c.holding ? ".holding" : ""), { "data-id": "mic", title: T("Hold, say a name and your message"), "aria-label": T("Hold to talk to the team"), onpointerdown: (e) => { e.target.setPointerCapture(e.pointerId); hold(true); }, onpointerup: () => hold(false), onpointercancel: () => hold(false) }, sym("mic", 15, "medium")) : null,
      !blank && o.other ? h("button.second", { "data-id": "other", onclick: () => run(o.other) }, T(o.other.title)) : null,
      blank ? h("i.up", { "data-id": "up" }, sym("arrow.up", o.bar ? 15 : 13, "bold")) : h("button.tb", { "data-id": "go", onclick: () => run(o.main) }, T(o.main.title)))));
}
// After drawing: the field shows its text, is as high as it needs, and keeps the cursor.
function settleFields() {
  for (const f of root.querySelectorAll("textarea[data-field]")) {
    const c = writing(f.dataset.field);
    if (f.value !== c.text) f.value = c.text;
    if (c.moved) { c.moved = false; f.focus(); f.setSelectionRange(c.cursor, c.cursor); }
    f.style.height = "0px";
    f.style.height = `${Math.min(Math.max(f.scrollHeight, 20), 120)}px`;
  }
}
const writeTo = (key, name) => { const c = writing(key); c.text = (c.text.trim() ? c.text.trimEnd() + " " : "") + `@${name} `; c.cursor = c.text.length; c.moved = true; again(); };

// Names stand out, and web addresses can be clicked.
function styled(text) {
  const names = [...cast().map((c) => c.name), "everyone", "you"].map((n) => n.replace(/[^\p{L}\p{N}]/gu, "\\$&"));
  return text.split(new RegExp(`(@(?:${names.join("|")})|https?://[^\\s<>"]+[^\\s<>".,;:!?)\\]])`, "giu")).map((p, i) => (i % 2 ? (p[0] === "@" ? h("b", p) : h("button.address", { onclick: () => post("link", { url: p }) }, p)) : p));
}

// ---- the dashboard

const local = { opened: new Set(), pin: null, form: null, slides: {}, pages: {} };
const page = (p) => post("team_page", p);
const isForm = () => S.creating || (!shown() && !S.home);
const place = () => (isForm() ? "form" : S.home ? "home" : `${S.tab}:${shown().project_id}`);
let tracks = []; // the projects whose path is on the page

function dashboard() {
  if (!cast().length) return [h("div.start", { "data-id": "start" }, h("div", h("h1", T("Meet your team")), h("p", T("Colleagues do the real project work, each in their own copy. Set them up one by one; one is enough to start.")), teamSetup({ hired: S.team ? [] : S.drafts, ready: S.ready, problem: S.problem }, toolList, again)))];
  const form = isForm(), p = shown();
  tracks = [];
  const inside = form ? projectForm(S.editing ? p : null) : S.home ? home() : S.tab === "Plan" ? planPath(p) : S.tab === "Board" ? board(p) : showcase(p);
  return [
    h("div.mainpart", { "data-id": "main" },
      h("div.scroll" + (!form && !S.home && S.tab !== "Plan" ? ".bare" : ""), { "data-id": "scroll" },
        h("div.space" + (form ? ".form" : ""), { "data-id": "space" }, h("div", { "data-id": "lines", "data-keep": true, class: "lines", "aria-hidden": "true" }),
          h("div.page" + (form || (!S.home && S.tab === "Plan") ? ".narrow" : ""), { "data-id": place() }, inside), h("div", { "data-id": "flights", "data-keep": true, class: "flights", "aria-hidden": "true" }))),
      form ? null : h("div.barplace", { "data-id": "bar" }, bar(p)),
      S.home && !S.creating ? null : chrome(p, form)),
    S.wide && p ? h("aside", { "data-id": "chat" }, chat()) : null,
  ];
}

function chrome(p, form) {
  const back = () => { local.form = null; page({ home: true, creating: false, editing: false }); };
  return h("header.chrome", { "data-id": "chrome" }, h("button.back", { onclick: back }, sym("chevron.left", 13.5, "medium"), T("All projects")),
    form ? null : h("div.parts", { role: "tablist" }, h("i.on", { "data-id": "on" }), ["Plan", "Board", "Stage"].map((t) => {
      const on = S.tab === t, fresh = t === "Board" && !on ? S.newPins : 0;
      return h("button" + (on ? ".on" : ""), { "data-id": t, role: "tab", "aria-selected": String(on), "aria-label": fresh ? T("{0}, {1} new", T(t), fresh) : T(t), onclick: () => page({ tab: t }) }, T(t), fresh ? h("b", String(fresh)) : null);
    })), h("span.gap"),
    form || !isOpen(p) ? null : h("button.quietly", { onclick: () => (S.team.meeting ? post("team_open", { name: "meeting" }) : team("meeting.start")) }, T(S.team.meeting ? "Open the meeting" : "Start a meeting")),
    form || S.wide ? null : h("button.chatb", { "aria-label": S.newPosts ? T("Chat, {0} new", S.newPosts) : T("Chat"), onclick: () => post("team_chat") }, T("Chat"), S.newPosts ? h("b", String(S.newPosts)) : null));
}

function bar(p) {
  const id = p && p.project_id, people = p ? crew() : cast(), who = colleague(S.onStage), names = calls(writing("bar").text, people.map((c) => c.name));
  const say = { title: "Send", run: (t) => team("say", { text: t, project: id }) }, work = { title: "Make a plan", run: (t) => team("project.work", { text: t, project: id }) };
  const pin = { title: "Put on the board", run: (t) => { const link = !/\s/.test(t) && /^http/i.test(t); team("board.add", { text: link ? "" : t, project: id, link: link ? t : null }); } };
  const attach = () => post("pick_file", { project: id }), field = (hint, main, o = {}) => composer("bar", { hint, main, names: people, bar: true, talk: S.talks && !!p && isOpen(p), ...o });
  if (S.home) return field("What should be done? Name a colleague or leave it to Colleo", { title: "Start", run: (t) => post("team_ask", { text: t }) }, { names: cast() });
  if (S.tab === "Board" && !names) return field("Write a note, paste a link, or @ someone", pin, { attach });
  if ((!isOpen(p) || !p.steps.length) && !names) return field("What should they do?", work, { attach });
  if (S.tab === "Stage" && who && !names) return composer("bar", { hint: T("Say something to {0}", who.name), main: { title: "Send", run: (t) => team("say", { text: `@${who.name} ${t}`, project: id }) }, names: people, bar: true, talk: S.talks && isOpen(p) });
  return field("Tell the team, @ for someone", say, { other: names ? null : { title: "Add to the plan", run: work.run }, attach });
}

function home() {
  const on = underWay(), order = (S.team.projects || []).map((p) => p.id), running = [...on].sort((a, b) => order.indexOf(a.project_id) - order.indexOf(b.project_id));
  const rest = (S.team.projects || []).filter((p) => !on.some((o) => o.project_id === p.id));
  return [h("div.head", h("h1.big", headline(on.length, on.filter((p) => p.asks.length).length, on.filter((p) => p.state === "ready").length)), h("span.gap"), teamBtn("New project", () => { local.form = null; page({ editing: false, creating: true }); })),
    running.map(lane),
    rest.length ? h("div.rest", rest.map((p) => h("div.quietrow", { "data-id": p.id }, h("span.heads", p.members.slice(0, 4).map((m) => orb(color(m), 24, "calm", { still: true }))), h("b", p.title),
      h("span", T(p.state === "new" ? "Waits for its first task" : p.state === "merged" ? "Merged" : "Stopped")), h("span.gap"), teamBtn(p.state === "new" ? "Give it work" : "Open", () => post("team_show", { id: p.id }), { quiet: true })))) : null];
}

function lane(p) {
  tracks.push(p);
  const id = p.project_id, open = () => post("team_show", { id });
  return h("section.lane", { "data-id": id },
    h("div.head", h("button.title", { "aria-label": T("Open {0}", p.title), onclick: open }, h("span", corner(`title:${id}`, 20), p.title), sym("chevron.right", 12, "bold")), h("span.gap"), h("span.far", p.state === "paused" ? T("Paused") : T("{0} of {1} steps", doneOf(p), p.steps.length))),
    planTrack(p),
    p.state === "ready" ? h("div.isready", h("i.good", sym("checkmark", 13, "bold")), h("span", T("Every step is done. Your folder is unchanged until you merge.")), h("span.gap"), teamBtn("Look at it", open)) : null,
    p.asks.slice(0, 2).map((a) => askRow(p, a)));
}

// Short answers are buttons here; long ones open the large menu.
const fits = (options) => options.length >= 2 && options.length <= 3 && options.join("").length <= 44;
const answers = (p, a) => (fits(a.options) ? a.options.map((o, i) => teamBtn(o, (e) => {
  const r = e.currentTarget.getBoundingClientRect(), s = document.querySelector(".space").getBoundingClientRect();
  motion.fly(o, i > 0, [r.left - s.left + r.width / 2, r.top - s.top + r.height / 2], `orb:${p.project_id}:${a.who}`);
  post("team_decide", { id: a.id, text: o });
}, { quiet: i > 0, plain: true })) : teamBtn("Answer", () => post("team_answer", { id: a.id })));
const askRow = (p, a) => h("div.askrow", { "data-id": "ask" + a.id, ...corner(`ask:${a.id}`) }, orb(color(a.who), 36, "stuck"), h("b", T("{0} asks: {1}", nameOf(a.who), a.prompt)), h("span.acts", answers(p, a)));

const dot = (p, s, i, here, size = 16) => h("span.dot" + (s.status === "done" ? ".done" : "") + (here ? ".here" : ""), { ...goes_(`dot:${p.project_id}:${s.id}`, { order: i }), style: { "--d": `${size}px` }, "aria-hidden": "true" }, svg("0 0 1 1", size, size, "M.27 .53L.44 .69L.74 .35", 0.14));
const at = (x, y) => ({ left: `${x}px`, top: `${y}px` });

// The plan as a line from left to right, with each colleague on their step.
function planTrack(p) {
  const id = p.project_id, all = stands(p), wide = Math.max(200, room() - 128), n = Math.max(1, p.steps.length), gap = wide / n;
  return h("div.track", { role: "img", "aria-label": T("{0} of {1} steps done", doneOf(p), p.steps.length) + all.map((d) => `. ${nameOf(d.who)}: ${p.steps[d.step].title}, ${d.says}`).join("") },
    h("i.end", { "data-id": "end", ...goes_(`end:${id}`, { size: 1, order: n }), style: at(wide - 2, 64.5) }),
    p.steps.map((s, i) => {
      const here = all.some((d) => d.step === i), x = gap * i, done = s.status === "done";
      return [h("div.spot", { "data-id": "d" + s.id, style: at(x, 57) }, dot(p, s, i, here)),
        gap >= 104 || here ? h("div.stepname" + (done ? ".done" : ""), { "data-id": "s" + s.id, ...corner(`step:${id}:${s.id}`, 14, { order: i }), style: { ...at(x, 80), width: `${Math.max(gap - 14, 150)}px` } }, s.title) : null];
    }),
    all.map((d) => { const x = gap * d.step - 1; return [h("div.spot.front", { "data-id": "o" + d.who, style: at(x, 9) }, roaming(`orb:${id}:${d.who}`, d.who, 46, mood(d.who), d.step)),
      gap >= 170 ? h("div.says" + (d.stuck ? ".stuck" : ""), { "data-id": "y" + d.who, ...corner(`says:${id}:${d.who}`, 1, { order: d.step, delay: 0.04 }), style: { ...at(x + 51, 9), "max-width": `${gap - 62}px` } }, d.says) : null]; }),
    p.state === "ready" ? atWork(p).map((d, k) => h("div.spot.front", { "data-id": "o" + d.id, style: at(wide - 48 - k * 52, 9) }, roaming(`orb:${id}:${d.id}`, d.id, 46))) : null);
}
const room = () => (root.querySelector(".scroll") || root).clientWidth - (S.wide && !root.querySelector(".scroll") ? 424 : 0);

// The whole plan as a path from top to bottom.
function planPath(p) {
  tracks.push(p);
  const id = p.project_id, all = stands(p), on = (i) => all.find((d) => d.step === i), loose = p.asks.filter((a) => !all.some((d) => d.who === a.who)), change = T("Change the name or who works on it");
  return [h("div.head.tight", h("h1.name", corner(`title:${id}`, 30), p.title), h("button.tool2", { title: change, "aria-label": change, onclick: () => { local.form = null; page({ editing: true, creating: true }); } }, sym("pencil", 15, "medium")), h("span.gap"),
    p.state === "ready" ? [...atWork(p)].reverse().map((d) => roaming(`orb:${id}:${d.id}`, d.id, 48)) : null,
    ["running", "paused"].includes(p.state) ? h("span.quietacts", h("button", { onclick: () => team(p.state === "paused" ? "resume" : "pause") }, T(p.state === "paused" ? "Resume" : "Pause")), h("button", { onclick: () => team("stop") }, T("Stop"))) : null),
  planLine(p) ? h("p.under", planLine(p)) : null,
  h("div.crew", crew().map((c) => h("button", { "data-id": c.id, title: T("Change the tool or model {0} works with", c.name), "aria-haspopup": "menu", "aria-label": T("{0} works with {1}", c.name, modelName(c.engine, c.model)), onclick: (e) => choose(toolRows(c.engine, c.model, (engine, model) => worksWith(c, engine, model)), e) },
    orb(c.color, 20, "calm", { still: true }), h("b", c.name), h("span", modelName(c.engine, c.model)), sym("chevron.down", 9, "bold")))),
  p.state === "ready" ? ready(p) : null,
  p.checking ? h("div.checking", { role: "status" }, spin(), h("span", h("b", T("The coordinator is testing the work")), h("small", p.checking))) : p.report && p.report.length ? findings(p.report) : null,
  h("div.path", p.steps.map((s, i) => stepRow(p, s, i, on(i), i === p.steps.length - 1))),
  loose.length ? h("div.loose", loose.map((a) => askRow(p, a))) : null,
  p.problems.filter((x) => x.open).map((x) => h("div.problem", { "data-id": "x" + x.id, ...arrives(`problem:${x.id}`, p.steps.length) }, orb(color(x.who), 28, "stuck"), h("span", h("b", T("Problem: ")), x.text), h("button.quietly", { onclick: () => team("problem.close", { id: x.id, project: id }) }, T("Solved"))))];
}

// It holds at once, also in the middle of a step.
function worksWith(c, engine, model) { if (engine !== c.engine || model !== (c.model || "")) team("colleague.save", { colleague: { id: c.id, name: c.name, engine, model } }); }
// Who does a step that is not finished, and with which model.
function worker(p, s, here) {
  const engine = s.engine || "", model = s.model || "", own = engine ? modelName(engine, model) : "";
  const give = (who, e, m) => { const c = colleague(who); if (c && (who !== s.who || e !== engine || m !== model)) team("step.assign", { id: s.id, colleague: { id: who, name: c.name, engine: e, model: m }, project: p.project_id }); };
  return h("button.worker", { title: T("Change who does this step, or the model for it"), "aria-haspopup": "menu", "aria-label": T("{0} is done by {1}. Change", s.title, nameOf(s.who)) + (own ? `, ${own}` : ""), onclick: (e) => choose(workerRows(cast(), s.who, engine, model, s.status === "working", give), e) },
    here ? null : h("span", nameOf(s.who)), own ? h("b", own) : here ? h("span", T("Model")) : null, sym("chevron.down", 9, "bold"));
}
// Whether Colleo itself ran a passing test of a finished step.
const proof = (passed) => h("span.proof" + (passed ? ".good" : ""), { title: T(passed ? "Colleo ran the test itself and it passed." : "Nothing could be run to prove this step."), "aria-hidden": "true" }, sym(passed ? "checkmark.seal.fill" : "questionmark.circle", 11, "semibold"), T(passed ? "Tested" : "Not tested"));
// What the coordinator found, what is missing first.
function findings(all) {
  const met = all.filter((x) => x.result === "met").length, order = ["missing", "unsure", "met"].flatMap((r) => all.filter((x) => x.result === r));
  const title = all.some((x) => !x.what) ? T("The coordinator could not test the work") : met === all.length ? T("The coordinator tried everything you asked for, and it works") : T("The coordinator tested the work: {0} of {1} things are right", met, all.length);
  return h("div.findings", h("b", title), order.map((x) => h("div." + x.result, h("i", { role: "img", "aria-label": T({ met: "Works", missing: "Missing" }[x.result] || "Could not be tested") }, sym({ met: "checkmark", missing: "xmark" }[x.result] || "questionmark", 11, "bold")), h("span", x.what ? h("b", x.what) : null, x.how ? h("small", x.how) : null))));
}
// For what should never happen by a slip: it fills while held and acts when full. With the keyboard it asks once more instead.
function holdButton(title, question, act) {
  const b = h("button.tb.hold", h("i"), h("span", T(title))), row = h("span.holdrow", { "data-id": "hold", "data-keep": true }, b);
  let timer = null, from = null;
  const over = (short) => { if (!timer) return; clearTimeout(timer); timer = null; b.classList.remove("held"); if (short && !row.querySelector("small")) row.append(h("small", T("Keep holding until it is full"))); };
  b.onpointerdown = (e) => {
    if (e.button) return;
    b.setPointerCapture(e.pointerId);
    from = [e.clientX, e.clientY];
    b.classList.add("held");
    timer = setTimeout(() => { over(false); const s = row.querySelector("small"); if (s) s.remove(); act(); }, 1200);
  };
  b.onpointermove = (e) => { if (timer && Math.hypot(e.clientX - from[0], e.clientY - from[1]) > 40) over(true); };
  b.onpointerup = b.onpointercancel = () => over(true);
  b.onclick = (e) => { if (e.detail === 0) ask(question, "", title, act, ""); }; // Enter, Space and screen readers
  return row;
}

function stepRow(p, s, i, stand, last) {
  const id = p.project_id, done = s.status === "done", open = !!stand || local.opened.has(s.id), ask = stand && p.asks.find((a) => a.who === stand.who), desk = stand && S.desks[stand.who], live = desk && desk.pid;
  const flip = () => { if (local.opened.has(s.id)) local.opened.delete(s.id); else local.opened.add(s.id); again(); };
  return h("div.row" + (stand ? ".stand" : "") + (open ? ".open" : ""), { "data-id": s.id },
    h("div.post", dot(p, s, i, !!stand, 18), last ? h("i.end", goes_(`end:${id}`, { size: 1, order: p.steps.length })) : null, stand ? roaming(`orb:${id}:${stand.who}`, stand.who, 60, mood(stand.who), i) : null),
    h("div.about", h("div.whatrow", h("button.what", { disabled: !!stand, "aria-label": `${s.title}, ${nameOf(s.who)}, ${T(done ? (s.proof === "none" ? "done, not tested" : "done") : stand ? "being worked on" : "not started")}`, onclick: flip }, h("span" + (done ? ".done" : ""), corner(`step:${id}:${s.id}`, stand ? 20 : 16, { order: i }), s.title), h("span.gap"), done && s.proof ? proof(s.proof === "passed") : null, done && !stand ? h("small", arrives(`name:${id}:${s.id}`, i), nameOf(s.who)) : null), done ? null : h("span", { "data-id": "worker", ...arrives(`name:${id}:${s.id}`, i) }, worker(p, s, !!stand))),
      ask ? [h("p.wants", { "data-id": "q" + ask.id, ...arrives(`question:${ask.id}`, i) }, T("{0} asks: {1}", nameOf(stand.who), ask.prompt)), h("div.acts", { "data-id": "a" + ask.id, ...corner(`ask:${ask.id}`) }, answers(p, ask))]
        : stand ? h("p.now", { "data-id": "now", ...corner(`says:${id}:${stand.who}`, 1, { order: i, delay: 0.04 }) }, `${nameOf(stand.who)}: ${stand.says}`) : null,
      open && (s.details.length || s.note || (s.checks || []).length || s.unproven) ? h("div.details", { "data-id": "more", ...arrives(`details:${id}:${s.id}`, i) }, s.details.map((d) => h("div", h("i" + (d.done ? ".good" : ".bullet"), d.done ? sym("checkmark", 11, "bold") : null), h("span", d.text))), (s.checks || []).map((c) => h("div.ran", h("i", sym("terminal", 11)), h("code", c))), s.unproven ? h("p", T("Not tested: {0}", s.unproven)) : null, s.note ? h("p", s.note) : null) : stand ? h("div.details") : null),
    live ? h("button.thumb", { "data-id": "live", "aria-label": T("Watch {0} live", nameOf(stand.who)), onclick: () => page({ stage: stand.who, tab: "Stage" }) }, thumb(stand.who, true, goes_(`win:${id}:${stand.who}`, { order: i, from: `orb:${id}:${stand.who}` }))) : null);
}
const thumb = (who, tagged, more) => h("div.livethumb" + (tagged ? "" : ".low"), more, liveArea(who), tagged ? h("span.tagl", h("i"), T("Live")) : null);

function ready(p) {
  const c = p.changes, names = (c && c.names) || [];
  return h("div.readybox", h("b", T((p.report || []).some((x) => x.result === "missing") ? "Not everything you asked for is there" : "Every step is done")), h("p", c ? T("{0} files changed: {1} lines added, {2} removed. Your folder is unchanged until you merge.", c.files, c.added, c.removed) : T("Your folder is unchanged until you merge.")),
    names.length ? h("pre", names.slice(0, 8).join("\n") + (names.length > 8 ? "\n" + T("and {0} more", names.length - 8) : "")) : null,
    h("div.acts", holdButton("Hold to merge into my folder", "Merge the finished work into your folder?", () => team("merge", { ok: true, project: p.project_id })), c && c.patch ? teamBtn("See the changes", () => post("open_patch", { path: c.patch }), { quiet: true }) : null));
}

// ---- the form: a project in one sentence

let ruler = null;
const wideAs = (text) => { ruler ||= document.createElement("canvas").getContext("2d"); ruler.font = "600 34px " + getComputedStyle(document.body).fontFamily; return ruler.measureText(text).width - 1.4 * text.length; }; // the letters are set closer than the font has them
window.picked_folder = (path, history) => { const f = local.form; if (!f || !path) return; f.folder = path; f.history = history; f.title ||= inFolder(path); again(); };

function projectForm(p) {
  const f = (local.form ||= { title: p ? p.title : "", folder: "", history: true, work: "", sent: null, sure: false, members: new Set(p ? p.colleagues.map((d) => d.id) : cast().length === 1 ? [cast()[0].id] : []) });
  const now = shown() && shown().project_id;
  if (f.sent !== null && now && now !== f.sent) { local.form = null; post("team_show", { id: now }); }
  const chosen = cast().filter((c) => f.members.has(c.id)), fresh = !!f.folder && !f.history;
  const missing = !chosen.length ? "Choose who works on it." : !p && !f.folder ? "Choose a folder." : "";
  const busy = (id) => underWay().find((x) => (!p || x.project_id !== p.project_id) && x.steps.some((s) => s.who === id && s.status !== "done"));
  const input = (key, example, label) => h("input.slot", { "data-id": key, value: f[key], placeholder: T(example), "aria-label": T(label), style: { width: `${Math.min(560, Math.max(150, wideAs(f[key] || T(example)) + 14)) + 34}px` }, oninput: (e) => { f[key] = e.target.value; again(); } });
  const save = () => {
    const to = chosen.map((c) => c.id);
    if (p) { team("project.save", { text: f.title, to, project: p.project_id }); local.form = null; post("team_show", { id: p.project_id }); } else {
      f.sent = now || "";
      team("project.new", { text: f.title, to, ok: fresh || null, folder: f.folder, work: f.work.trim() || null });
    }
  };
  const remove = () => { if (f.sure) { team("project.remove", { project: p.project_id }); local.form = null; page({ creating: false, home: true }); } else { f.sure = true; again(); } };
  return [h("div.sentence", h("div", h("span.slot.who", chosen.slice(0, 3).map((c) => orb(c.color, 36)), h("span" + (chosen.length ? "" : ".none"), chosen.length ? plural(chosen.map((c) => c.name)) : T("Nobody yet"))), h("span", T(chosen.length === 1 ? "works on" : "work on"))),
    h("div", input("title", "New website", "Name of the project"), p ? null : [h("span", T("in the folder")), h("button.slot" + (f.folder ? "" : ".none"), { title: f.folder, "aria-label": f.folder ? T("Folder: {0}", f.folder) : T("Choose the folder"), onclick: () => post("pick_folder") }, f.folder ? inFolder(f.folder) : T("Choose…"))]),
    p ? null : h("div", h("span", T("and first they")), input("work", "add a contact form", "What they do first. You can leave this empty."))),
  fresh ? h("p.under", T("“{0}” has no version history (git) yet. Colleo starts one, so your colleagues can work on copies.", inFolder(f.folder))) : null,
  h("div", h("h2", T("Who should work on it?")), h("div.choice", cast().map((c) => {
    const on = f.members.has(c.id), b = busy(c.id);
    return h("button" + (on ? ".on" : ""), { "data-id": c.id, "aria-pressed": String(on), onclick: () => { if (on) f.members.delete(c.id); else f.members.add(c.id); again(); } }, h("span.big", orb(c.color, 72, on ? "talking" : "calm"), on ? h("i.chosen", sym("checkmark", 11, "heavy")) : null), h("b", c.name), h("small", c.role || ""), b ? h("small.busy", T("Busy with {0}", b.title)) : null);
  }))),
  S.problem ? h("p.why2", S.problem) : null,
  h("div.formend", teamBtn(p ? "Save" : f.work ? "Make the plan" : "Create the project", save, { quiet: !!missing, disabled: !!missing }), h("span", T(missing || (p ? "" : "You see the plan before anyone starts."))), h("span.gap"),
    p && !isOn(p) ? h("button.quietly" + (f.sure ? ".bad" : ""), { onclick: remove }, T(f.sure ? "Really remove it? Your folder stays." : "Remove the project")) : null)];
}

// ---- the board

const TILTS = [-1.6, 1.1, -0.7, 1.7, -1.1];
const ago = (t) => { const s = Date.now() / 1000 - t, f = new Intl.RelativeTimeFormat(lang(), { numeric: "auto" }); return s < 45 ? f.format(0, "second") : s < 3600 ? f.format(-Math.max(1, Math.round(s / 60)), "minute") : s < 86400 ? f.format(-Math.round(s / 3600), "hour") : f.format(-Math.round(s / 86400), "day"); };
function arranged(pins, order) { // new ones first, then as the user arranged them
  const known = new Map(pins.map((p) => [p.id, p])), set = new Set(order);
  return [...pins.filter((p) => !set.has(p.id)), ...order.map((id) => known.get(id)).filter(Boolean)];
}
function board(p) {
  const id = p.project_id, pins = arranged(S.team.board.filter((x) => x.kind !== "slides"), S.order[id] || []), one = pins.find((x) => x.id === local.pin);
  if (S.newPins) post("team_saw", { what: "board" });
  let inside;
  if (one) inside = pinPage(p, one);
  else if (!pins.length) inside = h("div.nothing", h("h2", T("Nothing on the board yet")), h("p", T("Your colleagues put pictures, videos, links and notes here as they work.\nDrop a file here or write a note below, and they can all read it.")));
  else {
    const n = Math.max(1, Math.min(5, Math.floor((room() - 128 + 40) / 330))), firsts = new Set([...new Map([...pins].reverse().map((x) => [x.who, x.id])).values()]); // where each author stands
    inside = h("div.columns", { "data-id": "columns" + n }, Array.from({ length: n }, (_, c) => h("div", { "data-id": String(c) }, pins.map((x, i) => (i % n === c ? pinned(p, pins, x, i, firsts.has(x.id)) : null)))));
  }
  const over = (on) => { if (!!local.dropping !== on) { local.dropping = on; again(); } };
  return h("div.boardpage" + (local.dropping ? ".dropping" : ""), { ondragover: (e) => { e.preventDefault(); over(true); }, ondragleave: (e) => { if (!e.currentTarget.contains(e.relatedTarget)) over(false); },
    ondrop: (e) => { e.preventDefault(); over(false); for (const u of e.dataTransfer.getData("text/uri-list").split(/\r?\n/)) if (u.startsWith("file://")) team("board.add", { text: "", file: decodeURIComponent(new URL(u).pathname) }); } }, inside);
}
function pinned(p, pins, x, i, author) { // hangs a little crooked and straightens under the pointer
  const go = `pin:${x.id}`, put = (target) => post("board_order", { project: p.project_id, order: moved(pins.map((y) => y.id), x.id, target) });
  const down = (e) => {
    if (e.button) return;
    const el = e.currentTarget, s = document.querySelector(".space").getBoundingClientRect(), from = [e.clientX, e.clientY];
    let grip = null, trail = [];
    const move = (m) => {
      const x2 = m.clientX - s.left, y2 = m.clientY - s.top;
      if (!grip) {
        if (Math.hypot(m.clientX - from[0], m.clientY - from[1]) < 6) return;
        const a = motion.at(go);
        if (!a) return;
        grip = [a[0] - (from[0] - s.left), a[1] - (from[1] - s.top)];
        motion.grab(go);
        el.setPointerCapture(e.pointerId);
        el.classList.add("carried");
      }
      trail = [...trail, [performance.now(), x2, y2]].slice(-5);
      motion.drag(go, x2 + grip[0], y2 + grip[1]);
    };
    const up = () => {
      el.onpointermove = el.onpointerup = el.onpointercancel = null;
      if (!grip) return;
      el.classList.remove("carried");
      el._dragged = performance.now();
      const [a, b] = [trail[0], trail[trail.length - 1]], dt = Math.max(0.016, (b[0] - a[0]) / 1000), v = [(b[1] - a[1]) / dt, (b[2] - a[2]) / dt];
      const end = [b[1] + grip[0] + v[0] * 0.18, b[2] + grip[1] + v[1] * 0.18];
      const near = pins.map((y) => [y.id, motion.bodies.get(`pin:${y.id}`)]).filter(([, o]) => o).map(([k, o]) => [k, Math.hypot(o.goal[0] - end[0], o.goal[1] - end[1])]).sort((c, d) => c[1] - d[1])[0];
      motion.release(go, ...v);
      if (near && near[0] !== x.id) put(near[0]);
    };
    el.onpointermove = move;
    el.onpointerup = el.onpointercancel = up;
  };
  return h("div.hangs", { "data-id": go, ...goes_(go, { order: i, from: `orb:${p.project_id}:${x.who}` }), onpointerdown: down },
    h("button.pinned", { style: { "--tilt": `${TILTS[x.id % TILTS.length]}deg` }, onclick: (e) => { if (performance.now() - (e.currentTarget.parentNode._dragged || 0) < 80) return; local.pin = x.id; again(); }, onkeydown: (e) => { if (e.key === "Home") put(pins[0].id); } }, piece(p, x, author)));
}
function moved(ids, id, target) { const i = ids.indexOf(id), j = ids.indexOf(target); if (i < 0 || j < 0) return ids; const out = ids.filter((x) => x !== id); out.splice(j, 0, id); return out; }

// The user's words are a sticky note; everything else is a card.
function piece(p, x, author) {
  if (x.kind === "text" && x.who === "you") return h("div.sticky", x.text || x.title);
  const picture = ["image", "video", "pdf"].includes(x.kind), u = web(x.link);
  return h("div.pincard" + (picture ? ".pictured" : ""), picture ? pinPicture(x) : null, x.title !== x.text || picture ? h("b", x.title) : null, x.text && !picture ? h("p" + (x.kind === "text" ? "" : ".soft"), x.text) : null,
    u ? h("span.goto", sym("arrow.up.right.square", 13.5, "medium"), u.host) : null, by(p, x, author));
}
const by = (p, x, author) => h("div.by", colleague(x.who) ? (author ? roaming(`orb:${p.project_id}:${x.who}`, x.who, 22) : orb(color(x.who), 22)) : null, h("b", nameOf(x.who)), h("small", ago(x.at)));
function pinPicture(x, fit) {
  const of = x.kind === "pdf" ? `colleo://app/pdf/0/${encodeURIComponent(x.file)}` : file(x.file);
  return h("div.pinpic" + (fit ? ".fit" : ""), sym({ video: "film", pdf: "doc.richtext" }[x.kind] || "photo", 24), x.kind === "video" ? [movie(x), h("i.play", svg("-59 -59 118 118", 40, 40, "M-16-22Q-16-29-9-26L25-5Q31 0 25 5L-9 26Q-16 29-16 22Z", 1, "fill"))] : h("img", { src: of, alt: "", draggable: "false", onerror: (e) => { e.target.style.visibility = "hidden"; } }));
}
// A film plays from memory: the page's own addresses are not for the player.
const films = {};
function movie(x, controls) {
  const v = h("video", { "data-keep": true, "data-id": "film" + x.id + (controls ? "c" : ""), preload: "metadata", muted: !controls, controls: !!controls });
  (films[x.file] ||= fetch(file(x.file)).then((r) => r.blob()).then((b) => URL.createObjectURL(b))).then((u) => { v.src = u + (controls ? "" : "#t=0.1"); }, () => {});
  return v;
}
window.pdf_pages = (path, n) => { local.pages[path] = n; again(); };
const pagesOf = (path) => { if (!(path in local.pages)) { local.pages[path] = 0; post("pdf_pages", { path }); } return local.pages[path] || 1; };
const pdfPage = (path, n) => h("img.pdfpage", { "data-id": "p" + n, src: `colleo://app/pdf/${n}/${encodeURIComponent(path)}`, alt: T("Page {0}", n + 1), draggable: "false" });

function pinPage(p, x) {
  const u = web(x.link), c = colleague(x.who), out = () => { local.pin = null; again(); };
  return h("div.pinpage", { "data-id": "pin" + x.id }, h("button.back", { onclick: out }, sym("chevron.left", 13, "medium"), T("Back to the board")), h("h2", x.title), by(p, x),
    x.kind === "image" ? pinPicture(x, true) : x.kind === "video" ? movie(x, true) : x.kind === "pdf" ? h("div.pdf", Array.from({ length: pagesOf(x.file) }, (_, n) => pdfPage(x.file, n))) : null,
    x.text && x.text !== x.title ? h("p.said", styled(x.text)) : null,
    h("div.acts", u ? h("button.tb", { onclick: () => post("link", { url: x.link }) }, T("Open {0}", u.host)) : null, c ? h("button.tb.quiet", { onclick: () => { const w = writing("bar"); w.text = (w.text.trim() ? w.text.trim() + " " : "") + `@${c.name} ${T("about “{0}”: ", x.title)}`; w.cursor = w.text.length; w.moved = true; again(); } }, T("Ask {0} about it", c.name)) : null, h("span.gap"),
      h("button.quietly", { onclick: () => { team("board.remove", { id: String(x.id) }); out(); } }, T("Take off the board"))));
}

// ---- the stage: a colleague's window live, or a presentation they made

function showcase(p) {
  const id = p.project_id, shows = S.team.board.filter((x) => x.kind === "slides"), people = p.colleagues.filter((d) => d.state !== "idle" || S.desks[d.id]).map((d) => d.id), working = people.filter((w) => S.desks[w] && S.desks[w].pid), online = p.colleagues.map((d) => d.id).filter((w) => S.browse.pages[w]), live = [...working, ...online];
  const known = S.onStage && (people.includes(S.onStage) || online.includes(S.onStage) || shows.some((x) => `pin:${x.id}` === S.onStage));
  const on = known ? S.onStage : live[0] || (shows[0] && `pin:${shows[0].id}`) || people[0];
  if (!on) return h("div.nothing.low", h("h2", T("The stage is empty")), h("p", T("When a colleague works in an app, you see the window here, live.\nPresentations they make for you appear here too.")));
  const deskOf = (w) => p.colleagues.find((d) => d.id === w), show = shows.find((x) => `pin:${x.id}` === on);
  const choose = (key, who, title, say, desk) => h("button.choose", { "data-id": key, "aria-label": T("Show {0}, {1}", title, say), onclick: () => page({ stage: key }) }, desk && desk.pid ? thumb(who, false, goes_(`win:${id}:${who}`, { from: `orb:${id}:${who}` })) : null,
    h("div", key.startsWith("pin:") ? roaming(`orb:${key}`, who, 30) : roaming(`orb:${id}:${who}`, who, 30, desk ? "thinking" : "calm"), h("span", h("b", title), h("small", say))));
  let main;
  if (show) main = h("div", { "data-id": "show" + show.id, ...goes_(`show:${show.id}`) }, slideShow(show));
  else if (!working.includes(on) && online.includes(on)) {
    const d = deskOf(on);
    main = [h("div.stagepage2", { "data-id": "site" + on, ...goes_(`win:${id}:${on}`, { from: `orb:${id}:${on}` }) }, pageCard(on)), stageCaption(p, on, d)];
  } else {
    const d = deskOf(on);
    main = [h("div.stagewindow", { "data-id": "win" + on, ...goes_(`win:${id}:${on}`, { from: `orb:${id}:${on}` }) }, tile(on)),
      stageCaption(p, on, d)];
  }
  return h("div.stagepage", h("div.onstage", main), people.length + shows.length > 1 ? h("div.also", h("h3", T("Also on")), people.filter((w) => w !== on).map((w) => choose(w, w, nameOf(w), S.desks[w] ? T("Live in {0}", S.desks[w].app) : doing(deskOf(w)), S.desks[w])),
    shows.filter((x) => x !== show).map((x) => choose(`pin:${x.id}`, x.who, x.title, T("Presentation by {0}", nameOf(x.who)), null))) : null);
}

// Who is on, with what, and at which step of the plan.
function stageCaption(p, who, d) {
  const desk = S.desks[who], i = p.steps.findIndex((s) => s.id === d.step);
  return h("div.caption", { "data-id": "cap" + who }, roaming(`orb:${p.project_id}:${who}`, who, 56, mood(who)), h("div", h("b", `${nameOf(who)}: ${doing(d)}`), h("small", [desk ? T("Live in {0}", desk.app) : "", i >= 0 ? T("Step {0} of {1}, {2}", i + 1, p.steps.length, p.steps[i].title) : ""].filter(Boolean).join(". "))));
}

function slideShow(x) {
  const st = (local.slides[x.id] ||= { at: 0, playing: false }), n = Math.max(1, x.slides.length || pagesOf(x.file)), s = x.slides[Math.min(st.at, x.slides.length - 1)];
  const tells = x.slides.some((y) => y.say) && !S.team.meeting, stop = () => { st.playing = false; post("hush"); };
  const tell = () => { const y = x.slides[st.at]; st.playing = true; st.heard = false; post("present", { who: x.who, text: y.say || y.title || T("Next.") }); };
  local.showing = x.id;
  if (st.playing) { // the next page once this one is told
    if (S.speaking) st.heard = true;
    else if (st.heard) { if (st.at + 1 < n) { st.at += 1; tell(); again(); } else st.playing = false; }
  }
  const go = (to) => { if (st.playing) stop(); st.at = to; again(); };
  local.turn = (by) => { if (st.at + by >= 0 && st.at + by < n) go(st.at + by); };
  const turn = (way, name, can, to) => h("button.turnb", { "aria-label": T(name), title: T(name), disabled: !can, onclick: () => go(to) }, sym("chevron." + way, 13, "semibold"));
  return h("div.slideshow", h("div.slidebox", s ? slideCard(s, TINTS[color(x.who)] || TINTS.slate, st.at) : pdfPage(x.file, st.at)),
    h("div.under2", orb(color(x.who), 30, st.playing ? "talking" : "calm"), h("span", h("b", x.title), h("small", T("{0}, {1} of {2}", nameOf(x.who), st.at + 1, n))), h("span.gap"),
      turn("left", "Previous slide", st.at > 0, st.at - 1), turn("right", "Next slide", st.at + 1 < n, st.at + 1),
      tells ? h("button.tb", { onclick: () => { if (st.playing) stop(); else tell(); again(); } }, st.playing ? T("Stop") : T("Let {0} present", nameOf(x.who))) : null));
}
const slideCard = (s, tint, n) => h("div.slide", { "data-id": "slide" + n, style: { "--tint": tint } }, h("div", s.title ? h("h3" + (s.points.length || s.text ? "" : ".alone"), s.title) : null, s.points.map((t) => h("p.point", t)), s.text ? h("p", s.text) : null), s.image ? h("img", { src: file(s.image), alt: "", draggable: "false" }) : null);

// A window with its buttons, or the colleague who has none open. The card is
// made once and stays; `mount` fills its place.
const cards = {};
function tile(who) {
  const desk = who === "colleo" ? S.agent : S.desks[who];
  if (desk && desk.pid) return h("div.tile", { "data-id": "tile" + who, "data-keep": true, "data-surface": who });
  const d = underWay().map((p) => p.colleagues.find((x) => x.id === who)).find((x) => x && x.state !== "idle");
  return h("div.tile.off", { "data-id": "off" + who }, orb(color(who), 110, mood(who)), h("b", nameOf(who)), h("small", d ? doing(d) : T("Free")));
}
function mount() {
  const there = new Set();
  for (const place of root.querySelectorAll("[data-surface]")) {
    const who = place.dataset.surface, desk = who === "colleo" ? S.agent : S.desks[who];
    if (!desk) continue;
    there.add(who);
    if (!place.firstChild) {
      const act = (what, more) => (what === "nudge" ? (who === "colleo" ? post("ask", more) : team("say", { text: more.text, to: [who] })) : what === "steer" || what === "size" ? null : who === "colleo" ? post({ pause: "pause", resume: "resume", take: "preview_take" }[what]) : post("desk", { who, what: what === "resume" ? "pause" : what }));
      place.append((cards[who] = new Surface(act, { who, stays: true })).el);
    }
    cards[who].show({ app: nameOf(who), in: who === "colleo" ? "" : desk.app, state: desk.paused ? "Paused" : "Working", paused: desk.paused, handsOn: desk.handsOn, cursor: desk.cursor, expanded: true });
  }
  for (const who of Object.keys(cards)) if (!there.has(who)) delete cards[who];
  for (const area of root.querySelectorAll(".livethumb [data-live]")) { area._cursor = (S.desks[area.dataset.live] || {}).cursor; fitShot(area); }
  // Only what is looked at is filmed.
  const seen = [...new Set([...root.querySelectorAll("[data-live]")].map((e) => e.dataset.live))].sort(), ask = JSON.stringify([seen, !!there.size]);
  if (ask !== watched) { watched = ask; post("watch", { who: seen, large: !!there.size }); }
}
let watched = "[[],false]";

// The wall: every window side by side, on a screen of its own.
function wall() {
  const people = [...new Set(underWay().flatMap(atWork).map((d) => d.id))], all = [...(S.agent ? ["colleo"] : []), ...people];
  if (!all.length) return h("div.nothing.mid", h("h2", T("Nobody is working")), h("p", T("The windows your agents work in appear here.")));
  const columns = Math.ceil(Math.sqrt(all.length));
  return h("div.grid", { style: { "grid-template-columns": `repeat(${columns}, 1fr)` } }, all.map(tile));
}

// ---- the chat

function chat() {
  const p = shown(), posts = (S.team && S.team.posts) || [], asks = p ? p.asks : [], people = p ? crew() : [], projects = (S.team && S.team.projects) || [];
  if (S.newPosts && (PAGE === "dashboard" || document.hasFocus())) post("team_saw", { what: "chat" });
  const you = posts.map((x) => x.who).lastIndexOf("you"), later = new Set(posts.slice(you + 1).map((x) => x.who));
  const reading = you < 0 ? [] : people.filter((c) => posts[you].text.toLowerCase().includes("@" + c.name.toLowerCase()) && !later.has(c.id) && ["working", "stuck"].includes((p.colleagues.find((d) => d.id === c.id) || {}).state)).map((c) => c.name);
  return h("div.chatpage", { "data-id": "chatpage" },
    h("header", h("label.which", { title: T("Switch to another project's chat") }, h("b", p ? p.title : T("Team chat")), projects.length > 1 ? [sym("chevron.down", 10, "bold"), h("select", { "aria-label": T("Switch to another project's chat"), value: p ? p.project_id : "", onchange: (e) => post("team_chat", { id: e.target.value }) }, projects.map((x) => h("option", { value: x.id }, x.title)))] : null), h("span.gap"),
      people.slice(0, 6).map((c) => h("button", { title: T("Write to {0}", c.name), "aria-label": T("Write to {0}", c.name), onclick: () => writeTo("chat", c.name) }, orb(c.color, 24, mood(c.id))))),
    h("div.talks", { "data-id": "talks", "data-last": `${posts.length ? posts[posts.length - 1].id : 0}/${asks.length}` },
      posts.length ? null : h("p.hint2", T("Progress, questions and problems appear here. Write to everyone, or type @ to pick a colleague.")),
      posts.map((x, i) => talkLine(x, posts[i - 1])), asks.map((a) => question(a))),
    reading.length ? h("p.reading", { "data-id": "reading" }, reading.length === 1 ? T("{0} is reading it…", reading[0]) : T("{0} are reading it…", plural(reading))) : null,
    h("div.chatend", { "data-id": "end" }, composer("chat", { hint: "Message the team, @ for someone", names: people, off: !p, main: { title: "Send", run: (t) => team("say", { text: t, project: p.project_id }) } })));
}
function dayOf(at) {
  const d = new Date(at * 1000), days = Math.round((new Date().setHours(0, 0, 0, 0) - new Date(d).setHours(0, 0, 0, 0)) / 864e5);
  return days === 0 ? T("Today") : days === 1 ? T("Yesterday") : d.toLocaleDateString(lang(), { weekday: "long", day: "numeric", month: "long" });
}
function talkLine(x, before) {
  const day = !before || new Date(before.at * 1000).toDateString() !== new Date(x.at * 1000).toDateString();
  const on = !day && before.who === x.who && before.kind === x.kind && x.kind === "chat" && x.at - before.at < 300, c = colleague(x.who);
  const top = day ? h("div.day", { "data-id": "day" + x.id }, dayOf(x.at)) : null;
  if (x.who === "you" && x.kind !== "board") return [top, h("div.mine" + (on ? ".on" : ""), { "data-id": "post" + x.id, role: "group", "aria-label": T("You: {0}", x.text) }, h("span", styled(x.text)))];
  return [top, h("div.theirs" + (on ? ".on" : ""), { "data-id": "post" + x.id }, on ? h("i.space28") : c ? h("button", { title: T("Write to {0}", c.name), "aria-label": T("Write to {0}", c.name), onclick: () => writeTo("chat", c.name) }, orb(c.color, 28)) : mini(28),
    h("div", on ? null : h("div.from", h("b", nameOf(x.who)), h("small", new Date(x.at * 1000).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" }))),
      x.kind === "board" ? h("button.toboard", { onclick: () => post("team_show", { tab: x.text.startsWith("Presentation") ? "Stage" : "Board" }) }, x.text) : h("p", x.kind === "error" ? h("b.bad", T("Problem: ")) : null, styled(x.text))))];
}
const question = (a) => h("div.decide", { "data-id": "ask" + a.id }, h("div.theirs", orb(color(a.who), 28, "stuck"), h("div", h("b", T("{0} needs a decision", nameOf(a.who))), h("p", a.prompt))),
  a.options.length ? [a.options.map((o) => h("button.option2", { onclick: () => post("team_decide", { id: a.id, text: o }) }, o)), h("button.quietly", { onclick: () => post("team_answer", { id: a.id }) }, T("Something else…"))] : teamBtn("Answer", () => post("team_answer", { id: a.id })));

// ---- the meeting

function meeting() {
  const m = S.team && S.team.meeting;
  if (!m) return h("div.nothing.mid", h("p", T("The meeting is over.")));
  const live = m.state === "live", say = T(m.state === "minutes" ? "One moment…" : !live ? "Check the notes. Then everyone goes back to work." : "Just talk. Say a name to ask someone directly.");
  const send = (e) => { if (e.key !== "Enter" || e.isComposing || !e.target.value.trim()) return; post("meeting_say", { text: e.target.value }); e.target.value = ""; };
  return [h("div.table", { "data-id": "table" }, h("div.around" + (m.members.length > 4 ? ".many" : ""), m.members.map((id) => {
    const talks = live && S.speaking === id, turn = live && m.speaking === id && !S.speaking;
    return h("div", { "data-id": id }, orb(color(id), talks ? 150 : 84, talks ? "talking" : turn ? "thinking" : "calm"), h("b", nameOf(id)), h("small", T(talks ? "Speaking" : turn ? "Thinking" : "Work paused")));
  })), h("p.said2" + (live && S.caption ? ".on" : ""), live && S.caption ? S.caption : say),
  live && S.problem ? h("p.why2", S.problem) : null,
  live ? h("div.controls", { "data-id": "controls" }, h("button.glass.micb" + (S.muted || !S.listens ? ".off" : "") + (S.hearing ? ".solid-edge" : ""), { "aria-label": T(S.muted ? "Unmute" : "Mute"), title: T(S.muted ? "Unmute" : "Mute"), disabled: !S.listens, onclick: () => post("meeting_mute") }, sym(S.muted || !S.listens ? "mic.slash.fill" : "mic.fill", 18, "medium")),
    h("label.glass.say", { "data-id": "say" }, h("input", { "data-id": "type", placeholder: T("Or type…"), "aria-label": T("Or type…"), onkeydown: send })), teamBtn("End meeting", () => team("meeting.end"))) : null),
  h("div.minutes", { "data-id": "minutes" }, h("h3", T(live ? "Decided so far" : "What you decided")),
    m.state === "minutes" ? h("div.writing", spin(16), h("p", T("Writing the notes…"))) : m.decisions.length ? null : h("p", T(live ? "Nothing yet" : "Nothing")),
    m.decisions.map((d) => h("div", { "aria-label": `${nameOf(d.who)}: ${d.text}` }, orb(color(d.who), 18), h("span", d.text))), m.open.length ? [h("h3.open", T("Still open")), m.open.map((t) => h("p", t))] : null, h("span.gap"),
    m.state === "summary" ? [teamBtn(m.decisions.length ? "Confirm, back to work" : "Back to work", () => team("meeting.end", { ok: true })), m.decisions.length ? h("button.quietly", { onclick: () => team("meeting.end") }, T("Drop these notes")) : null] : null)];
}

// ---- the island: how the whole project is going, at the top of the screen

let over = false;
function island() {
  const p = underWay().find((x) => x.project_id === S.followed);
  if (!p) return null;
  const ask = p.asks.find((a) => a.id === S.ask), n = S.news, look = ask ? "ask" : over ? "open" : n ? "news" : "resting", several = underWay().length > 1;
  const pill = (title, act) => h("button.white", { onclick: (e) => { e.stopPropagation(); act(); } }, T(title)), open = (id) => (e) => { e.stopPropagation(); post("team_show", { id }); };
  const heads = look === "news" && colleague(n.who) ? orb(color(n.who), 19) : look === "ask" ? orb(color(ask.who), 19, "stuck") : atWork(p).slice(0, 3).map((d) => h("span.rim", { "data-id": d.id }, orb(color(d.id), 19, mood(d.id))));
  const amount = p.state === "paused" ? T("Paused") : percent(p), circle = svg("0 0 14 14", 14, 14, ["M7 1.3a5.7 5.7 0 1 1 0 11.4a5.7 5.7 0 1 1 0-11.4", "M7 1.3a5.7 5.7 0 1 1 0 11.4a5.7 5.7 0 1 1 0-11.4"], 2.6, "part");
  circle.lastChild.setAttribute("pathLength", "1");
  circle.lastChild.setAttribute("stroke-dasharray", `${p.progress} 2`);
  let more = null;
  if (look === "news") more = h("div.saying", h("b", n.text), several || n.kind === "present" ? h("small", several ? p.title : T("Click to watch")) : null);
  if (look === "ask") more = h("div.asking2", h("div.saying", h("b", ask.prompt), h("small", several ? T("{0} waits for your answer in {1}", nameOf(ask.who), p.title) : T("{0} waits for your answer", nameOf(ask.who)))),
    h("button.later", { title: T("It stays on the dashboard"), onclick: (e) => { e.stopPropagation(); post("team_aside", { id: ask.id }); } }, T("Later")), pill("Answer", () => post("team_answer", { id: ask.id })));
  if (look === "open") {
    const busy = atWork(p).find((d) => d.state === "working"), others = underWay().filter((x) => x !== p).slice(0, 3);
    more = [h("div.whole", h("div", h("b", p.title), h("span.gap"), h("small", T("{0} of {1} steps", doneOf(p), p.steps.length))),
      h("div.pieces", p.steps.map((s) => { const part = s.status === "done" ? 1 : s.details.length ? s.details.filter((d) => d.done).length / s.details.length : s.status === "working" ? 0.3 : 0; return h("i", h("u", { style: { width: `${part * 100}%`, "min-width": part ? "6px" : "0", background: s.status === "done" ? "#fff" : TINTS[color(s.who)] || TINTS.slate } })); })),
      h("div", h("small", busy ? `${nameOf(busy.id)}: ${doing(busy)}` : lineOf(p)), h("span.gap"), pill("Dashboard", () => post("team_show", { id: p.project_id })))),
    others.length ? h("div.rest2", others.map((o) => h("button", { onclick: open(o.project_id) }, h("span.heads", atWork(o).slice(0, 3).map((d) => orb(color(d.id), 16, "calm", { still: true }))), h("span", o.title), h("span.gap"), h("small" + (o.asks.length ? ".needs" : ""), o.asks.length ? T("Needs you") : o.state === "paused" ? T("Paused") : percent(o))))) : null];
  }
  const hover = (on) => { if (over !== on) { over = on; again(); } };
  return h("div.isle." + look, { "data-id": "isle", "data-hit": true, "aria-label": T("Project progress"), onmouseenter: () => hover(true), onmouseleave: () => hover(false), onclick: () => (look === "news" ? post("team_news") : post("team_show", { id: p.project_id })) },
    h("div.strip", { "data-id": "strip" }, h("span.heads", heads), h("span.gap"), look === "ask" ? h("b.needs", T("Needs you")) : h("b", amount), look !== "ask" && p.state !== "paused" ? circle : null), more ? h("div.below", { "data-id": look }, more) : null);
}

// ---- bubbles, the walkie-talkie, the frame around a borrowed screen

const answering = new Set();
function bubbles() {
  const several = ((S.team && S.team.projects) || []).length > 1;
  return S.bubbles.map((b) => {
    const on = answering.has(b.id), p = several && S.team.projects.find((x) => x.id === b.project), hold = (e, now) => post("bubble_hold", { id: b.id, on: now || answering.has(b.id) });
    const say = (e) => { if (e.isComposing) return; if (e.key === "Escape") { answering.delete(b.id); hold(e, false); post("unfocus"); again(); } if (e.key === "Enter" && e.target.value.trim()) { answering.delete(b.id); post("bubble_reply", { id: b.id, text: e.target.value }); post("unfocus"); } };
    return h("div.message", { "data-id": "b" + b.id, "aria-label": T("Message from {0}", nameOf(b.who)), onmouseenter: (e) => hold(e, true), onmouseleave: (e) => hold(e, false) }, orb(color(b.who), 38, "talking"),
      h("div.glass.solid-edge", { "data-hit": true }, h("header", h("b", nameOf(b.who)), p ? h("small", p.title) : null, h("span.gap"), h("button.close" + (on ? ".on" : ""), { "aria-label": T("Close"), onclick: () => post("bubble_close", { id: b.id }) }, sym("xmark", 10, "bold"))), h("p", b.text),
        on ? h("input", { "data-id": "answer", placeholder: T("Answer {0}…", nameOf(b.who)), onkeydown: say }) : h("div.acts2", h("button", { onclick: (e) => { answering.add(b.id); hold(e, true); post("focus"); again(); setTimeout(() => root.querySelector("input")?.focus(), 60); } }, T("Answer")), h("button.soft", { onclick: () => { post("team_chat", { id: b.project }); post("bubble_close", { id: b.id }); } }, T("Open the chat")))));
  });
}
function walkie() {
  const w = S.walkie;
  if (!w) return null;
  return h("div.glass.solid-edge.radio", { "data-hit": true }, w.who ? orb(color(w.who), 32, w.mine ? "calm" : "talking") : h("i.many", sym("dot.radiowaves.left.and.right", 17)), h("span", w.text), w.mine && !w.who ? h("div.waves", [0.5, 0.9, 0.7, 1, 0.6].map((k) => h("i", { style: { "--k": String(k) } }))) : null);
}
const borrowed = () => { const f = S.frame; return f ? [h("i.edge" + (f.paused ? ".paused" : ""), { style: { "--c": f.who ? TINTS[color(f.who)] || TINTS.slate : "var(--canopy)" } }), h("div.glass.solid-edge.notice", f.who ? orb(color(f.who), 26, f.paused ? "calm" : "thinking") : null, f.paused ? T("Paused. The mouse is yours.") : T("{0} is using your screen. Touch the mouse to pause.", f.who ? nameOf(f.who) : "Colleo"))] : null; };

// ---- drawing

const VIEWS = { dashboard, chat, meeting, wall, island, bubbles, walkie, frame: borrowed, browsing: pagePreview, browsed: largePage };
let lastPlace = null, lastTalk = "", played = null;
render = (s) => {
  motion.feel = FEELS[s.feel] || FEELS.showy;
  const board_ = PAGE === "dashboard" && cast().length, scroll = root.querySelector(".scroll");
  let turned = false;
  if (board_) {
    turned = place() !== lastPlace;
    if (turned) { lastPlace = place(); local.pin = null; local.turn = null; motion.enter(lastPlace, scroll ? scroll.scrollTop : 0); }
  }
  const dark = board_ && !isForm() && !S.home && S.tab === "Stage";
  document.documentElement.classList.toggle("night", !!dark);
  morph(root, h("div.team." + PAGE + (dark ? ".dark" : "") + (s.wide ? ".wide" : ""), VIEWS[PAGE]()));
  settleFields();
  const tab = root.querySelector(".parts .on:not(i)"), pill = root.querySelector(".parts i");
  if (tab) { pill.style.left = `${tab.offsetLeft}px`; pill.style.width = `${tab.offsetWidth}px`; }
  mount();
  lookPages(root);
  if (board_) {
    const space = root.querySelector(".space"), now = root.querySelector(".scroll");
    if (turned) now.scrollTop = 0;
    if (!space._watched) { space._watched = true; new ResizeObserver(() => measure(space)).observe(space); }
    for (const p of tracks) for (const x of p.steps) motion.fill(`${p.project_id}:${x.id}`, x.status === "done" ? 1 : 0);
    measure(space);
    motion.drawn();
    if (played === null) played = S.happened[0];
    if (S.happened[0] !== played) {
      played = S.happened[0];
      for (const [kind, p, who] of S.happened[1]) {
        if (kind === "finished") motion.celebrate(p, atWork(underWay().find((x) => x.project_id === p) || { colleagues: [], steps: [] }).map((d) => d.id));
        else motion.hop(`orb:${p}:${who}`, 0, kind === "moved" ? 1.3 : 0.5);
      }
    }
  }
  const talks = root.querySelector(".talks");
  if (talks && talks.dataset.last !== lastTalk) { talks.scrollTo({ top: talks.scrollHeight, behavior: lastTalk && !motion.still() ? "smooth" : "auto" }); lastTalk = talks.dataset.last; }
  if (["island", "bubbles", "walkie", "browsing", "browsed"].includes(PAGE)) rects();
};
motion.drawn = () => {
  const space = root.querySelector(".space");
  if (!space) return;
  draw(space);
  const lines = space.querySelector(".lines");
  if (!lines.firstChild) lines.append(svg("0 0 10 10", 10, 10, [], 4));
  const g = lines.firstChild, d = ["", "", ""];
  g.removeAttribute("viewBox");
  for (const p of tracks) {
    const id = p.project_id, dots = [...p.steps.map((s) => motion.at(`dot:${id}:${s.id}`)), motion.at(`end:${id}`)], green = motion.green(p);
    p.steps.forEach((s, i) => {
      const a = dots[i], b = dots[i + 1];
      if (!a || !b) return;
      [1, motion.filled(`${id}:${s.id}`), Math.min(1, Math.max(0, green - i))].forEach((k, n) => { if (k > 0.01) d[n] += `M${a[0].toFixed(1)} ${a[1].toFixed(1)}L${(a[0] + (b[0] - a[0]) * k).toFixed(1)} ${(a[1] + (b[1] - a[1]) * k).toFixed(1)}`; });
    });
  }
  while (g.childNodes.length < 3) g.append(document.createElementNS(NS, "path"));
  d.forEach((path, i) => { g.childNodes[i].setAttribute("class", ["way", "gone", "green"][i]); g.childNodes[i].setAttribute("d", path); });
  const sky = space.querySelector(".flights");
  sky.replaceChildren(...motion.flights.map((f) => { const l = motion.look(f.id), b = teamBtn(f.text, null, { quiet: f.quiet, plain: true }); if (l) Object.assign(b.style, { left: `${l.x}px`, top: `${l.y}px`, opacity: l.opacity, transform: `translate(-50%, -50%) scale(${l.size})` }); return b; }));
};
if (PAGE === "dashboard") {
  root.addEventListener("pointermove", (e) => { const s = root.querySelector(".space"); if (!s) return; const r = s.getBoundingClientRect(); motion.pointer = [e.clientX - r.left, e.clientY - r.top]; motion.wake(); });
  root.addEventListener("pointerleave", () => { motion.pointer = null; motion.wake(); });
  addEventListener("resize", () => { motion.resized(); again(); });
  addEventListener("keydown", (e) => { if (!local.turn || lastPlace?.startsWith("Stage") !== true || ["INPUT", "TEXTAREA"].includes(e.target.nodeName)) return; if (e.key === "ArrowLeft") local.turn(-1); if (e.key === "ArrowRight") local.turn(1); });
}
if (PAGE === "chat") addEventListener("focus", () => again());
if (["island", "bubbles", "walkie", "browsing", "browsed"].includes(PAGE)) watchRects(root);
