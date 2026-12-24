// The setup wizard, #setup on the windows' page (OnboardingView.swift and its steps):
// agent, what is sent, permissions, voice, browser, team, then an optional practice run.

const STEPS = ["agent", "share", "permissions", "voice", "browser", "team", "practice"];
const TABS = [["agent", "Agent"], ["permissions", "Permissions"], ["voice", "Voice"], ["browser", "Browser"], ["team", "Team"]];
const PAGES_ = { agent: "Agent", share: "What is sent", permissions: "Permissions", voice: "Voice", browser: "Browser", team: "Team", practice: "Practice" };
const COPY = {
  agent: ["Pick your agent", "It plans every step. Use an account already on this Mac, or set one up."],
  share: ["What is sent, and to whom", "Nothing leaves your Mac until you agree."],
  permissions: ["Let Colleo see, hear and act", "Allowed ones fold away. Each button opens the right place."],
  voice: ["Talk to it", "Pick a speech model to keep your voice on this Mac. Answers appear written on screen."],
  browser: ["Give it a browser", "Optional, and recommended. Your team gets its own browser for websites."],
  team: ["Meet your team", "Colleagues do the real project work. Set them up one by one; one is enough to start."],
  practice: ["Try it safely", "Optional. A practice app, right here; nothing on your Mac is touched."],
};
// A control says what it is and what it does, for a screen reader too.
const says = (label, hint, value) => ({ "aria-label": label, title: hint || null, "aria-description": [hint, value].filter(Boolean).join(" ") || null });
const quiet = (title, act, o = {}) => h("button.quiet" + (o.accent ? ".accent" : ""), { onclick: act, disabled: !!o.off, ...says(o.label || title, o.hint) }, o.icon ? sym(o.icon, 13, "medium") : null, title);
const wide = (title, act, o = {}) => h("button.btn" + (o.first ? ".go" : ""), { onclick: act, disabled: !!o.off, ...says(o.label || title, o.hint) }, o.icon ? sym(o.icon, 13, "medium") : null, title);
const mark = (on, text) => h("span.tagged" + (on ? ".on" : ""), sym(on ? "checkmark.circle.fill" : "circle", 12, "semibold"), text);
const flick = (title, detail, on, act, hint) => h("button.flick", { role: "switch", "aria-checked": String(on), title: T(hint), onclick: () => act(!on) },
  h("span", h("b", T(title)), detail ? h("small", detail) : null), h("em", T(on ? "On" : "Off")), h("i" + (on ? ".on" : "")));
const cap = (text, small_) => h("kbd" + (small_ ? ".lesser" : ""), text);
const headline = (text) => h("h3", T(text));

// ---- 1. the agent

const LOOK = "scroll down";
const manual = () => S.providers.filter((p) => p.key || p.vendor === "ollama");
const isManual = () => manual().some((p) => p.name === S.values.provider);
const keyed = () => !provider().key || S.keys.includes(provider().key);
const pick = (name) => { delete own.model; delete own.key; own.replace = false; post("key_forget"); set("provider", name); };
const dataLine = (names) => (names.length ? T("Data goes to {0}", names.join(", ")) : T("Data stays on this Mac"));

function firstLook() {
  if (!S.lookPossible && !S.look) return null;
  const x = S.look, line = !x ? null : x.state === "running" ? T("Starting Colleo on this Mac") : x.state === "done" ? T("Done in {0} ms: “{1}” became a scroll, with no model. Dry run, nothing moved.", x.ms, T(LOOK)) : x.why;
  return h("div.look", mini(24), quiet(x ? T("Try “{0}” again", T(LOOK)) : T("See it work first: try “{0}”", T(LOOK)), () => post("look"), { accent: true, off: !S.lookPossible,
    hint: T("A dry run with no model, no key and no permission: Colleo turns the words into a scroll and shows it. Nothing moves, nothing is captured and nothing leaves this Mac.") }),
    h("span.grow"), h("small" + (line ? "" : ".none"), { role: "status" }, line || T("No key · dry run")));
}

function signedIn() {
  if (!looked) { looked = true; post("accounts"); }
  const at = S.accounts, checking = !Object.keys(at).length;
  const cards = [["codex", "ChatGPT", "bubble.left.and.text.bubble.right.fill", "Your ChatGPT plan through the Codex CLI. No API key.", "Use ChatGPT", "OpenAI"],
    ["antigravity", "Antigravity", "triangle.fill", "Your Antigravity plan through the agy CLI. No API key.", "Use Antigravity", "Google"]].filter(([cli]) => at[cli] === "signed-in" && (cli === "codex" || S.values.agyAsMainModel));
  const row = ([cli, name, sign, detail, button, company]) => {
    const on = provider().vendor === (cli === "codex" ? "chatgpt" : "antigravity"), q = cli === "antigravity" && S.quota;
    return h("div.account" + (on ? ".on" : ""), h("i", sym(sign, 16, "semibold")),
      h("span.grow", h("span.two", h("b", name), h("small", T("Signed in on this Mac"))), h("small", T(detail)), h("strong", dataLine([company])),
        q ? h("small.left_", q["5h"] === null ? null : h("b.ok", T("5h {0}% left", Math.round(q["5h"] * 100))), q.weekly === null ? null : h("span", T("Weekly {0}% left", Math.round(q.weekly * 100))), h("span", T("Includes AGY Live Voice"))) : null),
      on ? h("span.chosen", sym("checkmark.circle.fill", 12, "semibold"), T("Selected")) : wide(T(button), () => post("plan_use", { cli, on: true }), { hint: T(detail) }));
  };
  const codexOut = ["signed-out", "api-key-only"].includes(at.codex) || S.signing.codex;
  return h("section", h("div.over", headline("Signed in on this Mac"), quiet(T("Check again"), () => post("accounts", { quota: true }), { accent: true, off: checking, hint: T("Asks Codex again whether you are signed in") })),
    checking ? h("p.busy", { role: "status" }, spin(), T("Looking for agents signed in on this Mac")) : cards.length ? h("div.box", cards.map(row)) : h("p", T("No ChatGPT plan is signed in on this Mac yet.")),
    !checking && codexOut ? h("div.six_", h("p", T("Codex is on this Mac but not signed in with ChatGPT. Sign in to use your ChatGPT plan, with no API key.")), signIn("codex")) : null,
    !checking && (at.codex === "missing" || S.settingUp === "codex") ? [h("p", T("Have a ChatGPT plan? Colleo can use it through Codex, OpenAI’s own tool, with no API key.")), toolList(["codex"])] : null,
    h("small.cap10", T("Colleo only asks each tool whether it is signed in. It never opens their sign-in files.")));
}

function byHand(open) {
  const p = provider(), known = isManual(), v = S.values, check = S.keyCheck && S.keyCheck.provider === p.name ? S.keyCheck : null, busy = !!check && check.state === "checking";
  const save = (anyway) => { const value = (own.key || "").trim(); if (value && !busy) { own.replace = false; post("key_check", { provider: p.name, value, anyway: !!anyway }); } };
  const put = wide(T(busy ? "Checking" : "Check and save"), () => save(), { off: busy || !(own.key || "").trim(), label: T("Check and save key"), hint: T("Asks {0} whether the key works (a free request, no screenshot), then saves it to your login keyring", p.name) });
  return h("section.ten", h("button.quiet.fold", { "aria-expanded": String(open), onclick: () => { own.manual = !open; again(); }, title: T("An API key, kept in your keyring, or a model running on this Mac") }, sym(open ? "chevron.down" : "chevron.right", 13, "medium"), T("Configure manually")),
    open ? h("div.box.roomy",
      h("div.row", h("b", T("Service")), menu(manual().map((x) => [x.name, x.vendor === "ollama" ? T("Ollama, on this Mac") : x.name]), known ? v.provider : null, pick, 220, { label: "Service", say: T("Choose a service"), hint: T("The company or router whose API key you use") }),
      known && !keyed() && p.where ? quiet(T("Get a key"), () => post("link", { url: "https://" + p.where }), { accent: true, hint: T("Opens {0} in your browser", p.where.split("/")[0]) }) : null),
      !known ? null : [
        p.vendor === "ollama" ? h("p", T("Ollama on this Mac. No key, no cloud. Install Ollama, then run ollama pull {0} once in Terminal{1}. Colleo never downloads it for you.", v.model || p.model, (v.model || p.model) === p.model ? T(" (a 3.3 GB download)") : ""))
          : [keyed() && !own.replace ? h("div.row", mark(true, T(check && check.verdict === "notVerified" ? "Key saved, not verified" : "Key saved in your keyring")), quiet(T("Replace"), () => { own.replace = true; post("key_forget"); again(); }, { accent: true, label: T("Replace key"), hint: T("Paste a new {0} key", p.name) }))
            : h("div.row", text("key", "", () => save(), { secret: true, button: true, hint: T("Paste your {0} key", p.name), width: "fill", typed: (x) => { put.disabled = busy || !x.trim(); } }), put),
          check && check.state === "done" ? h("div.row", { role: "status" }, h("span.said" + (check.saves ? ".ok" : ""), sym(check.saves ? "checkmark.circle.fill" : "exclamationmark.triangle.fill", 12), check.words), ["unreachable", "refused"].includes(check.verdict) && (own.key || "").trim() ? quiet(T("Save without checking"), () => save(true), { accent: true }) : null) : null,
          h("p", T("Kept as {0} in your login keyring.", p.key))],
        h("div.row", h("b", T("Model")), picker("setup", { sources: mainSources().filter((x) => x.id === p.name).map((x) => ({ ...x, ready: true })), source: p.name, model: v.model, width: 300, act: (source, m) => post("main_model", { source, model: m }) })),
        S.picks && S.picks.length ? h("small.picks", S.picks.map((t) => h("div", t))) : null,
        h("strong", dataLine(p.vendor === "ollama" ? [] : S.sendsTo))]) : null);
}

function agent() {
  const planners = Object.entries(S.accounts).some(([c, at]) => at === "signed-in" && (c === "codex" || (c === "antigravity" && S.values.agyAsMainModel))), demo = provider().vendor === "fake";
  const open = "manual" in own ? own.manual : (!planners && Object.keys(S.accounts).length > 0) || (isManual() && keyed());
  return [firstLook(), signedIn(), byHand(open),
    demo ? h("div.row", mark(true, T("Demo model")), h("p", T("Demo runs on this Mac and never acts. It shows a plan and where it would act. Pick a real model to get work done.")))
      : quiet(T("Just looking? Use the Demo model"), () => pick("Demo"), { accent: true, hint: T("A scripted model with no key and no network, for a first look") })];
}

// ---- 1b. what is sent

const pane_ = (...kids) => h("div.glasswin", h("span.lights", h("i"), h("i"), h("i")), kids);
const mist = (text, sign, on) => h("span.mist" + (on ? ".on" : ""), sign ? sym(sign, 11, "semibold") : null, text, on ? sym("checkmark.circle.fill", 12, "semibold") : null);

function shareArt() {
  const app = S.values.captureMode === "app" ? S.values.privateApp || T("One app") : null;
  return h("div.shareart", h("div.stackart", app ? [h("div.masked.a", sym("eye.slash.fill", 13)), h("div.masked.b")] : null,
    pane_(h("div.skeleton", h("i.block"), h("span", [96, 76, 102, 58].map((w) => h("i", { style: { width: `${w}px` } }))))), h("span.under", app ? T("Only {0}", app) : T("Whole screen"))),
  h("span.flow", h("i"), h("i"), h("i"), h("i"), sym("arrow.right", 12, "semibold")),
  h("div.to", S.sendsTo.length ? S.sendsTo.slice(0, 3).map((n) => mist(n, "lock.shield.fill")) : mist(T("This Mac only"), "desktopcomputer", true)));
}

function share() {
  const v = S.values, app = v.captureMode === "app";
  return [h("div.disclosure", S.disclosure),
    S.consent && S.consent.added && S.consent.added !== S.consent.recipients ? h("div.newline", sym("exclamationmark.circle.fill", 13, "semibold"), T("New since you last agreed: {0}.", S.consent.added)) : null,
    h("div.row", h("b", T("Share")), pills(T("Share"), [["screen", T("Whole screen")], ["app", T("Private mode: one app")]], v.captureMode, (x) => set("captureMode", x))),
    app ? [h("div.row.ten", h("b", T("App to share")), menu([["", T("Pick an app")], ...[...new Set([v.privateApp, ...S.apps])].filter(Boolean).map((a) => [a, a])], v.privateApp, (a) => set("privateApp", a), 220, { label: "App to share in Private mode", hint: T("Only this app's windows are sent. The rest is blacked out.") })), S.sharing ? h("p", S.sharing + (/[.。]$/.test(S.sharing) ? "" : ".")) : null]
      : h("p", T("Private mode sends only the windows of one app you pick.") + " " + T("Turn it on here or later in Settings > Safety & Privacy.")),
    h("div.vault", sym("checkmark.shield.fill", 14, "semibold"), h("span", h("b", T("Password fields stay closed")), h("small", T("Colleo never reads a password field and blacks it out in every picture."))))];
}

// ---- 2. permissions

const PERMS = { apps: ["hand.tap.fill", "Act"], screen: ["rectangle.dashed.badge.record", "See"], microphone: ["mic.fill", "Hear"], stop: ["hand.raised.fill", "Stop"] };
const allowed = () => S.permissions.filter((p) => p.ok).length;
const permissionArt = () => h("div.tiles", S.permissions.map((p) => h("div.tile" + (p.ok ? ".on" : ""), h("i", sym(PERMS[p.id][0], 26, "medium"), h("em", sym(p.ok ? "checkmark.circle.fill" : "circle", 18, "semibold"))), h("b", T(PERMS[p.id][1])))));

// Background or Drive: who moves the pointer. Drive never starts unless the user picks it here or in Settings.
function modeCard(mode, icon_) {
  const on = (S.values.mode === "drive") === (mode === "drive"), [, title] = MODES.find(([m]) => m === mode);
  return h("button" + (on ? ".on" : ""), { "aria-pressed": String(on), onclick: () => set("mode", mode), ...says(T(title), T(MODE_NOTES[mode])) }, h("i", sym(icon_, 16, "semibold")), h("span", h("b", T(title)), h("small", T(MODE_NOTES[mode]))));
}

function permissions() {
  const first = S.permissions.findIndex((p) => !p.ok);
  return [S.permissions.map((p, i) => p.ok
    ? h("div.perm.done", { "aria-label": T("{0}: allowed", p.name) }, h("i", sym(PERMS[p.id][0], 14, "semibold")), h("b", p.name), h("span.grow"), mark(true, T("Allowed")))
    : h("div.perm" + (i === first ? ".next" : ""), h("i", sym(PERMS[p.id][0], 17, "semibold")), h("span.grow", h("b", p.name), h("small", p.why)), mark(false, T(i === first ? "Next" : "Not yet")),
      p.act ? wide(T(p.act), () => post("permission", { id: p.id }), { first: i === first, label: p.act === "Allow" ? T("Allow {0}", p.name) : T("Open Settings") + ": " + p.name }) : null)),
  h("div.howto", h("b.mid15", T("How should Colleo work?")), h("div", modeCard("background", "macwindow.on.rectangle"), modeCard("drive", "cursorarrow.motionlines"))),
  first < 0 ? null : h("p.later", T("Not now? Continue, and turn them on later in Settings > Safety & Privacy."))];
}

// ---- 3. voice

function voice() {
  const v = S.values, computer = v.voiceSource === "computer" && v.speechModel, use = (id) => { set("voiceSource", "computer"); set("speechModel", id); };
  const row = (sign, on, name, size, detail, ...act) => h("div.speech" + (on ? ".on" : ""), h("i", sym(on ? "checkmark.circle.fill" : sign, 15, "semibold")), h("span.grow", h("span.two", h("b", name), size ? h("small", size) : null), detail), act);
  const model_ = (m) => {
    const ready = m.state === "ready", on = ready && computer === m.id, busy = S.speechWorking === m.id, bad = typeof m.state === "string" && m.state.startsWith("failed"), n = Math.round(m.state * 100);
    return row("waveform", on, m.name, m.id === S.speechTip ? T("Recommended · {0}", m.size) : m.size,
      busy ? h("span.busy", h("span.bar", { role: "progressbar", "aria-label": T("Download progress"), "aria-valuenow": String(n) }, h("i", { style: { width: `${n}%` } })), h("small", T("Downloading {0}%", n))) : h("small" + (bad ? ".wraps" : ""), { title: bad ? null : T(m.what) }, bad ? m.state.slice(8) : T(m.what)),
      busy ? wide(T("Cancel"), () => post("speech", { what: "cancel" }), { label: T("Cancel download"), hint: T("Stops the {0} download. Nothing half-downloaded is kept.", m.name) })
        : on ? mark(true, T("In use")) : ready ? wide(T("Use"), () => use(m.id), { label: T("Use {0}", m.name), hint: T("Already on this Mac. Turns your speech into text here.") })
          : wide(T(bad ? "Try again" : "Download"), () => post("speech", { what: "install", id: m.id }), { off: !!S.speechWorking, label: T("Download {0}", m.name), hint: T("Downloads {0} once from Hugging Face, checks every file, then keeps your voice on this Mac", m.size) }));
  };
  return [h("div.keys", h("b", T("Hold")), v.talk.split("+").flatMap((k, i) => [i ? h("span", "+") : null, cap(shown(k))]), h("b", T("to talk, in any app."))),
    v.open ? h("div.keys.less", h("b", T("Or press")), cap(shown(v.open), true), h("small", T("to type from any app — no microphone needed."))) : null,
    h("section.six_", headline("Speech to text"), h("div.box", S.speech.map(model_),
      row("cloud", !computer, T("Cloud"), "", h("small.wraps", T("No download. Your voice goes with your request, to the companies you agreed to.")), !computer ? mark(true, T("In use")) : wide(T("Use"), () => set("speechModel", ""), { label: T("Use cloud speech to text"), hint: T("Sends your voice with your request instead of keeping it on this Mac") }))),
    h("p", T(computer ? "Your voice stays on this Mac, so Live mode stays off. The text of what you say still goes to your model." : "Nothing downloads until you pick a model. You can continue without one and pick it later in Settings > Voice."))),
    v.agyAsMainModel && (S.accounts.antigravity === "signed-in" || provider().vendor === "antigravity") ? h("div.box.agy", mini(26, "mic", "var(--ok)"), h("span.grow", h("b", T("AGY Live Voice Mode ready")), h("small.cap10", T("Uses your Antigravity subscription (antigravity-live:auto) with barge-in and zero API keys."))), mark(true, T("Zero key"))) : null,
    flick("Also speak replies", T("Off by default. Answers are always written on screen; this reads them out loud too."), v.voiceOn, (on) => set("voiceOn", on), "Turns spoken replies on or off. Answers stay written on screen either way."),
    v.voiceOn ? [h("div.row", pills(T("Reply voice"), [["system", T("On this Mac")], ["openai", "OpenAI"]], v.voiceEngine, (x) => set("voiceEngine", x)), wide(T("Play a test reply"), () => post("test_voice"), { icon: "speaker.wave.2.fill", hint: T("Speaks one sample line in the chosen voice. No microphone needed.") })),
      h("p", T(v.voiceEngine === "system" ? "Spoken on this Mac. Nothing leaves it." : S.keys.includes("OPENAI_API_KEY") ? "Each reply's text goes to OpenAI." : "Needs an OpenAI key. Until then it speaks on this Mac."))] : null];
}

// ---- 4. the browser: what it is good for, and one button

function browserStep() {
  const point = (sign, title, detail) => h("div.point", h("i", sym(sign, 14, "semibold")), h("span", h("b", T(title)), h("small", T(detail))));
  return [browserCard(), h("div.points", point("bolt", "Faster on websites", "Colleo reads pages directly instead of looking at pictures of your screen."),
    point("macwindow.on.rectangle", "Works in the background", "Your own browser and your mouse stay yours."),
    point("hand.raised", "Asks before anything lasting", "Sending, buying, posting and deleting wait for your yes."),
    point("lock", "Knows only what you give it", "It starts signed out. In Settings you can sign in, or copy single sign-ins from your browser."))];
}

// ---- practice: a small app drawn here; no model, no picture taken, nothing clicked

const GUIDE = [["idle", "Watch it search a practice app."], ["asked", "You said: search the directory for Jev."], ["clickField", "Clicking the search field"], ["typing", "Typing Jev"], ["pressSearch", "Pressing Search"], ["done", "Done. Your pointer never moved."]];
const still = matchMedia("(prefers-reduced-motion: reduce)");
let playing = 0;
function play() {
  clearInterval(playing);
  own.guide = 1;
  playing = setInterval(() => {
    own.guide += 1;
    if (own.guide >= GUIDE.length - 1) { clearInterval(playing); if (S.values.voiceOn) post("test_voice"); }
    again();
  }, still.matches ? 700 : 1100);
  again();
}
function stage() {
  const n = own.guide || 0, at = GUIDE[n][0], onField = at === "clickField" || at === "typing", typed = n >= 3, end = at === "done";
  const [x, y] = onField ? [284, 75] : at === "pressSearch" ? [442, 81] : [590, 84];
  const orb_ = h("span.actor", mini(38, end ? "check" : "cursor", end ? "var(--ok)" : null)), before = own.actor || [590, 84];
  orb_.style.transform = `translate(${before[0] - 19}px, ${before[1] - 19}px)`;
  requestAnimationFrame(() => requestAnimationFrame(() => { orb_.style.transform = `translate(${x - 19}px, ${y - 19}px)`; }));
  Object.defineProperty(own, "actor", { value: [x, y], writable: true, configurable: true, enumerable: false });
  return h("div.playstage",
    h("div.practice", h("div.lights", h("i"), h("i"), h("i"), h("b", T("Practice: Directory"))),
      h("div.pfield", h("span.input" + (onField ? ".on" : "") + (typed ? "" : ".ghost"), sym("magnifyingglass", 11), typed ? "Jev" : T("Search people")), h("span.press" + (at === "pressSearch" ? ".on" : ""), T("Search"))),
      h("div.found" + (end ? ".on" : ""), end ? sym("checkmark.circle.fill", 12) : null, end ? T("Results for Jev: Jev Lindqvist") : T("No search yet"))),
    n < 2 ? h("span.asked" + (n ? ".said" : ""), icon.cursor(12, 1.5), n ? T("“Search the directory for Jev”") : T("Idle orb · tap or type")) : null,
    orb_, n > 1 && !end ? h("span.caption", { style: { left: `${Math.min(x + 22, 480)}px`, top: `${y + 18}px` } }, T(GUIDE[n][1])) : null);
}

function practice() {
  const v = S.values, n = own.guide || 0, d = S.demo, busy = !!d && d.state === "running";
  const line_ = !d ? null : busy ? T("Planning on your screen") : d.state === "failed" ? d.why : d.instant ? T("Ran instantly. Dry run, nothing moved.") : T(d.steps === 1 ? "Planned 1 step. Nothing was clicked." : "Planned {0} steps. Nothing was clicked.", d.steps);
  const safe = (lead, text) => h("div.safe", h("span", lead), h("b", text));
  return [h("div.row", wide(T(n ? "Run again" : "Show me"), play, { icon: "play.fill", off: n > 0 && n < 5, hint: T("Colleo searches a practice directory in the picture above. Nothing on your Mac is touched.") }), h("span.told", { role: "status" }, T(GUIDE[n][1]))),
    h("div.row.ten", quiet(keyed() ? T("Or try a dry run on your own screen") : T("Or try “{0}” on your screen", T(LOOK)), () => post("practice"), { accent: true, off: busy, hint: T("Dry run: Colleo looks and plans on your real screen, and clicks nothing. Uses the model you picked.") }), h("small", { role: "status" }, line_)),
    h("div.row", h("b", T("Mode")), pills(T("Mode"), [["background", T("Background: acts for you")], ["guide", T("Guide: points, you click")]], v.mode, (m) => set("mode", m))),
    h("div.safes", safe(S.stopKey ? cap(S.stopKey, true) : [cap("esc", true), cap("esc", true)], T(S.stopKey ? "Press it to stop everything, any time." : "Press Esc twice to stop everything, any time.")),
      safe(sym("hand.raised.fill", 15, "semibold"), T(v.confirmRisky ? "It asks first before sends, deletes, purchases, payments and passwords." : "Auto mode is on: it works without asking. To approve sends, deletes and payments first, choose Permission in Settings > Safety.")),
      safe(mini(22), T("For vague goals, Colleo asks or offers choices in the Colleo bar."))),
    h("div.box.flicks", flick("Open Colleo at login", null, S.login, (on) => post("login", { on }), "Starts Colleo when you log in"),
      flick("Remember my recent tasks", T("Kept on this Mac. A short summary goes with each request."), v.memory, (on) => set("memory", on), "Memory of your recent tasks and stated preferences")),
    h("div.keys.less", v.open ? cap(shown(v.open)) : null, h("b", T(v.open ? "opens Colleo from any app, even when its menu-bar icon is hidden." : "Open Colleo any time from its menu-bar icon, or open the app again."))),
    S.shortcutNote ? h("p.newline.light", sym("exclamationmark.triangle.fill", 12), T(S.shortcutNote)) : null];
}

// ---- the frame around the pages

const colleagues_ = () => teamSetup({ hired: [...((S.team && S.team.colleagues) || []), ...(S.team && S.team.colleagues ? [] : S.values.teamDrafts)], ready: S.ready, problem: S.teamProblem }, toolList, again);
const BODY = { agent, share, permissions, voice, browser: browserStep, team: colleagues_, practice };
const HERO = { share: [150, shareArt], permissions: [132, permissionArt], practice: [168, stage] };

function setup() {
  const at = Math.max(0, STEPS.indexOf(S.values.onboardingStep)), id = STEPS[at], tab = TABS.findIndex(([t]) => t === (id === "share" ? "agent" : id));
  const go = (step, forward) => { post("step", { step, forward }); };
  const next = () => { if (id === "share") post("understood", { names: S.sendsTo }); if (at + 1 < STEPS.length) go(STEPS[at + 1], true); else post("setup_done"); };
  const granted = allowed(), all = S.permissions.length, [title, subtitle] = id === "permissions" && granted === all ? ["All allowed", "Colleo can see, hear and act. Nothing more to do here."] : COPY[id];
  const main = T(id === "share" ? "I understand" : id === "practice" ? "Done" : "Continue"), hero = HERO[id];
  const about = id === "share" ? T("Agrees to what is sent and to whom, then goes on. Nothing is sent before this.") : id === "practice" ? T("Finishes setup. You can change all of this in Settings.") : T("Goes to {0}", T(PAGES_[STEPS[at + 1]]));
  const skipTo = { agent: "share", voice: "browser", browser: "team", team: "practice" }[id];
  const more_ = wide(main, next, { first: true, off: id === "share" && S.values.captureMode === "app" && !S.values.privateApp, hint: about + " " + T("Return also does this.") });
  more_.dataset.main = "";
  // The next page comes in from the right while the last one leaves to the left; a redraw meanwhile goes on where they were.
  if (own.shownStep !== id) {
    const last = own.shownStep && document.querySelector(".steppage:not(.leaving)");
    Object.defineProperty(own, "moved", { value: { at: last ? performance.now() : -1e4, last: last && last.cloneNode(true) }, writable: true, configurable: true, enumerable: false });
    own.shownStep = id;
  }
  const gone = performance.now() - own.moved.at, moves = gone < 550, style = moves ? { "animation-delay": `${-gone}ms` } : {};
  if (moves && own.moved.last) { own.moved.last.className = "steppage leaving"; own.moved.last.inert = true; own.moved.last.setAttribute("aria-hidden", "true"); own.moved.last.style.animationDelay = `${-gone}ms`; }
  return [moves ? own.moved.last : null, h("div.steppage" + (moves ? ".coming" : ""), { style },
    h("div.obtop", h("img", { src: "colleo://ui/icon.svg", alt: "" }), h("b", "Colleo"), h("span.grow"),
      h("div.tabs", { role: "img", "aria-label": tab < 0 ? T("All steps done. Practice, optional.") : T("Step {0} of {1}: {2}", tab + 1, TABS.length, T(TABS[tab][1])) }, TABS.map(([, name], i) => h("span" + (i === tab ? ".on" : ""), (tab < 0 || i < tab) ? sym("checkmark", 10, "bold") : h("b", String(i + 1)), T(name))))),
    hero ? h("div.hero", { "aria-hidden": "true", style: { height: `${hero[0]}px` } }, hero[1]()) : null,
    h("div.mid", h("h1", T(title)), h("p.sub", T(subtitle)), h("div.body." + id, BODY[id]())),
    h("div.foot_", at ? quiet(T("Back"), () => go(STEPS[at - 1]), { icon: "chevron.left", hint: T("Goes to the previous step. Esc also goes back.") }) : null, h("span.grow"),
      id === "permissions" ? h("small.count_", T(all === 3 ? "{0} of 3 allowed" : "{0} of {1} allowed", granted, all)) : null,
      skipTo ? quiet(T("Skip"), () => go(skipTo, true), { hint: T("Keeps the defaults and goes to {0}", T(PAGES_[skipTo])) }) : null, more_))];
}

document.addEventListener("keydown", (e) => {
  if (PAGE !== "setup" || !S || e.isComposing) return;
  const field = ["INPUT", "SELECT", "TEXTAREA"].includes(e.target.tagName), button = e.target.tagName === "BUTTON";
  if (e.key === "Enter" && !field && !button) { const b = document.querySelector("[data-main]"); if (b && !b.disabled) b.click(); }
  if (e.key === "Escape" && S.values.onboardingStep && S.values.onboardingStep !== "agent") { post("step", { step: STEPS[STEPS.indexOf(S.values.onboardingStep) - 1] }); }
});
