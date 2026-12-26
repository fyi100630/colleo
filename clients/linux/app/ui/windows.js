"use strict";
// The app's ordinary windows: #settings, #setup and #history
// (SettingsView.swift, PhonePane.swift, TeamViews.swift, OnboardingView.swift, HistoryView.swift).

const PAGE = location.hash.slice(1);
const root = h("div.window");
frame(root, { title: PAGE === "disclosure" ? "What Colleo sends" : null });
const set = (key, value) => post("set", { key, value });
const team = (action, more) => post("team", { action, ...more });
const own = {}; // what this window alone knows: the pane, open sections, typed text
const again = () => { shape = ""; render(S); };
const keep = (key, first) => { if (!(key in own)) own[key] = first; return own[key]; };
let shape = "";

// ---- parts

const sect = (title, ...kids) => h("section.sect", h("h2", T(title)), kids);
const line = (title, detail, ...val) => h("div.line", h("span.what", T(title), detail ? h("small", T(detail)) : null), h("span.val", val));
const note = (text, ...parts) => h("p.faint.f13", T(text, ...parts));
const tiny = (text, ...parts) => h("p.faint.cap10", T(text, ...parts));
const heavy = (text) => h("p.strong15", T(text));

// `kind`: "" is Colleo's own switch, "sys" the system's.
function flip(title, detail, on, act, kind = "") {
  return h("button.line", { role: "switch", "aria-checked": String(on), onclick: () => act(!on) },
    h("span.what", T(title), detail ? h("small", T(detail)) : null), h("span.switch" + kind + (on ? ".on" : "")));
}
const toggle = (title, detail, key) => flip(title, detail, S.values[key], (on) => set(key, on));

function segs(options, value, act, why, notes = {}, kind = "") {
  return h("span.segs" + kind, { role: "group" }, options.map(([v, title]) => h("button" + (v === value ? ".on" : ""), { disabled: !!(why && why[v]), title: (why && why[v]) || (notes[v] && T(notes[v])) || null, "aria-pressed": String(v === value), onclick: () => act(v) }, T(title))));
}
// A menu that shows what is chosen (OBFieldLook); `say` is what it shows when nothing is.
function menu(options, value, act, width = 190, o = {}) {
  const all = options.flatMap((x) => (Array.isArray(x[1]) ? x[1] : [x])), now = all.find(([v]) => v === value);
  const pick = ([v, title]) => h("option", { value: v, selected: v === value }, title);
  // The system's pop-up button: as wide as its text, in the middle of the room it was given.
  const e = h("label.pop" + (o.mono ? ".mono" : "") + (o.bare ? ".bare" : ""), h("span", now ? now[1] : o.say || ""), o.down ? sym("chevron.down", 8.5, "bold") : sym("chevron.up.chevron.down", 10, "semibold"),
    h("select", { "aria-label": o.label ? T(o.label) : null, title: o.hint || null, onchange: (e) => act(e.target.value) }, now ? null : h("option", { value: "", selected: true, disabled: true }, o.say || ""), options.map((x) => (Array.isArray(x[1]) ? h("optgroup", { label: x[0] }, x[1].map(pick)) : pick(x)))));
  return width ? h("span.popframe", { style: { width: `${width}px` } }, e) : e;
}
// A text the user types: it stays while the window is redrawn, and counts on Return or when it is left.
function text(key, value, act, o = {}) {
  const e = h("input" + (o.plain ? ".plain" : ".field") + (o.mono ? ".mono" : ""), { type: o.secret ? "password" : "text", autocomplete: "off", spellcheck: "false", placeholder: o.hint ? T(o.hint) : "", style: o.width === "fill" ? { flex: 1 } : { width: `${o.width || 190}px` }, "data-key": key,
    oninput: () => { own[key] = e.value; if (o.typed) o.typed(e.value); if (o.opens) document.querySelector(`[data-needs="${key}"]`).disabled = !o.opens(e.value); }, onkeydown: (k) => { if (k.key === "Enter" && !k.isComposing) act(e.value); }, onblur: () => { if (!o.secret && !o.button && e.value !== value) act(e.value); } });
  e.value = key in own ? own[key] : value;
  return e;
}
function more(key, ...kids) {
  const on = keep("more-" + key, false), fresh = own.opened === key;
  if (fresh) setTimeout(() => { own.opened = null; }, 200);
  return [h("button.more", { "aria-expanded": String(on), onclick: () => { own["more-" + key] = !on; own.opened = on ? null : key; again(); } }, T(on ? "Fewer options" : "More options"), sym("chevron.down", 10.5, "semibold")), on ? h("div.opened" + (fresh ? ".fresh" : ""), kids) : null];
}
const stepper = (value, title, low, high, by, act) => h("span.stepper", { role: "group", "aria-label": T(title) }, h("button", { "aria-label": "+", disabled: value >= high, onclick: () => act(Math.min(high, value + by)) }, sym("chevron.up", 7, "bold")), h("button", { "aria-label": "−", disabled: value <= low, onclick: () => act(Math.max(low, value - by)) }, sym("chevron.down", 7, "bold")));

// ---- settings

const STATUS = { connected: "Connected", connecting: "Connecting…", unreachable: "Offline", off: "Idle" };
const MODES = [["dry-run", "Dry-run"], ["background", "Background"], ["drive", "Drive"], ["guide", "Guide"]];
const MODE_NOTES = { "dry-run": "Shows what it would do. Nothing is clicked.", background: "Acts in your apps while you keep working. Your pointer stays put.", drive: "Uses your real mouse and keyboard. Move to take over.", guide: "Explains, points and draws. You do the clicking; it never acts." };
const PANES = [
  ["general", "General", "How Colleo works for you."],
  ["models", "Models", "You choose who thinks with which model."],
  ["voice", "Voice", "How Colleo listens and speaks."],
  ["safety", "Safety & Privacy", "When Colleo asks you, and what this computer lets it do."],
  ["colleagues", "Colleagues", "Who works on your projects, and with which tool."],
  ["browser", "Browser", "Where your team works on websites."],
  ["phone", "Phone & iPad", "Your team in your pocket, wherever you are."],
  ["rooms", "Sandboxes", "Where your team tries things out, kept apart from your Mac."],
  ["memory", "Memory", "What Colleo remembers about you."],
  ["screens", "Screens", "What each of your screens is for."],
  ["shortcuts", "Shortcuts", "Global keys to summon, talk, or stop."],
];
const RARE = 7; // from here on behind "More": rarely needed
const ICONS = { general: "slider.horizontal.3", models: "sparkles", voice: "waveform", browser: "globe", safety: "shield", colleagues: "person.2", phone: "ipad.and.iphone", rooms: "shippingbox", memory: "brain", screens: "display.2", shortcuts: "command" };

const provider = () => S.providers.find((p) => p.name === S.values.provider) || S.providers[0];
const onPlan = () => ["chatgpt", "antigravity", "colleo"].includes(provider().vendor);

function general() {
  const v = S.values;
  return [
    card(h("div.line.brainline", mini(28, "cursor", { connected: "var(--ok)", unreachable: "var(--cutaway)" }[S.status]), h("span.what", h("b", [T(v.provider), v.model].filter(Boolean).join(" · ")), h("small.short", T(STATUS[S.status]) + (S.note ? ` — ${S.note}` : ""))),
      h("span.val", btn("Change…", () => { own.pane = "models"; again(); })))),
    sect("Control", card(
      line("Input mode", null, segs(MODES, v.mode, (m) => set("mode", m), null, MODE_NOTES, ".tray")),
      S.ownScreen && v.mode === "background" && v.captureMode === "screen" ? line("Background works", T(v.backgroundOn === "own" ? "It sees your screen and opens apps on one of its own, with a pointer and keyboard of its own. What is not saved there is gone when Colleo quits." : "It sees and uses only the app you are in, and there only the buttons and fields the app tells about: no keys, no scrolling, no dragging."), pills("Background works", [["own", "On its own screen"], ["app", "In your app"]], v.backgroundOn, (x) => set("backgroundOn", x))) : null,
      h("div.line.speed", h("span.what", T("Speed")), h("span.val", h("small", T("Careful")), h("span.notched", h("input", { type: "range", min: "0", max: "1", step: "0.5", value: String(v.speed), "aria-label": T("Speed"), style: { "--at": v.speed }, oninput: (e) => e.target.style.setProperty("--at", e.target.value), onchange: (e) => set("speed", Number(e.target.value)) }), [0, .5, 1].map((x, i) => i !== v.speed * 2 && h("i", { style: { left: `${9 + 100 * x}px` } }))), h("small", T("Fast")))),
      flip("Open Colleo at login", null, S.login, (on) => post("login", { on })),
      line("Language", null, menu([["", T("Same as this Mac")], ...S.languages], v.language, (c) => set("language", c), 0, { label: "Language" })))),
    more("general",
      card(toggle("Draw guidance on screen", "Arrows, highlights, and notes. Esc clears them.", "drawingOn"), toggle("Return focus after sending", null, "dismissOnSubmit")),
      sect("Work plans", card(toggle("Start plans by themselves", "Off: a plan waits for you. Risky steps ask either way.", "planAutoAccept"),
        v.planAutoAccept ? line("Time to review", null, h("span.nums", `${v.planAutoSeconds} s`), stepper(v.planAutoSeconds, "Time to review", 3, 120, 1, (n) => set("planAutoSeconds", n))) : null,
        toggle("Show the progress note", "A sticky note at the top right while a plan runs.", "showPlanNote"))),
      sect("Preview, updates & help", card(toggle("Show a live preview", "A small window with the app Colleo works in.", "showPreview"),
        line("Updates", null, S.update.back ? btn(T("Go back to {0}…", S.update.back), () => post("update_back")) : null, btn(S.update.title, () => post("update"), "", { disabled: !S.update.on })),
        line("What you asked before", null, btn("Open history", () => post("history"))),
        line("Diagnostics", null, S.reported ? h("small.copied", T("Copied")) : null, btn("Copy report", () => post("report")))))),
  ];
}

const ok = (cli) => S.accounts[cli] === "signed-in";

// "Sign in with …", then what the tool is waiting for, or why it did not work.
function signIn(cli) {
  const at = S.signing[cli], codex = cli === "codex";
  if (at && "page" in at) return h("div.stack", h("div.val", spin(), h("span.faint", T(codex ? "Finish signing in on the page Codex opened in your browser." : "Finish signing in on the page Antigravity opened in your browser.")), small("Cancel", () => post("sign_in_cancel", { cli }))),
    at.page ? small("No page opened? Open the sign-in page", () => post("link", { url: at.page }), { title: at.page }) : null);
  if (at) return h("div.val", h("span.faint.warn", at.failed), S.accounts[cli] === "missing" ? null : small("Try again", () => post("sign_in", { cli })));
  if (!["signed-out", "unknown", "timed-out", "api-key-only"].includes(S.accounts[cli])) return null;
  return h("div", btn(codex ? "Sign in with ChatGPT" : "Sign in with Antigravity", () => post("sign_in", { cli }), "old", { title: T(codex ? "Runs codex login for you, then switches Colleo to your ChatGPT plan. Codex opens its sign-in page and keeps its own sign-in; Colleo never sees it." : "Runs agy login for you, then switches Colleo to your Antigravity plan. Antigravity keeps its own sign-in; Colleo never sees it.") }));
}

const quotaBar = (label, left) => { const n = Math.round(left * 100); return h("div.quota", { role: "img", "aria-label": T("{0}: {1} percent remaining", T(label), n) }, h("span", T(label)), h("span.bar", h("i" + (left < .15 ? ".low" : left < .35 ? ".mid" : ".fine"), { style: { width: `${n}%` } })), h("span.mono", `${n}%`)); };

function plan(cli) {
  const codex = cli === "codex", on = provider().vendor === (codex ? "chatgpt" : "antigravity"), use = (x) => post("plan_use", { cli, on: x });
  if (!own.looked) { own.looked = true; post("accounts", { quota: true }); }
  return h("div.stack.inset" + (codex ? ".codex" : ""),
    h("button.tickbox", { role: "checkbox", "aria-checked": String(on), disabled: !on && !ok(cli), onclick: () => use(!on) }, h("i", on ? sym("checkmark", 9, "heavy") : null), T(codex ? "Use my ChatGPT plan" : "Use my Antigravity plan")),
    h("p.p2", T(codex ? "Plans with your ChatGPT plan through the Codex CLI you signed in with. No API key; Colleo only runs the CLI and never reads your Codex sign-in."
      : "Plans with your Antigravity subscription through the agy CLI, always with the model you choose. No API key.")),
    !codex && S.quota && ok(cli) ? h("div.sunk.five", h("div.val", h("span.cap11.gauge", sym("gauge.with.dots.needle.67percent", 11, "medium"), T("Antigravity Gemini Quota")), S.quotaBusy ? spin() : small("Refresh", () => post("quota"))),
      S.quota["5h"] === null ? null : quotaBar("5-hour window", S.quota["5h"]), S.quota.weekly === null ? null : quotaBar("Weekly window", S.quota.weekly)) : null,
    h("div.val.signline" + (ok(cli) ? ".fine" : ""), sym(ok(cli) ? "checkmark.circle.fill" : "info.circle", 11), h("span.cap11", S.signText[cli]), small("Check again", () => post("accounts", { quota: true }))),
    signIn(cli));
}

function riskRow(title, name, warning, on, act) {
  return card(h("button.line.risky", { role: "switch", "aria-checked": String(on), "aria-label": T("{0}, {1}", T(title), T(name).toLowerCase()), onclick: () => act(!on) },
    h("span.what", h("span", T(title), h("em.risk", T(name))), h("small", T(warning))), h("span.switch.sys" + (on ? ".on" : ""))));
}

function keyRow(name, hint) {
  const typed = keep("key-" + name, "");
  if (S.keys.includes(name) && !own["replace-" + name]) {
    return [tag(true, "Saved"), h("span.push"), btn("Replace", () => { own["replace-" + name] = true; again(); })];
  }
  const save = () => { const value = own["key-" + name].trim(); if (value) { post("key", { name, value }); delete own["key-" + name]; delete own["replace-" + name]; again(); } };
  const b = btn("Save", save, "go", { disabled: !typed });
  return [text("key-" + name, "", save, { secret: true, hint: hint || "Paste key", width: "fill", typed: (v) => { b.disabled = !v.trim(); } }), b];
}

function apiKey() {
  const name = keep("account", provider().key || "OPENAI_API_KEY");
  return sect("API key (in your keyring)", card(h("div.line.keyline", menu(S.keyNames.map((k) => [k, k]), name, (k) => { delete own["key-" + name]; delete own["replace-" + name]; own.account = k; again(); }, 170, { mono: true, label: "Key" }), keyRow(name))));
}

// A job on the left, who does it on the right (RoleRow).
const role = (title, text, ...val) => h("div.line.role", h("span.what", T(title), text ? h("small", T(text)) : null), val);
const mainSources = () => S.sources.map((x) => ({ ...x, families: families(x.engine ? teamModels(x.engine) : S.lists[x.id]) }));

function chores() {
  const list = S.chores, order = list.map((c) => c.id), put = (ids) => post("chores", { ids });
  const swap = (i, by) => { const o = [...order]; o.splice(i + by, 0, ...o.splice(i, 1)); put(o); };
  const step = (sign, title, on, act) => h("button.pm", { "aria-label": title, title, disabled: !on, onclick: act }, sym(sign, 11, "semibold"));
  const helper = (c) => { const engine = { "agent:agy": "agy", "agent:claude": "claude", "ChatGPT plan": "codex" }[c.id]; return { id: c.id, title: c.title, note: c.detail, families: families(engine ? teamModels(engine) : S.lists[c.id]), typed: !engine, ready: true }; };
  if (!own.looked) { own.looked = true; post("accounts"); }
  return sect("Who does chores", card(
    list.map((c, i) => h("div.line.chore", h("span.what", h("span", c.title, c.connection ? h("em.kind" + (c.connection === "RISKY" ? ".risk" : ""), T(c.connection)) : null), h("small", T(c.detail))),
      c.id === "main" ? h("span.thatone", modelIn(mainSources().find((x) => x.id === S.values.provider), S.values.model) || S.values.model) : picker("chore-" + c.id, { sources: [helper(c)], source: c.id, model: c.model, width: 190, act: (_, m) => post("chore_model", { id: c.id, model: m }) }),
      list.length > 1 ? [step("chevron.up", T("Move {0} up", c.title), i > 0, () => swap(i, -1)), step("chevron.down", T("Move {0} down", c.title), i < list.length - 1, () => swap(i, 1))] : null,
      c.id === "main" ? null : step("xmark", T("Remove {0}", c.title), true, () => put(order.filter((x) => x !== c.id))))),
    S.moreChores.length ? h("div.line.chore", h("span.what", h("small", T(list.length > 1 ? "The first one works. The next takes over when a plan is used up." : "Add another plan or key to take over when this one is used up."))),
      menu(S.moreChores.map((c) => [c.id, c.title]), null, (id) => put([...order, id]), 0, { say: T("Add"), label: "Add", down: true }))
      : list.length === 1 ? h("div.line.chore", h("span.what", h("small", T("Sign in to AGY or Claude Code, or save an API key, to let another one take over.")))) : null,
    list.slice(1).some((c) => c.paid) ? line("Before using a paid key", null, pills("Before using a paid key", [[false, "Ask me"], [true, "Just use it"]], S.values.paidFallback, (x) => set("paidFallback", x))) : null));
}

const people = () => (S.team && S.team.colleagues) || [];
// It holds at once, also in the middle of a step.
const works = (c, engine, model) => { if (engine !== c.engine || model !== (c.model || "")) team("colleague.save", { colleague: { id: c.id, name: c.name, engine, model } }); };
const engineOf = (key, c) => picker(key, { sources: toolSources(), source: c.engine || "", model: c.model || "", act: (e, m) => works(c, e, m) });
// Who goes on when a colleague's plan is used up.
const spare = (key, c) => picker(key, { sources: [{ id: "", title: "Ask me", note: "Nothing changes without you", families: [], own: true, ready: true }, ...toolSources()], source: c.spare || "", model: c.spare_model || "",
  act: (e, m) => team("colleague.save", { colleague: { id: c.id, name: c.name, spare: e, spare_model: e ? m : "" } }) });

function teamModelsCard() {
  const all = people(), first = all[0], same = all.every((c) => c.engine === first.engine && (c.model || "") === (first.model || ""));
  const mixed = { id: "", title: "Different models", note: "Each colleague as chosen below", families: [], own: true, ready: true };
  return card(all.length ? null : h("div.line", h("span.what", h("small", T("No colleagues yet. Add one under Colleagues.")))),
    all.length > 1 ? role("Everyone", "One choice for the whole team. You can still change each colleague, or a single step in a plan.", picker("everyone", { sources: [...(same ? [] : [mixed]), ...toolSources()], source: same ? first.engine || "" : "", model: same ? first.model || "" : "", act: (e, m) => { if (e) all.forEach((c) => works(c, e, m)); } })) : null,
    all.map((c) => h("div.line.member", h("div", orb(c.color, 26), h("span.what", c.name, c.role ? h("small", c.role) : null), engineOf("team-" + c.id, c)), h("div", h("small", T("When that plan is used up")), spare("spare-" + c.id, c)))));
}

const CARE = { fast: "Each step counts only when its own test passes on this Mac. Nobody else looks at it.", thorough: "The coordinator also tests after every finished step. Best result, and it uses the most of your plan.",
  balanced: "Each step needs a passing test, and at the end the coordinator tries everything you asked for and sends back what is missing." };
function coordinator() {
  const now = { care: "balanced", engine: "", model: "", ...((S.team && S.team.coordinator) || {}) }, save = (o) => team("coordinator", { coordinator: { ...now, ...o } });
  return card(role("Coordinator", "Did none of the work and believes nobody. A different model than your team's finds more.",
    picker("coordinator", { sources: [{ id: "", title: "Same as the team", note: "The first colleague's model", families: [], own: true, ready: true }, ...toolSources()], source: now.engine, model: now.model, act: (e, m) => save({ engine: e, model: e ? m : "" }) })),
    h("div.line.care", h("div", h("span.what", T("How carefully")), pills("How carefully", [["fast", "Fast"], ["balanced", "Balanced"], ["thorough", "Thorough"]], now.care, (care) => save({ care }))), h("small", T(CARE[now.care] || CARE.balanced))));
}

function modelsPane() {
  const v = S.values, vendor = provider().vendor;
  return [
    S.offer && vendor === "fake" ? card(h("div.line", h("span.what", { style: { "font-weight": "400", "--w": "0px" } }, S.offer.note), S.offer.provider ? btnSaid(S.offer.title, () => post("offer")) : null)) : null,
    sect("Colleo itself", card(
      role("Plans, answers and uses your Mac", "The model you talk to.", picker("main", { sources: mainSources(), source: v.provider, model: v.model, act: (source, m) => post("main_model", { source, model: m }) })),
      line("Status", null, tag(S.status === "connected", "Connected", STATUS[S.status]), S.status === "unreachable" ? btn("Retry", () => post("connect")) : null),
      vendor === "colleo" ? h("div.inset", h("p.included", S.included || T("Included in your Colleo plan."))) : vendor === "chatgpt" ? plan("codex") : vendor === "antigravity" ? plan("antigravity") : null)),
    chores(),
    sect("Your team", teamModelsCard()),
    sect("Who checks the work", coordinator()),
    onPlan() ? null : apiKey(),
    more("models",
      onPlan() ? apiKey() : null,
      riskRow("Faster connection to Claude Code", "RISKY", "For power users only. Colleo asks your Claude plan for every step itself, which is about a third faster. Anthropic does not clearly allow this and could limit or close your account. You use it at your own risk. Off: the STABLE connection.", S.risky.includes("agent:claude"), (on) => post("risky", { id: "agent:claude", on })),
      riskRow("Direct connection to AGY", "RISKY", "For power users only. Colleo asks your Google plan for every step itself. Google's terms do not allow this and it can suspend your Google account. It is hardly faster than STABLE. You use it at your own risk. Off: the STABLE connection.", S.risky.includes("agent:agy"), (on) => post("risky", { id: "agent:agy", on })),
      riskRow("Use AGY as the main model", "SUPER RISKY", "Google allows an Antigravity plan only in its own tools. Using it here can get your Google account suspended, with everything in it. A Gemini API key does the same job without this risk.", v.agyAsMainModel, (on) => post("agy_main", { on }))),
  ];
}
const btnSaid = (title, act) => h("button.btn.go", { onclick: act }, title);

function speech() {
  return S.speech.map((m) => {
    const on = m.state === "ready", used = on && S.values.speechModel === m.id, busy = S.speechWorking === m.id, bad = typeof m.state === "string" && m.state.startsWith("failed");
    return h("div.line", h("span.what", m.name, h("small" + (bad ? ".warn" : ""), bad ? m.state.slice(8) : [m.id === S.speechTip ? T("Recommended · {0}", m.size) : m.size, h("br"), T(m.what)])), h("span.val",
      busy ? [h("span.bar", h("i", { style: { width: `${Math.round(m.state * 100)}%` } })), h("span.mono", `${Math.round(m.state * 100)}%`), btn("Cancel", () => post("speech", { what: "cancel" }))]
        : used && m.builtin ? tag(true, "In use")
        : used ? [tag(true, "In use"), btn("Remove", () => post("speech", { what: "remove", id: m.id }))]
          : on && m.builtin ? btn("Use", () => set("speechModel", m.id), "go")
          : m.builtin ? h("small", T("Not on this computer"))
          : on ? [btn("Use", () => set("speechModel", m.id), "go"), btn("Remove", () => post("speech", { what: "remove", id: m.id }))]
            : btn(bad ? "Try again" : "Download", () => post("speech", { what: "install", id: m.id }), "", { disabled: !!S.speechWorking })));
  });
}

function voicePane() {
  const v = S.values;
  return [
    v.agyAsMainModel && (ok("antigravity") || provider().vendor === "antigravity") ? card(h("div.line.agyline", mini(26, "mic", "var(--ok)"), h("span.what", h("b", T("AGY voice ready")), h("small", T("Talk any time, also while it works. Your plan, no API key."))), tag(true, "Zero key"))) : null,
    sect("Voice", card(
      line("Microphone", null, menu([["", T("System default")], ...S.microphones.map((m) => [m.id, m.name])], v.microphone, (m) => set("microphone", m), 190, { label: "Microphone" })),
      toggle("Speak replies out loud", null, "voiceOn"))),
    more("voice", card(
      line("Turn speech into text", null, pills("Turn speech into text", [["computer", "On this Mac"], ["provider", "Send to provider"]], v.voiceSource, (x) => set("voiceSource", x))),
      toggle("Keep voice on this Mac", null, "voiceLocal"),
      v.voiceOn ? line("Reply voice", null, pills("Reply voice", [["system", "Mac"], ["openai", "OpenAI"]], v.voiceEngine, (x) => set("voiceEngine", x)), btn("Test", () => post("test_voice"))) : null),
    // Linux has no speech recognition of its own, so the models for it are chosen here.
    v.voiceSource === "computer" ? sect("Speech to text", card(speech())) : null),
  ];
}

// ---- the browser plugin (BrowserPlugin.swift); the same card in setup and here

const web = (what, more_) => post("browser", { what, ...more_ });
const lookAtBrowser = () => { if (!own.webLooked) { own.webLooked = true; if (S.browser.work === null) web("refresh"); } };
const webIdle = () => S.browser.work === null;

function browserCard() {
  const s = S.browser, loading = typeof s.work === "number";
  lookAtBrowser();
  const line_ = !s.supported ? T("Not available for this computer yet.") : loading ? T("Downloading. You can go on meanwhile.") : s.work === "changing" ? T("Changing the engine. Your sign-ins move along.")
    : s.ready ? T(s.update ? "A newer version is ready to install." : "Installed. Your team uses it for websites.") : s.one ? T("Recommended. It came with Colleo, so nothing is downloaded.") : s.size_mb ? T("Recommended. About {0} MB, from Ardia and Colleo.", s.size_mb) : T("Recommended. Downloaded once.");
  return h("div.cardbox.webcard", h("div", h("i.webmark", { "aria-hidden": "true" }, sym("globe", 17, "semibold")), h("span", h("b", T("Colleo Browser")), h("small", line_)),
    loading ? h("button.quiet", { onclick: () => web("cancel"), title: T("Stops the download") }, T("Cancel")) : !s.supported ? null : s.ready && !s.update ? tag(true, "Ready")
      : btn(s.update ? "Update" : "Install", () => web("install"), "go", { disabled: !webIdle(), title: T("Downloads the browser your team uses for websites") })),
    s.webkit && !s.ready && webIdle() ? h("button.quiet", { onclick: () => web("core", { core: "webkit" }), title: T("Uses the engine that is already on this Mac") }, T("Use the lighter WebKit version instead, without a download")) : null,
    loading ? h("span.bar", { role: "progressbar", "aria-label": T("Download progress"), "aria-valuenow": String(Math.round(s.work * 100)) }, h("i", { style: { width: `${s.work * 100}%` } })) : null,
    s.problem ? h("p.warn", { role: "status" }, T(s.problem)) : null);
}

const choice = (on, title, detail, enabled, take, idle = webIdle()) => h("button.line.choice" + (enabled ? "" : ".off"), { "aria-pressed": String(on), disabled: !enabled || !idle, onclick: () => { if (!on) take(); } }, sym(on ? "checkmark.circle.fill" : "circle", 16, "regular"), h("span.what", T(title), h("small", detail)));

function transfer() {
  const s = S.browser, picked = keep("webPicked", []), end = () => { delete own.webPicked; delete own.websearch; web("end"); };
  const quit = (title) => h("button.quiet", { onclick: end }, T(title));
  if (s.copied) return [h("b.done_", sym("checkmark.circle.fill", 13, "semibold"), T("Done")), h("p", T("Copied: {0}. A few websites may still ask you to sign in again.", s.copied.join(", "))), btn("Close", end)];
  if (!s.source) return [h("b", T(s.sources.length ? "Copy from which browser?" : s.one ? "No browser was found that Colleo can copy from. Chrome, Edge and Firefox keep other programs out." : "No browser was found that Colleo can copy from. Firefox is not supported.")),
    s.sources.map((x) => h("button.sourceline", { disabled: !webIdle(), onclick: () => { own.webPicked = []; web("look", { id: x.id }); } }, x.name, sym("chevron.right", 13))), quit("Cancel")];
  const find = (own.websearch || "").toLowerCase(), shown_ = s.sites.filter((x) => x.toLowerCase().includes(find));
  return [h("b", T("Which websites may your team use as you?")), h("p", T("Choose only what a task needs. Better leave out your bank and your main email.")),
    h("input.field", { type: "text", "data-key": "websearch", placeholder: T("Search websites"), "aria-label": T("Search websites"), value: own.websearch || "", oninput: (e) => { own.websearch = e.target.value; again(); } }),
    h("div.sites.list", shown_.map((x) => { const on = picked.includes(x); return h("button", { "aria-pressed": String(on), onclick: () => { own.webPicked = on ? picked.filter((y) => y !== x) : [...picked, x]; again(); } }, sym(on ? "checkmark.square.fill" : "square", 13, "regular"), x); })),
    h("div.val", btnSaid2(T("Copy {0} sign-ins", picked.length), () => web("copy", { sites: picked }), !picked.length || !webIdle()), quit("Cancel"), s.work === "busy" ? spin() : null),
    h("small", T("Your keyring may then ask for your password to open the key of {0}. Colleo never sees that password. Nothing changes in {0}.", s.source.name))];
}
const btnSaid2 = (title, act, off) => h("button.btn.go", { onclick: act, disabled: off }, title);

function browserPane() {
  const s = S.browser, off = !webIdle(), button = (title, act, look = "") => btn(title, act, look, { disabled: off }), auto = !!s.picks, text_ = (t, ...p) => h("p.faint.cap10", T(t, ...p));
  const use = (id, title, detail, enabled) => choice(s.use === id, title, T(detail), enabled, () => web("use", { use: id }));
  const open_ = s.ready && s.use === "own" && !s.sources;
  return [browserCard(), s.sources ? sect("Copy sign-ins", h("div.cardbox.transfer", transfer())) : null,
    s.supported && !s.sources ? sect("Which browser your team uses", card(use("own", "Colleo Browser", "Its own browser in the background, apart from yours.", s.ready),
      s.one ? null : use("ardia", "My Ardia", "Works in the Ardia browser you use, with your sign-ins there. Allow the ardia command in Ardia's settings first.", true), use("off", "None", "Websites are used on your screen, like any other app.", true))) : null,
    open_ && s.webkit ? sect("Engine", card(choice(auto, "Automatic", T("Your team picks the engine for each website and keeps your sign-ins in both."), true, () => web("core", { core: "auto" })),
      choice(!auto && s.core !== "webkit", "Chromium", T("Works with the most websites.") + (s.chromium ? "" : " " + T("About {0} MB to download.", s.size_mb)), true, () => web("core", { core: "chromium" })),
      choice(!auto && s.core === "webkit", "WebKit", T("Already on this Mac, and uses much less memory. A few websites may behave differently."), true, () => web("core", { core: "webkit" }))),
      text_("Your sign-ins move along when you change the engine. Pages rest while nobody uses them, to save memory and battery.")) : null,
    open_ ? sect("Websites you are signed in to", card(s.window ? line("Close the window when you have finished, so your team can go on.", null, button("Done", () => web("hide"), "go"))
      : [line("Sign in yourself, in a window nobody else can see or steer", null, button("Sign in…", () => web("sign-in"))),
        s.one ? null : line("Import from another browser: bookmarks, history, passwords and sign-ins", null, button("Import…", () => web("import"))),
        line("Copy single sign-ins from your browser", null, button("Choose…", () => { own.webPicked = []; web("transfer"); }))]),
      s.window && !s.one ? text_("To import, choose Import from Another Browser in Ardia's menu while the window is in front.") : null,
      s.copied ? text_("Copied: {0}. A few websites may still ask you to sign in again.", s.copied.join(", ")) : null,
      text_("Your team can use every website you are signed in to here. Sign-ins stay in a private folder on this Mac, not in the keyring. Encrypt your disk so nobody can read them from it.")) : null,
    open_ ? more("browser", card(line("Forget all sign-ins", null, button(own.webForget ? "Forget now" : "Forget…", () => { if (own.webForget) web("forget"); own.webForget = !own.webForget; again(); })),
      line("Remove the browser and its sign-ins", null, button("Remove", () => web("remove"))))) : null];
}

// ---- the sandboxes (RoomsPane.swift)

const sandbox = (what, more_) => post("rooms", { what, ...more_ }), sandboxStep = (what, more_) => sandbox("step", { wish: { do: what, ...more_ } });
const REACH = [["closed", "Closed", "Reaches only the usual download servers. Your team asks you for any other address."], ["open", "Open", "Kept apart from your Mac, but with the whole internet."],
  ["local", "Stays on this Mac", "No internet at all, and only a model that runs on this Mac may work in it."]];
const SIZE_NAMES = { small: "Small", medium: "Medium", large: "Large" };
const gigabytes = (mb) => `${Math.round(mb / 102.4) / 10} GB`;
const bytes = (n) => { let i = 0; while (n >= 999.5 && i < 4) { n /= 1000; i++; } return `${i > 1 && n < 100 ? Math.round(n * 10) / 10 : Math.round(n)} ${["bytes", "KB", "MB", "GB", "TB"][i]}`; };

function roomsPane() {
  const s = S.sandboxes, now = s.settings, idle = s.work === null, loading = typeof s.work === "number";
  if (!own.boxLooked) { own.boxLooked = true; if (idle) sandbox("refresh"); }
  const button = (title, act, look = "") => btn(title, act, look, { disabled: !idle }), text_ = (t, ...p) => h("p.faint.cap10", T(t, ...p)), change = (name, value) => sandboxStep("set", { name, value });
  // Sizes from small to large that this computer can give to one room.
  const sizes = Object.entries(s.sizes).filter(([, v]) => v[0] <= s.cores && v[1] <= s.memory_mb).sort((a, b) => a[1][1] - b[1][1]);
  const choose = (options, value, act, label) => { const e = menu(options, value, act, 0, { bare: true, label }); e.querySelector("select").disabled = !idle; return e; };
  const sizeMenu = (value, act) => choose(sizes.map(([k, v]) => [k, T("{0}: {1} cores, {2} GB, {3} GB disk", T(SIZE_NAMES[k] || k), v[0], v[1] / 1024, v[2])]), value, act, "Size");
  const level = (l) => T(REACH.find(([x]) => x === l)[1]);
  const line_ = loading ? T("Downloading. You can go on meanwhile.") : s.ready ? T(s.vms ? "Small Linux computers and virtual machines inside your Mac, where your team tries things out safely." : "Small Linux computers inside your own, where your team tries things out safely.")
    : s.why_not ? T(s.why_not) : T("Optional. Small Linux computers inside your Mac for risky or private work. About {0} MB.", s.size_mb);

  const top = h("div.cardbox.webcard", h("div", h("i.webmark", { "aria-hidden": "true" }, sym("shippingbox", 17, "semibold")), h("span", h("b", T("Sandboxes")), h("small.selectable", line_)),
    loading ? h("button.quiet", { onclick: () => sandbox("cancel"), title: T("Stops the download") }, T("Cancel")) : s.ready ? tag(!now.off, "Ready", "Off")
      : !s.known || s.why_not ? null : btn("Install", () => sandbox("install"), "go", { disabled: !idle, title: T("Downloads what your team needs for sandboxes") })),
    loading ? h("span.bar", { role: "progressbar", "aria-label": T("Download progress"), "aria-valuenow": String(Math.round(s.work * 100)) }, h("i", { style: { width: `${s.work * 100}%` } })) : null,
    s.problem ? h("p.warn", { role: "status" }, T(s.problem)) : null);
  if (!s.ready) return [top];

  const row = (r) => {
    const act = (what) => { const [k, v] = what.split(" "); if (k === "level") sandboxStep("level", { name: r.id, level: v }); else if (k === "size") sandboxStep("resize", { name: r.id, size: { cpus: s.sizes[v][0], memory_gb: s.sizes[v][1] / 1024, disk_gb: r.disk_gb } }); else if (k === "delete") { own.boxDelete = r.id; again(); } else sandboxStep(k, { name: r.id }); };
    const others = [r.on && ["off", T("Switch off")], !r.archived && ["done", T("Put into the archive")], ["delete", T("Delete…")]].filter(Boolean);
    const e = own.boxDelete === r.id ? null : menu([["", REACH.filter(([l]) => l !== r.level).map(([l, t]) => [`level ${l}`, T(t)])], ["", sizes.map(([k, v]) => [`size ${k}`, T("{0} cores, {1} GB", v[0], v[1] / 1024)])], ["", others]], null, act, 0, { bare: true, say: T("Change"), label: T("Change") + " " + r.name });
    if (e) e.querySelector("select").disabled = !idle;
    return h("div.line.roomline", h("i.dot_" + (r.on ? ".on" : ""), { "aria-hidden": "true" }), h("span.what", h("b", r.name), h("small", [r.kind === "vm" ? T("Virtual machine") : null, T(r.on ? "On" : r.archived ? "In the archive" : "Off"), level(r.level), T("{0} cores, {1}", r.cpus, gigabytes(r.memory_mb))].filter(Boolean).join(" · ")),
      h("small.cutoff", T("{0} · {1} used", r.image.split("/").pop(), bytes(r.disk_used)))),
      h("span.val", e || [h("button.quiet", { onclick: () => { own.boxDelete = null; again(); } }, T("Keep")), button("Delete now", () => { own.boxDelete = null; sandboxStep("delete", { name: r.id }); }, "go")]));
  };
  const rooms = [...s.rooms].sort((a, b) => !!a.archived - !!b.archived || (a.name < b.name ? -1 : 1)), days = (n) => (n ? T("After {0} days", n) : T("Never"));
  const suggest = (purpose) => { Object.assign(own.box, { purpose, level: purpose === "private" ? "local" : "closed", kind: purpose === "server" ? "vm" : "sandbox" }); again(); };
  return [top,
    sect("Your sandboxes", card(rooms.map(row), own.box ? newRoom(s, suggest, choose, sizeMenu) : line(rooms.length ? "Make one yourself" : "None yet. Your team makes one when it needs it.", null, button("New…", () => { own.box = { size: now.size }; delete own.boxName; delete own.boxImage; suggest("try"); })))),
    sect("New sandboxes", card(REACH.map(([l, t, d]) => choice(now.level === l, t, T(d), true, () => change("level", l), idle)), line("Size", null, sizeMenu(now.size, (v) => change("size", v)))),
      text_("Your team chooses within these and asks you before it gives a sandbox more freedom. No sandbox can reach this Mac or your home network."),
      s.vms ? null : text_("A sandbox shares the core of this system. Do not open known malware in it.")),
    more("rooms", card(line("Switch off after", null, choose([5, 10, 30, 60].map((n) => [String(n), T("{0} minutes", n)]), String(now.idle_minutes), (v) => change("idle_minutes", v), "Switch off after")),
      line("Delete archived sandboxes", null, choose([0, 7, 30, 90].map((n) => [String(n), days(n)]), String(now.delete_after_days), (v) => change("delete_after_days", v), "Delete archived sandboxes")),
      line(now.off ? "Sandboxes are off" : "Your team may use sandboxes", null, button(now.off ? "Turn on" : "Turn off", () => change("off", now.off ? "false" : "true"))),
      line("Remove the download. Your sandboxes stay on the disk", null, button("Remove", () => sandbox("remove")))))];
}

// The form for a new one. What it is for decides the rest; everything can still be changed.
function newRoom(s, suggest, choose, sizeMenu) {
  const b = own.box, idle = s.work === null, name = () => (own.boxName || "").trim();
  const make = () => { if (!name() || !idle) return; sandboxStep("create", { name: name(), kind: b.kind, image: (own.boxImage ?? "debian").trim(), level: b.level, size: b.size }); own.box = null; again(); };
  return h("div.newroom", h("div", choice(b.purpose === "try", "Try something out", T("Programs you do not trust, tests, experiments."), true, () => suggest("try"), idle),
    choice(b.purpose === "private", "Work on private files", T("Nothing leaves this Mac. Needs a model that runs here."), true, () => suggest("private"), idle),
    choice(b.purpose === "server", "Run a whole system", T(s.vms ? "A virtual machine with its own services, for example for Docker. Starts slower." : "Virtual machines are not available on Ubuntu."), s.vms, () => suggest("server"), idle)),
    text("boxName", "", make, { button: true, width: "fill", hint: "Name, for example try-out", opens: (v) => v.trim() && idle }),
    text("boxImage", "debian", () => {}, { button: true, width: "fill", hint: b.kind === "vm" ? "System: debian, ubuntu or the address of a disk image" : "System: debian, ubuntu, alpine, python, node or an image address" }),
    h("div.val", choose(REACH.map(([l, t]) => [l, T(t)]), b.level, (l) => { b.level = l; again(); }, "New sandboxes"), sizeMenu(b.size, (v) => { b.size = v; again(); }), h("i"),
      h("button.quiet", { onclick: () => { own.box = null; again(); } }, T("Cancel")), btn("Create", make, "go", { disabled: !name() || !idle, "data-needs": "boxName" })),
    h("p.faint.cap10", T(REACH.find(([l]) => l === b.level)[2])), b.kind === "vm" ? h("p.faint.cap10", T("Virtual machines are new and not tested yet. A sandbox is the safe choice.")) : null);
}

// Off and dim, with the reason under it, while no model on this computer can do it.
function smart(v) {
  const row = toggle("Smart safety check", S.judge || T("{0} on this computer decides which steps need your OK. Turn it off on a slower computer; simple word rules decide then.", S.judgeModel || ""), "smartSafety");
  if (S.judge) { row.disabled = true; row.querySelector(".switch").classList.remove("on"); row.setAttribute("aria-checked", "false"); }
  return row;
}
function safety() {
  const v = S.values;
  return [
    sect("Approval mode", card(line("Action mode", null, pills("Action mode", [[true, "Permission (asks)"], [false, "Auto (runs)"]], v.confirmRisky, (x) => set("confirmRisky", x))),
      v.confirmRisky ? smart(v) : null)),
    sect("Permissions", card(S.permissions.map((p) => h("div.line", { title: p.why || null }, h("span.what", p.name), h("span.val.ten", tag(p.ok, "Allowed", "Not yet"), p.act ? btn(p.act, () => post("permission", { id: p.id }), p.ok ? "" : "go") : null))))),
    more("safety",
      card(line("Wait for my answer", null, h("span.mono.secs", `${v.countdown} s`), stepper(v.countdown, "Wait for my answer", 30, 120, 30, (n) => set("countdown", n)))),
      sect("Screen sharing & memory", card(
        line("Share", null, pills("Share", [["screen", "Whole screen"], ["app", "One app"]], v.captureMode, (x) => set("captureMode", x))),
        v.captureMode === "app" ? line("App", null, menu([["", T("Pick an app")], ...[...new Set([v.privateApp, ...S.apps])].filter(Boolean).map((a) => [a, a])], v.privateApp, (a) => set("privateApp", a), 190, { label: "App" })) : null,
        S.shareKept ? h("div.line", h("span.what", T("Your desktop remembers what you share")), btn("Choose again", () => post("share_again"))) : null,
        S.ownScreen && v.backgroundOn === "own" ? toggle("Share my keyring with Colleo's own screen", "Apps that Colleo opens on its own screen can then use the sign-ins and passwords in your keyring, and ask for no password there. Off, they get none of them. Changing it closes what is open on that screen.", "ownKeyring") : null,
        toggle("Remember recent tasks", null, "memory"),
        S.memory.tasks.length || S.memory.preferences.length ? h("div.line", h("span.what", T("{0} saved tasks", S.memory.tasks.length)), btn("Clear", () => post("forget"))) : null))),
  ];
}

function colleagues() {
  const all = (S.team && S.team.colleagues) || [], engines = (S.team && S.team.engines) || [];
  if (S.status !== "connected") return [note("Your team starts with Colleo. Connect first."), btn("Start Colleo", () => post("connect"), "go")];
  if (S.team && S.team.unavailable) return [note(S.team.unavailable)];
  const c = all.find((x) => x.id === own.picked) || all[0];
  const save = (o) => team("colleague.save", { colleague: { id: c.id, name: c.name, ...o } });
  const free = ["Mia", "Theo", "Ines", "Noah", "Lena", "Kai", "Ada", "Sam"].find((n) => !all.some((x) => x.name === n)) || "Alex";
  const field = (key, value, hint, save_) => text(key, value, save_, { plain: true, hint, width: 260 });
  return [
    h("div.people", all.map((x) => h("button" + (x === c ? ".on" : ""), { "aria-pressed": String(x === c), onclick: () => { own.picked = x.id; own.sure = null; again(); } }, orb(x.color, 38), h("span", x.name))),
      all.length < 8 && engines.length ? h("button.new", { "aria-label": T("Add a colleague"), onclick: () => { own.picked = null; team("colleague.save", { colleague: { name: free, role: "", engine: engines[0] } }); } }, h("i", sym("plus", 15, "medium")), h("span", T("Add"))) : null),
    c ? card(
      line("Name", null, field("name-" + c.id, c.name, "Name", (v) => { delete own["name-" + c.id]; if (v.trim()) save({ name: v.trim() }); })),
      line("Good at", null, field("role-" + c.id, c.role || "", "For example design and front end", (v) => { delete own["role-" + c.id]; save({ role: v }); })),
      line("Colour", null, h("span.dots18", Object.keys(TINTS).map((n) => h("button" + (c.color === n ? ".on" : ""), { "aria-label": T(n), "aria-pressed": String(c.color === n), style: { background: TINTS[n] }, onclick: () => save({ color: n }) })))),
      h("div.worksbox", line("Works with", null, engineOf("works-" + c.id, c)),
        tiny("{0} reads the project folder and sends what the work needs to {1}, through your own account.", c.name, { claude: "Anthropic", agy: "Google", codex: "OpenAI" }[c.engine] || T("its maker"))),
      line("When that plan is used up", null, spare("goes-" + c.id, c)),
      line("Voice", null, menu([["", T("Chosen by Colleo")], ...S.voices.map((v) => [v, v])], c.voice || "", (v) => save({ voice: v }), 0, { bare: true, down: true, label: "Voice" }), h("button.plainly", { onclick: () => post("present", { who: c.id, text: T("Hi, I am {0}.", c.name) }) }, T("Listen"))),
      line("May take the whole screen", null, menu([["ask", T("Asks every time")], ["allow", T("Always")], ["never", T("Never")]], c.screen || "ask", (x) => save({ screen: x }), 0, { bare: true, down: true, label: "May take the whole screen" })),
      h("div.line.removal", h("button" + (own.sure === c.id ? ".warn" : ""), { onclick: () => { if (own.sure === c.id) { team("colleague.remove", { id: c.id }); own.sure = null; } else own.sure = c.id; again(); } }, T(own.sure === c.id ? "Really remove {0}?" : "Remove {0}", c.name))))
      : note(engines.length ? "No colleagues yet. Add one to hand over real project work." : "Set up one of the tools below to begin."),
    S.teamProblem ? h("p.warn.p125", S.teamProblem) : null,
    h("div", toolList()),
    card(flip("Show the project in the island", null, S.values.showIsland, (on) => set("showIsland", on), ".sys.ours"),
      line("Dashboard animations", null, segs([["calm", "Calm"], ["lively", "Lively"], ["showy", "Showy"]], S.values.dashboardMotion, (v) => set("dashboardMotion", v))),
      flip("Sound when a project is finished or needs you", null, S.values.dashboardSounds, (on) => set("dashboardSounds", on), ".sys.ours")),
  ];
}

const spaced = (code) => code.match(code.length > 6 ? /.{1,4}/g : /.{1,3}/g).join(" ");
const step = (n, title, detail, ...act) => h("div.numbered", h("i", { "aria-hidden": "true" }, String(n)), h("div", heavy(title), note(detail), h("div.val", act)));

function tokenSteps(p) {
  const whole = (v) => (v || "").trim().length >= 20, go = () => { if (whole(own.token)) { team("phone.setup", { secret: own.token.trim() }); own.token = ""; own.renew = false; again(); } };
  return [step(1, "Create a key at Cloudflare", "The page is filled in for you. Choose Continue to summary, then Create Token. If “Access: Service Tokens” is not in the list, add it with Edit.", btn("Open Cloudflare", () => post("link", { url: p.token_page }))),
    step(2, "Paste it here", "Colleo uses it once for the setup and does not keep it. You can delete it at Cloudflare afterwards.", text("token", "", go, { secret: true, hint: "Paste the key", width: 250, opens: whole }), btn(own.renew ? "Update" : "Set up", go, "go", { "data-needs": "token", disabled: !whole(own.token) }))];
}

function phone() {
  const p = S.phone;
  if (!p) return [note(S.team && S.team.unavailable ? S.team.unavailable : "Colleo is starting. This page fills in a moment."), S.status === "connected" ? null : btn("Start Colleo", () => post("connect"), "go")];
  if (p.state === "working") {
    if (!p.number) return [h("div.settling", spin(16), h("div", heavy(p.step || "Setting up"), note("This takes about a minute.")))];
    return [h("div.numbershown", heavy("Sign in in your browser. It shows this number:"), h("div.nums", { "aria-label": T("Number {0}", p.number) }, p.number), note("If it shows another one, do not continue there."),
      h("div.val", btn("Open the page again", () => post("link", { url: p.link })), btn("Cancel", () => team("phone.cancel"))))];
  }
  if (p.state === "needs") {
    const address = (v) => (v || "").includes("@"), send = () => { if (address(own.email)) team("phone.setup", { email: own.email }); };
    return [heavy(p.problem || "One more thing is needed."), p.needs === "account" ? h("div.val.column", (p.options || []).map((o) => btn(o.name, () => team("phone.setup", { account: o.id }))))
      : p.needs === "email" ? h("div.val", text("email", "", send, { hint: "you@example.com", width: 250, button: true, opens: address }), btn("Continue", send, "go", { "data-needs": "email", disabled: !address(own.email) })) : p.needs === "token" ? h("div.numberedall", tokenSteps(p))
        : h("div.val", p.link ? btn("Open Cloudflare", () => post("link", { url: p.link })) : null, btn("Try again", () => team("phone.setup"), "go"))];
  }
  if (p.state === "off" || own.renew) {
    if (own.renew) return [note("This Colleo brings a newer phone app. Your phones stay connected."), tokenSteps(p), btn("Not now", () => { own.renew = false; again(); })];
    if (own.mine) return [note("It runs in your own Cloudflare account, where a free plan is normally enough. Only you and the members of that account can sign in, and each device also needs a code from this Mac. Plans, chat and board pictures are copied there."), tokenSteps(p), btn("Back", () => { own.mine = false; again(); })];
    const place = (title, detail, b) => h("div.cardbox.place", heavy(title), note(detail), b);
    return [p.problem ? heavy(p.problem) : null, note("See your team's progress, answer questions, chat, draw and talk from your phone or iPad."),
      place("Your own server", "Free with most Cloudflare accounts. Takes about five minutes to set up.", btn("Set up my own", () => { own.mine = true; again(); }, "go")),
      place("Colleo's server", "Coming soon, for $4 a month. Sign in with Google, scan a code, done. Everything is sealed on this Mac, so the server cannot read it.", btn("Use Colleo's server", () => team("phone.hosted")))];
  }
  const ago = (t) => { const s = Date.now() / 1000 - t, f = new Intl.RelativeTimeFormat(document.documentElement.lang || "en", { numeric: "auto" }); return s < 60 ? f.format(-Math.max(0, Math.round(s)), "second") : s < 3600 ? f.format(-Math.round(s / 60), "minute") : s < 86400 ? f.format(-Math.round(s / 3600), "hour") : f.format(-Math.round(s / 86400), "day"); };
  const allow = (title, detail, on, act) => h("button.phoneswitch", { role: "switch", "aria-checked": String(on), onclick: () => act(!on) }, h("span", h("b", T(title)), note(detail)), h("span.switch.sys" + (on ? ".on" : "")));
  return [
    p.problem || !p.online ? heavy(p.problem || "This Mac is not connected to your phone server at the moment. It tries again by itself.") : null,
    p.code ? h("div.pairing", S.qr ? qr(S.qr) : null, h("div", heavy("1. Scan this with your phone or iPad"),
      note(p.hosted ? "Sign in as {0}. On an iPhone or iPad, add the page to the Home Screen and open it there." : "Sign in with {0}, or with Cloudflare if you are a member of the account. On an iPhone or iPad, add the page to the Home Screen and open it there.", p.email || ""),
      heavy(p.hosted ? "2. If it asks, enter this code" : "2. Enter this code"), h("div.nums.code", { style: p.code.length > 6 ? { "font-size": "26px", "--z": "-1.040px" } : { "font-size": "34px", "--z": "-.700px" } }, spaced(p.code)), note("It works once, for ten minutes.")))
      : h("div.val", btn(p.devices.length ? "Connect another" : "Connect a phone or iPad", () => team("phone.code"), "go", { disabled: !p.online }), p.outdated ? btn("Update the phone app…", () => { own.renew = true; again(); }) : null),
    p.devices.length ? card(p.devices.map((d) => h("div.line.device", h("i", sym(d.name === "iPad" ? "ipad" : d.name === "Browser" ? "globe" : "iphone", 17)), h("span.what", `${d.name} ${d.id.slice(0, 4).toUpperCase()}`, h("small", (d.online ? T("Open now") : T("Last seen {0}", ago(d.seen))) + (d.push ? " · " + T("Gets notifications") : ""))), btn("Remove", () => team("phone.remove", { id: d.id }))))) : null,
    more("phone",
      allow("Phones may see this Mac's screen", "Only while you look at it. Your colleagues' own windows can always be watched.", p.screen, (ok) => team("phone.screen", { ok })),
      p.screen ? allow("Phones may control this Mac", "Your own mouse and keyboard, from a paired phone or iPad, after you tap Control there. Anyone holding that unlocked device can then do what you can do here.", p.control, (ok) => team("phone.control", { ok })) : null,
      !p.email ? null : p.hosted ? note("You use Colleo's server as {0}. What your phones see is sealed on this Mac first.", p.email)
        : p.url ? note("You sign in at {0} as {1}. Everyone in your Cloudflare account can sign in too, with their Cloudflare login, and needs a code from this Mac to connect a device.", p.url.replace("https://", ""), p.email) : null,
      p.hosted && p.url ? btn("Open my account page", () => post("link", { url: p.url + "/account" })) : null,
      btn("Turn off…", () => ask("Turn off the phone and iPad app?", p.hosted ? T("All phones are disconnected and what they saw is deleted from the server. Your plan goes on until you cancel it on your account page.")
        : T("All phones are disconnected and what they saw is deleted from the server. The empty server “{0}” stays in your Cloudflare account until you delete it there.", p.server || "colleo"), "Turn off", () => team("phone.off")))),
  ];
}

function qr(rows) {
  const n = rows.length, c = h("canvas.qr", { "aria-label": T("Code with the address {0}", S.phone.url || "") });
  c.width = c.height = n * 6;
  const g = c.getContext("2d");
  g.fillStyle = "#fff"; g.fillRect(0, 0, n * 6, n * 6);
  g.fillStyle = "#000";
  rows.forEach((r, y) => [...r].forEach((x, i) => { if (x === "#") g.fillRect(i * 6, y * 6, 6, 6); }));
  return c;
}

const BRANCHES = [["person", "About you"], ["style", "How you like things"], ["tools", "Your apps and tools"], ["work", "Your work"], ["projects", "Projects"], ["people", "People"]];
function memory() {
  const facts = S.facts || [], of = (f) => f.path.split("/")[0], open_ = keep("branches", new Set());
  const all = [...BRANCHES, ["", "More"]].map(([b, title]) => [b, title, facts.filter((f) => (b ? of(f) === b : !BRANCHES.some(([x]) => x === of(f))))]).filter(([, , f]) => f.length);
  const save = (f, v) => { own.edit = null; delete own.fact; team("memory.save", { id: f.path, text: v }); again(); };
  const fact = (f) => h("div.fact", h("span.what", h("small", f.path.split("/").pop()), own.edit === f.id ? text("fact", f.value, (v) => save(f, v), { width: 330, button: true, plain: true }) : h("div", f.value), f.evidence ? h("small.said_", T("You said: “{0}”", f.evidence)) : null),
    h("button", { onclick: () => { if (own.edit === f.id) return save(f, "fact" in own ? own.fact : f.value); own.edit = f.id; delete own.fact; again(); } }, T(own.edit === f.id ? "Save" : "Edit")),
    h("button", { onclick: () => team("memory.forget", { id: String(f.id) }) }, T("Forget")));
  const branch = ([b, title, f]) => [h("button.branch" + (open_.has(b) ? ".open" : ""), { "aria-expanded": String(open_.has(b)), onclick: () => { if (!open_.delete(b)) open_.add(b); again(); } }, sym("arrowtriangle.right.fill", 8), h("span", T(title)), h("small.nums", String(f.length))), open_.has(b) ? f.map(fact) : null];
  return [card(flip("Remember me", "Only from your own words, kept on this Mac. Colleo sees the names and opens a part when a task needs it.", S.values.memory, (on) => set("memory", on), ".sys.ours")),
    facts.length ? [h("div.cardbox.branches", all.map(branch)), h("button.forget" + (own.clear ? ".warn" : ""), { onclick: () => { if (own.clear) team("memory.clear"); own.clear = !own.clear; again(); } }, T(own.clear ? "Really forget everything?" : "Forget everything"))]
      : note("Nothing yet. Say something like “From now on, answer in German” while you give Colleo a task.")];
}

const ROLES = [["none", "Shared", "Colleo may work and show its notes here."], ["mine", "Only mine", "Agents never click, look or show anything here."], ["dashboard", "Dashboard", "Your team’s page and chat fill this screen."],
  ["wall", "Agents at work", "The windows agents work in, live and side by side."], ["control", "iPad", "The tablet app, for touch and pen. A tablet you use as a second screen gets it by itself."]];
function screens() {
  const all = S.screens;
  return [note(all.length < 2 ? "You have one screen, so you and Colleo share it. Connect another one to give each its own purpose. All of this is optional." : "Give each screen a purpose, or leave them shared. Colleo remembers a screen when you connect it again."),
    all.length > 1 && S.sharedScreen ? h("p.noneshared", T("No screen is shared, so agents work on {0}.", S.sharedScreen)) : null,
    all.map((s) => h("div.cardbox.screen", h("div", sym(/ipad|tablet/i.test(s.name) ? "ipad.landscape" : "display", 14), h("b", s.name), h("small.nums", `${s.w} × ${s.h}`)),
      all.length > 1 ? [segs(ROLES.map(([r, t]) => [r, t]), s.role, (r) => post("screen_role", { key: s.key, role: r }), null, {}, ".roles"), h("p.p125", T(ROLES.find(([r]) => r === s.role)[2]))] : null))];
}

const KEYS = { escape: "Esc", return: "Return", delete: "Backspace", forwarddelete: "Delete", pageup: "Page Up", pagedown: "Page Down", left: "←", right: "→", up: "↑", down: "↓" };
const shown = (k) => k.split("+").map((p) => KEYS[p] || p[0].toUpperCase() + p.slice(1)).join(" + ");
const NAMES = { Space: "space", Enter: "return", Backspace: "delete", Delete: "forwarddelete", ArrowUp: "up", ArrowDown: "down", ArrowLeft: "left", ArrowRight: "right", Tab: "tab", Home: "home", End: "end", PageUp: "pageup", PageDown: "pagedown",
  Minus: "-", Equal: "=", BracketLeft: "[", BracketRight: "]", Backslash: "\\", Semicolon: ";", Quote: "'", Comma: ",", Period: ".", Slash: "/", Backquote: "`" };
// A press that another program makes can come without the place of the key, only with what it types.
const WITHOUT = { " ": "Space", Enter: "Enter", Backspace: "Backspace", Delete: "Delete", ArrowUp: "ArrowUp", ArrowDown: "ArrowDown", ArrowLeft: "ArrowLeft", ArrowRight: "ArrowRight",
  Tab: "Tab", Home: "Home", End: "End", PageUp: "PageUp", PageDown: "PageDown" };
const COMBOS = ["talk", "open", "call", "walkie", "stop"];

// What is wrong with these keys, as {text, blocking}; null when nothing is (ShortcutRules).
function clash(combo, key) {
  const parts = combo.split("+"), last = parts[parts.length - 1], no = (...text) => ({ text: T(...text), blocking: true });
  if (last === "escape") return no("Esc is kept for stopping everything.");
  if (COMBOS.some((k) => k !== key && S.values[k] === combo)) return no("{0} is already a Colleo shortcut. Each one needs its own keys.", shown(combo));
  if (!parts.slice(0, -1).some((m) => m !== "shift") && !/^f\d+$/.test(last)) return no("Add Ctrl, Alt or Super so normal typing never triggers it.");
  const used = S.reserved[combo];
  return used ? no("{0} is used by this Mac for {1}.", shown(combo), T(used)) : null;
}

const syskey = (title, act) => h("button.syskey", { onclick: act }, T(title));
// The keys, "Change" to press others, "Remove" where an action may have none.
function recorder(key, clearable) {
  const v = S.values[key], waits = own.record === key, wrong = own.wrong && own.wrong.key === key ? own.wrong : v ? clash(v, key) : null;
  return h("span.recorder", h("span.val.six_", h("span.keycap.rec", { "data-key": "record-" + key }, waits ? T("Press keys") : v ? shown(v) : T("None")),
    syskey(waits ? "Cancel" : "Change", () => { own.record = waits ? null : key; own.wrong = null; post("recording", { on: !waits }); again(); }), clearable && v && !waits ? syskey("Remove", () => { own.wrong = null; set(key, ""); }) : null), wrong ? h("small.warn", wrong.text) : null);
}
document.addEventListener("keydown", (e) => {
  if (!own.record) { if (e.key === "Escape" && PAGE !== "setup") post("close"); return; }
  e.preventDefault();
  if (["Control", "Alt", "Shift", "Meta", "Super", "OS", "AltGraph", "Dead", "Process"].includes(e.key)) return;
  const c = e.code || WITHOUT[e.key], name = NAMES[c] || (/^Key[A-Z]$|^Digit\d$/.test(c) ? c.slice(-1).toLowerCase() : e.key.toLowerCase());
  const mods = [e.ctrlKey && "ctrl", e.altKey && "alt", e.shiftKey && "shift", (e.metaKey || e.getModifierState("Super")) && "super"].filter(Boolean);
  recorded(name !== "escape" || mods.length ? [...mods, name].join("+") : "");
});
// Also from the app: the desktop gives the keys that are a shortcut already to it, not to this page.
function recorded(combo) {
  const key = own.record;
  if (!key) return;
  own.record = null;
  post("recording", { on: false });
  if (combo) {
    const wrong = clash(combo, key);
    own.wrong = wrong && { ...wrong, key };
    if (!wrong && combo !== S.values[key]) set(key, combo); // the same again changes nothing
  }
  again();
}
window.recorded = recorded;

function shortcuts() {
  return [card(line("Push to talk (hold)", null, recorder("talk")), line("Open the Colleo bar", null, recorder("open", true)),
    line("Emergency stop", null, S.stopKey ? h("span.keycap", S.stopKey) : h("span.val.tight", h("span.keycap", "esc"), h("span.keycap", "esc"))),
    line("Start or end a call", null, recorder("call", true)), line("Walkie-talkie to your team (hold)", null, recorder("walkie", true)), line("Alternate stop", null, recorder("stop", true))),
  S.shortcutNote ? h("p.faint.warn.cap10", T(S.shortcutNote)) : null,
  tiny(S.stopKey ? "On this desktop {0} stops everything: it does not let apps watch for Esc." : "Double-Esc always stops everything. The shortcuts of your desktop are skipped automatically.", S.stopKey || ""),
  S.values.talk !== "ctrl+space" ? btn("Restore Ctrl + Space", () => set("talk", "ctrl+space")) : null];
}

const PANE = { general, models: modelsPane, voice: voicePane, safety, colleagues, browser: browserPane, phone, rooms: roomsPane, memory, screens, shortcuts };

function settings(s) {
  const pane = keep("pane", s.pane === "model" ? "models" : s.pane || "general"), rare = PANES.findIndex(([p]) => p === pane) >= RARE || own.rare;
  const row = ([id, title]) => h("button" + (id === pane ? ".on" : ""), { "aria-current": id === pane ? "page" : null, onclick: () => { own.pane = id; post("pane", { id }); again(); } }, h("i", sym(ICONS[id], 13, id === pane ? "semibold" : "medium")), h("span", { title: T(title) }, T(title)));
  const [, title, sub] = PANES.find(([p]) => p === pane);
  return [
    h("div.side", h("div.brand", h("img", { src: "colleo://ui/icon.svg", alt: "" }), h("span", h("b", "Colleo"), h("small", T(STATUS[s.status])))),
      h("nav", PANES.slice(0, RARE).map(row), h("button.rare" + (rare ? ".open" : ""), { "aria-expanded": String(!!rare), onclick: () => { own.rare = !rare; again(); } }, h("i", sym("chevron.right", 11, "semibold")), T("More")), rare ? PANES.slice(RARE).map(row) : null),
      h("div.foot", h("button", { onclick: () => post("setup") }, sym("arrow.counterclockwise", 11.5, "medium"), T("Setup wizard…")), h("small", T("Version {0}", s.version)))),
    h("div.detail", h("header", h("h1", T(title)), h("p", T(sub))), h("div.panes" + ({ colleagues: ".tight", memory: ".tight", shortcuts: ".tight", phone: ".wide_" }[pane] || ""), PANE[pane]())),
  ];
}

// ---- history

const CLOCKS = [["see", "See", "var(--ink3)"], ["send", "Send", "color-mix(in srgb, var(--ink3) 50%, transparent)"], ["think", "Think", "var(--canopy)"], ["act", "Act", "color-mix(in srgb, var(--canopy-hi) 60%, transparent)"], ["app", "App", "var(--sky)"], ["check", "Check", "color-mix(in srgb, var(--sky) 45%, transparent)"]];
const say = (x) => (x.detail ? T(x.text, x.detail) : T(x.text));
const total = (x) => (x.clock ? CLOCKS.reduce((n, [k]) => n + (x.clock[k] || 0), 0) : 0);

const lasted = (n) => (n < 10 ? `${n.toFixed(1)} s` : n < 60 ? `${Math.round(n)} s` : n < 3600 ? `${Math.round(n / 60)} min` : `${Math.round(n / 3600)} h`);
const landed = (state) => h("i.landed." + state, state === "active" ? null : state === "done" ? sym("checkmark", 7.5, "bold") : sym("xmark", 7, "bold"));

function history(s) {
  const find = (own.find || "").trim().toLowerCase(), all = s.tasks.filter((t) => t.title.toLowerCase().includes(find)), here = document.documentElement.lang || "en";
  const date = (t) => new Date(t.started * 1000), day = (t) => { const now = new Date(), y = new Date(); y.setDate(now.getDate() - 1); return date(t).toDateString() === now.toDateString() ? "Today" : date(t).toDateString() === y.toDateString() ? "Yesterday" : "Earlier"; };
  const when = (t) => (day(t) === "Earlier" ? date(t).toLocaleDateString(here, { day: "numeric", month: "short" }) : T(day(t)));
  const time = (t) => date(t).toLocaleTimeString(here, { hour: "numeric", minute: "2-digit" });
  const t = all.find((x) => x.run === own.run) || all.find((x) => x.state !== "active") || all[0];
  const long = (x) => (x.ended || Date.now() / 1000) - x.started, clock = (x, k) => (x.clock || {})[k] || 0;
  const wide = t ? Math.max(1, ...t.steps.map(total)) : 1, waited = t ? t.steps.reduce((n, x) => n + (x.waited || 0), 0) : 0;
  const part = (x, k, color) => { const n = clock(x, k), held = k === "act" ? Math.min(n, x.waited || 0) : 0, w = (ms) => ({ width: `${(ms / wide) * 100}%` });
    return n ? [h("i", { style: { ...w(n - held), background: color, "min-width": "1.5px" } }), held ? h("i.held", { style: w(held) }) : null] : null; };
  return [
    h("div.past", h("label.finds", sym("magnifyingglass", 12), h("input", { type: "search", "data-key": "find", placeholder: T("Search tasks"), "aria-label": T("Search tasks"), value: own.find || "", oninput: (e) => { own.find = e.target.value; again(); } })),
      h("div.list", ["Today", "Yesterday", "Earlier"].map((d) => { const some = all.filter((x) => day(x) === d); return some.length ? [h("h2", T(d)), some.map((x) => h("button.task" + (x === t ? ".on" : ""), { onclick: () => { own.run = x.run; again(); } }, landed(x.state === "active" || x.state === "done" ? x.state : "failed"), h("span", h("b", x.title), h("small", time(x))), h("span.mono", lasted(long(x)))))] : null; }))),
    t ? h("div.detail.done", h("div.panes", h("header", h("h1", t.title), h("p.cap11", `${when(t)} ${time(t)} · ${T({ "dry-run": "Dry-run", background: "Background", drive: "Drive", guide: "Guide" }[t.mode] || t.mode)} · ${T("{0} actions", t.steps.length)} · ${long(t).toFixed(1)} s` + (waited ? T(", {0} s of it waiting for you", (waited / 1000).toFixed(1)) : ""))),
      t.notes.length ? h("div.sunken", t.notes.join(" ")) : null,
      h("div.clocks", { "aria-hidden": "true" }, CLOCKS.map(([, name, color]) => h("span", h("i", { style: { background: color } }), T(name))), h("span", h("i.held"), T("Waited for you"))),
      h("div", t.steps.map((x, i) => h("div.action", { role: "group", "aria-label": T("Action {0}, {1}, {2} seconds: think {3} milliseconds, act {4}", i + 1, say(x), (total(x) / 1000).toFixed(1), Math.round(clock(x, "think")), Math.round(clock(x, "act"))) },
        h("span.mono.faint", String(i + 1)), h("span.what", h("span.mono", x.line), h("small", say(x))), h("b." + x.state, sym(x.state === "failed" ? "xmark" : "checkmark", 9, "bold")),
        h("span.six", { title: CLOCKS.map(([k, n]) => `${T(n)} ${Math.round(clock(x, k))} ms`).join("  ") }, h("span", CLOCKS.map(([k, , color]) => part(x, k, color))), x.waited ? h("small", T("waited {0} s for you", (x.waited / 1000).toFixed(1))) : null),
        h("span.mono.sum", `${(total(x) / 1000).toFixed(2)} s`)))),
      h("div.val", btn("Replay in Dry-run", () => post("replay", { run: t.run }), "old"), btn("Copy log", () => post("copy", { text: t.steps.map((x) => `${x.line}\t${(total(x) / 1000).toFixed(2)} s`).join("\n") }), "old"))))
      : h("div.empty", T(find ? "No tasks match your search" : "No tasks yet")),
  ];
}

// Once, before any picture is sent, and again when somebody new would get one (ShareView.swift).
function disclosure(s) {
  const app = s.values.captureMode === "app", c = s.consent;
  return [h("header", h("img", { src: "colleo://ui/icon.svg", alt: "" }), h("h1", T("Before Colleo starts"))),
    h("p.selectable", s.disclosure), c && c.added && c.added !== c.recipients ? h("p.added", T("New since you last agreed: {0}.", c.added)) : null,
    app ? [h("div.val", h("span.p2", T("App to share")), menu([["", T("Pick an app")], ...[...new Set([s.values.privateApp, ...s.apps])].filter(Boolean).map((a) => [a, a])], s.values.privateApp, (a) => set("privateApp", a), 200, { label: "App to share in Private mode" })), h("p.p2", s.sharing)]
      : h("p.p2", T("Private mode sends only the windows of one app you pick.")),
    h("div.val.last", btn("I understand", () => post("agree", { ok: true }), "old.go", { disabled: !c }), small(app ? "Share the whole screen" : "Use Private mode instead", () => set("captureMode", app ? "screen" : "app")))];
}

render = (s) => {
  const next = JSON.stringify([s, own]);
  if (next === shape) return;
  shape = next;
  const at = document.activeElement, key = at && at.dataset && at.dataset.key, from = key && at.selectionStart;
  const scroll = [...document.querySelectorAll(".panes, .mid, .list")].map((e) => e.scrollTop);
  root.classList.toggle("setup", PAGE === "setup");
  root.classList.toggle("before", PAGE === "disclosure");
  root.replaceChildren(...{ settings, setup, history, disclosure }[PAGE](s).flat(9).filter(Boolean));
  if (PAGE === "disclosure") { const last = root.lastElementChild.getBoundingClientRect(); post("fit", { h: Math.max(282, Math.ceil(last.bottom + 28)) }); }
  const lists = document.querySelectorAll(".panes, .mid, .list");
  if (own.pane === own.shownPane) scroll.forEach((y, i) => { if (lists[i]) lists[i].scrollTop = y; });
  own.shownPane = own.pane;
  shape = JSON.stringify([s, own]);
  const e = key && document.querySelector(`[data-key="${CSS.escape(key)}"]`);
  if (picking) repick();
  if (e) { e.focus(); if (from !== null && e.setSelectionRange) e.setSelectionRange(from, from); }
};
window.pane = (id) => { own.pane = id === "model" ? "models" : id; if (S) again(); };
