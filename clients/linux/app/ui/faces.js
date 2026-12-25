"use strict";
// What several windows show: colleagues' faces, setting up a team and its tools,
// and keeping elements while a page is drawn again (TeamViews.swift).

const TINTS = { coral: "#ff7246", blue: "#5e9bff", green: "#2fb981", violet: "#9a7bff", amber: "#f2a93b", teal: "#2ab3c0", pink: "#f0709f", slate: "#8390a6" };
const ENGINES = [["claude", "Claude Code"], ["agy", "AGY"], ["codex", "Codex"]];
const COMPANIES = { claude: "Anthropic", agy: "Google", codex: "OpenAI" };
const PEOPLE = [["Mia", "Design and front end", "coral"], ["Theo", "Server and data", "blue"], ["Ines", "Testing and review", "green"], ["Noah", "Research and writing", "violet"], ["Lena", "Apps for phones", "amber"], ["Kai", "Automation", "teal"], ["Ada", "Data and charts", "pink"], ["Sam", "A bit of everything", "slate"]];

// A glass orb in their colour that thinks, talks or looks stuck.
function orb(color, size = 34, mood = "calm", o = {}) {
  const alive = !o.still && !(mood === "calm" && size < 40);
  return h("span.orbface." + mood + (alive ? ".alive" : ""), { "aria-hidden": "true", ...(o.go ? { "data-go": o.go, "data-order": o.order || 0 } : {}), style: { "--s": `${size}px`, "--c": TINTS[color] || TINTS.slate, ...o.style } }, h("i.sheen"), h("i.eyes", h("i"), h("i")));
}
const teamBtn = (title, act, o = {}) => h("button.tb" + (o.quiet ? ".quiet" : ""), { onclick: act, disabled: !!o.disabled, "data-mark": o.mark || null }, o.plain ? title : T(title));

// Makes `old` look like `next`, keeping its elements: what is typed, what plays
// and what moves goes on. `data-id` names an element among its siblings;
// `data-keep` is left alone once it is there.
function morph(old, next) {
  if (old.nodeType !== next.nodeType || old.nodeName !== next.nodeName || (old.dataset?.id || "") !== (next.dataset?.id || "")) { old.replaceWith(next); return next; }
  if (old.nodeType === 3) { if (old.data !== next.data) old.data = next.data; return old; }
  if (old.dataset?.keep !== undefined) return old;
  for (const a of [...old.attributes]) if (!next.hasAttribute(a.name) && a.name !== "style") old.removeAttribute(a.name);
  for (const a of next.attributes) if (a.name !== "style" && old.getAttribute(a.name) !== a.value) old.setAttribute(a.name, a.value);
  const css = next.getAttribute("style") || "", had = old._css ?? old.getAttribute("style") ?? "";
  if (css !== had) { old.setAttribute("style", css); }
  old._css = css;
  for (const k of old._on || []) if (!(next._on || []).includes(k)) old[k] = null;
  for (const k of next._on || []) old[k] = next[k];
  old._on = next._on;
  if ("disabled" in next) old.disabled = next.disabled;
  if (next._value !== undefined && next._value !== old._value) { old._value = next._value; if (old.value !== next._value) old.value = next._value; }
  const named = new Map([...old.children].filter((e) => e.dataset?.id).map((e) => [e.dataset.id, e]));
  let at = old.firstChild;
  for (const kid of [...next.childNodes]) {
    const id = kid.dataset?.id, same = id ? named.get(id) : at && !at.dataset?.id ? at : null;
    if (same && same.nodeName === kid.nodeName) {
      if (same !== at) old.insertBefore(same, at);
      const now = morph(same, kid);
      at = now.nextSibling;
    } else old.insertBefore(kid, at);
  }
  while (at) { const gone = at; at = at.nextSibling; gone.remove(); }
  if (old.localName === "select" && old.value !== next._value) old.value = next._value;
  return old;
}
const plural = (names) => names.length < 2 ? names.join("") : new Intl.ListFormat((document.documentElement.lang || "en").replace(/^en$/, "en-GB"), { type: "conjunction" }).format(names);

// Setting up colleagues one after another: in setup, and on the dashboard while
// there is no team (TeamSetup.swift). `st` = {hired, ready, problem}, `tools`: the
// list to set one up with, `redo`: draw again.
let hiring = null;
function suggestion(taken, engines) {
  const names = new Set(taken.map((c) => c.name.toLowerCase()));
  const [name, role, color] = PEOPLE.find((p) => !names.has(p[0].toLowerCase())) || ["New", "", "slate"];
  const used = (e) => taken.filter((c) => c.engine === e).length;
  return { name, role: T(role), color, screen: "ask", engine: [...engines].sort((a, b) => used(a) - used(b))[0] || "claude" };
}
function hurdle(c, taken) {
  const name = c.name.trim();
  if (!name) return T("Give this colleague a name.");
  if ([...name].length > 20 || /\s/.test(name) || !/^\p{L}/u.test(name)) return T("A name is one word, such as Mia.");
  if (["you", "me", "user", "everyone", "all", "team", "colleo"].includes(name.toLowerCase())) return T("“{0}” already means something here. Choose another name.", name);
  if (taken.some((x) => x.name.toLowerCase() === name.toLowerCase())) return T("There is already a {0}.", name);
  return "";
}
function teamSetup(st, tools, redo) {
  const c = hiring || suggestion(st.hired, st.ready), why = hurdle(c, st.hired);
  const put = (o, quiet) => { hiring = { ...c, ...o }; if (!quiet) redo(); };
  const row = (title, ...kids) => h("div.frow", h("b", T(title)), kids);
  const field = (title, key, hint, say) => row(title, h("input.tfield", { value: c[key], placeholder: T(hint), "aria-label": T(title), title: T(say), "data-id": "hire-" + key + st.hired.length, oninput: (e) => put({ [key]: e.target.value }) }));
  return h("div.hire",
    st.hired.length ? h("div.joined", st.hired.map((x) => h("span", { "aria-label": T("{0} is in your team", x.name) }, orb(x.color, 28), x.name))) : null,
    !st.ready.length ? [h("p", T("Colleagues work through your own Claude, ChatGPT or Google account. Set up one to begin. You can add the others later.")), tools()]
      : st.hired.length < 8 ? h("div.hireform", { "data-id": "n" + st.hired.length },
        h("div.hello", orb(c.color, 128, "talking"), h("button.btn", { title: T("Plays this colleague's voice"), onclick: () => post("hear_colleague", { name: c.name, voice: c.voice || "", seat: st.hired.length }) }, T("Hear {0}", c.name))),
        h("div.fields",
          field("Name", "name", "For example Mia", "One word. You use it to talk to this colleague."),
          field("Good at", "role", "For example design and front end", "Colleo uses this to decide who does what."),
          row("Colour", h("div.dots8", Object.keys(TINTS).map((n) => h("button" + (c.color === n ? ".on" : ""), { "aria-label": T("Colour: {0}", T(n)), title: T("Gives this colleague the colour {0}", n), "aria-pressed": String(c.color === n), style: { background: TINTS[n] }, onclick: () => put({ color: n }) })))),
          row("Works with", pills(T("Works with"), ENGINES.filter(([e]) => st.ready.includes(e)), c.engine, (e) => put({ engine: e, model: "" })),
            h("small", T("Reads the project folder and sends what the work needs to {0}, through your own account.", COMPANIES[c.engine] || T("its maker")))),
          ...(teamModels(c.engine).length ? [row("Model", menuOf([["", T("Chosen by {0}", engineName(c.engine))], ...teamModels(c.engine).map((m) => [m.id, m.title])], c.model || "", (m) => put({ model: m })))] : []),
          h("div.val", h("button.btn", { title: T("Puts this colleague in your team and goes to the next one"), disabled: !!why, onclick: () => { hiring = null; post("team_hire", { colleague: { ...c, name: c.name.trim() } }); redo(); } }, c.name ? T("Add {0}", c.name) : T("Add")), h("small", why)))) : null,
    st.problem ? h("p.warn", st.problem) : null);
}

const engineName = (e) => (ENGINES.find(([x]) => x === e) || [0, e || ""])[1];
// The system's pop-up button, as wide as what it shows.
const menuOf = (options, value, act) => h("label.pop.fits", h("span", (options.find(([v]) => v === value) || options[0])[1]), sym("chevron.down", 8, "bold"),
  h("select", { "aria-label": T("Model"), title: T("Which of the tool's models this colleague uses"), onchange: (e) => act(e.target.value) }, options.map(([v, t]) => h("option", { value: v, selected: v === value }, t))));

// ---- parts of the settings that setting up a team needs as well

const card = (...kids) => h("div.cardbox", kids);
const btn = (title, act, kind = "", o = {}) => h("button.btn" + (kind ? "." + kind : ""), { onclick: act, ...o }, T(title));
const tag = (on, yes, no) => h("span.tagged" + (on ? ".on" : ""), sym(on ? "checkmark.circle.fill" : "circle", 12, "semibold"), T(on ? yes : no));
const small = (title, act, o) => h("button.linkish", { onclick: act, ...o }, T(title));
const spin = (size = 16) => h("i.spin", { "aria-hidden": "true", style: { "--s": `${size}px` } }, Array.from({ length: 8 }, (_, i) => h("i", { style: { "--i": i } })));
const mini = (size, kind = "cursor", status = null) => h("span.miniorb" + (status ? ".marked" : "") + (kind === "check" ? ".done" : ""), { style: { "--d": `${size}px`, "--status": status || "none" } }, icon[kind === "check" ? "confirm" : kind](kind === "check" ? (size * .44 - 2) * .913 : size * .44, kind === "check" ? 1.9 : 1.5));

// Two or three ways, the chosen one with a check mark (OBSegments).
const pills = (label, options, value, act) => h("span.pills", { role: "group", "aria-label": T(label) }, options.map(([v, title]) => h("button" + (v === value ? ".on" : ""), { "aria-pressed": String(v === value), "aria-label": T("{0}: {1}", T(label), T(title)), title: T("Choose {0} for {1}", T(title), T(label).toLowerCase()), onclick: () => act(v) }, v === value ? sym("checkmark", 10, "bold") : null, T(title))));
// A question over the whole window, with the system's own look (confirmationDialog).
function ask(title, text, yes, act, kind = "bad") {
  const shut = () => { box.remove(); document.removeEventListener("keydown", key, true); };
  const key = (e) => { if (e.key === "Escape") { e.preventDefault(); e.stopImmediatePropagation(); shut(); } };
  const no = h("button", { onclick: shut }, T("Cancel"));
  const box = h("div.asks", { role: "alertdialog", "aria-label": T(title) }, h("div", h("img", { src: "colleo://ui/icon.svg", alt: "" }), h("b", T(title)), h("p", text), h("button" + (kind ? "." + kind : ""), { onclick: () => { shut(); act(); } }, T(yes)), no));
  (document.querySelector(".framed") || document.body).append(box);
  document.addEventListener("keydown", key, true);
  no.focus();
}

let looked = false;
const TOOLS = [["claude", "Claude Code", "Claude account"], ["codex", "Codex", "ChatGPT account"], ["antigravity", "AGY", "Google account"]];
// One line for each coding tool: ready, or the one button that gets it ready.
function toolList(only) {
  if (!looked) { looked = true; post("accounts"); }
  return [card(TOOLS.filter(([cli]) => !only || only.includes(cli)).map(([cli, name, account]) => {
    const at = S.accounts[cli], busy = S.settingUp === cli, needs = { missing: "Set up", "signed-out": "Sign in" }[at];
    const say = busy ? T("Finish in the Terminal window that opened. Colleo notices when it is done.") : T(at === "missing" ? "Works with your {0}. Not on this Mac yet." : at === "signed-out" ? "Sign in with your {0}." : "Works with your {0}.", T(account));
    return h("div.line.toolrow", h("span.what", h("b", name), h("small", say)), h("span.val", busy ? [spin(), h("button.quiet", { onclick: () => post("tool_cancel"), title: T("Stops waiting for {0}", name) }, T("Cancel"))] : !at ? h("span.p2", T("Checking")) : needs ? btn(needs, () => post("tool", { cli }), "", { disabled: !!S.settingUp, "aria-label": T(needs === "Set up" ? "Set up {0}" : "Sign in to {0}", name), title: T("Opens Terminal, where {0} is installed if needed and signs you in", name) }) : tag(true, "Ready")));
  })), S.setupProblem ? h("p.p2.warn.under8", S.setupProblem) : null];
}
