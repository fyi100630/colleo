// The one way to choose a model, wherever one is chosen (ModelPicker.swift, ModelFamily.swift):
// where it comes from on the left, its models on the right, thinking levels beside each.
// Used by Settings and the setup wizard and by the team's window; `S` is what the app sent.

const LEVELS = { minimal: "Minimal", low: "Low", medium: "Medium", high: "High", xhigh: "Very high", max: "Max" };
// "Gemini Neon" with Low, Medium and High, instead of three lines; only when the title names a level in brackets.
function families(list) {
  const out = [];
  for (const m of list || []) {
    const name = m.title || m.id, found = name.match(/^(.*)\(([^()]*)\)$/), level = (found && LEVELS[found[2].toLowerCase()]) || "", title = level ? found[1].trim() : name;
    const same = level && out.find((f) => f.title === title && f.variants[0].level);
    if (same) same.variants.push({ id: m.id, level });
    else out.push({ title, variants: [{ id: m.id, level }], sees: m.sees });
  }
  return out;
}
// A name for people when nobody gave one: "gemini-helium-low" is "Gemini Helium Low".
const readable = (id) => (/[/:]/.test(id) ? id : id.split("-").filter(Boolean).map((w) => (w.toLowerCase() === "gpt" ? "GPT" : w[0].toUpperCase() + w.slice(1))).join(" "));
const called = (f, v) => (v.level ? `${f.title} ${T(v.level)}` : f.title);
const matches = (f, words) => { const hay = [f.title, ...f.variants.flatMap((v) => [v.id, v.level])].join(" ").toLowerCase(); return words.toLowerCase().split(" ").filter(Boolean).every((w) => hay.includes(w)); };
// The level to begin with: the one chosen now, else the middle one.
const starts = (f, level) => f.variants.find((v) => v.level === level) || f.variants.find((v) => v.level === "Medium") || f.variants[Math.floor(f.variants.length / 2)];
function modelIn(source, model) {
  for (const f of (source && source.families) || []) { const v = f.variants.find((x) => x.id === model); if (v) return called(f, v); }
  return null;
}

const teamModels = (engine) => (S.team && S.team.models && S.team.models[engine]) || [];
// The coding tools, those that are not installed last.
function toolSources() {
  const here_ = (S.team && S.team.engines) || S.ready || [], all = ENGINES.map(([id, title]) => ({ id, title, note: "Included in your plan", families: families(teamModels(id)), own: true, ready: here_.includes(id) }));
  return [...all.filter((x) => x.ready), ...all.filter((x) => !x.ready)];
}
// "Gemini Neon (High)", or the tool's name while it chooses itself.
const modelName = (engine, model) => { const m = model && teamModels(engine).find((x) => x.id === model); return model ? (m && m.title) || readable(model) : engineName(engine); };

// A menu of the system for whatever is chosen from a list: {title, on, act}, {title, items}, {head} or "-".
let choices = [];
function choose(rows, e) {
  choices = [];
  const pack = (r) => (r === "-" ? { line: true } : r.head ? { head: r.head } : r.items ? { title: r.title, items: r.items.filter(Boolean).map(pack) } : { title: r.title, on: !!r.on, n: choices.push(r.act) - 1 });
  const b = e.currentTarget.getBoundingClientRect();
  post("choose", { rows: rows.filter(Boolean).map(pack), at: [b.left, b.top, b.width, b.height].map(Math.round) });
}
window.chosen = (n) => { if (choices[n]) choices[n](); };
// One tool's models, its own choice first (ModelChoices).
function modelRows(engine, picked, act) {
  const list = teamModels(engine), one = (title, id) => ({ title, on: picked === id, act: () => act(id) });
  return [one(T("Chosen by {0}", engineName(engine)), ""), list.length ? "-" : null, ...list.map((m) => one(m.title, m.id)), picked && !list.some((m) => m.id === picked) ? one(picked, picked) : null];
}
const toolRows = (engine, model, act) => ((S.team && S.team.engines) || []).map((e) => ({ title: engineName(e), items: modelRows(e, engine === e ? model || "" : null, (m) => act(e, m)) }));
// Who does a step of a plan, and with which model: their own unless another is picked for this step alone (StepWorkerMenu).
function workerRows(people, who, engine, model, underWay, act) {
  const c = people.find((x) => x.id === who);
  return [...(underWay ? [] : [{ head: T("Who does it") }, ...people.map((x) => ({ title: [x.name, x.role].filter(Boolean).join(", "), on: x.id === who, act: () => act(x.id, ...(x.id === who ? [engine, model] : ["", ""])) }))]),
    { head: T("Model for this step") }, c ? { title: `${T("Same as always")}: ${modelName(c.engine, c.model)}`, on: !engine, act: () => act(who, "", "") } : null, ...toolRows(engine, model, (e, m) => act(who, e, m))];
}

const pickers = {};
let picking = null; // which one is open, the source looked at and what is searched

// o: sources, source, model, width, act(source, model)
function picker(key, o) {
  pickers[key] = o;
  const s = o.sources.find((x) => x.id === o.source);
  const title = !o.source ? (s ? T(s.title) : T("Choose")) : !o.model ? (s ? (s.own ? T("{0}, its setting", T(s.title)) : T("Choose a model")) : T("Choose")) : modelIn(s, o.model) || readable(o.model);
  const from = o.sources.length > 1 && o.source && o.model && s ? T(s.title) : null; // several plans offer the same models
  return h("button.picker", { "data-pick": key, "aria-haspopup": "dialog", "aria-expanded": String(!!picking && picking.key === key), "aria-label": T("Model") + ": " + [title, from].filter(Boolean).join(", "), style: { width: `${o.width || 230}px` },
    onclick: () => { if (picking && picking.key === key) return unpick(); picking = { key, look: null, search: "" }; look_(); repick(); } },
    h("span", title), from ? h("small", from) : null, h("i"), sym("chevron.up.chevron.down", 9, "semibold"));
}
const unpick = () => { const key = picking && picking.key; picking = null; repick(); const b = key && document.querySelector(`[data-pick="${CSS.escape(key)}"]`); if (b) { b.setAttribute("aria-expanded", "false"); b.focus({ focusVisible: false }); } };
const lookedAt = (o) => o.sources.find((s) => s.id === (picking.look ?? o.source)) || o.sources.find((s) => s.ready);
const look_ = () => { const s = lookedAt(pickers[picking.key]); if (s) post("models", { name: s.id }); }; // its list is asked for when somebody looks

function pickList(o) {
  const s = lookedAt(o), pick = (source, model, stay) => { o.act(source, model); if (!stay) unpick(); };
  const line = (title, note, on, act) => h("button.pickline" + (on ? ".on" : ""), { "aria-pressed": String(on), onclick: act }, sym("checkmark", 10.5, "bold"), h("span", h("b", title), note ? h("small", note) : null));
  const tab = (x) => h("button.picktab" + (x === s ? ".on" : "") + (x.ready ? "" : ".off"), { "aria-pressed": String(x === s), onclick: () => { picking.look = x.id; picking.search = ""; look_(); repick(); } }, h("b", T(x.title)), h("small", T(x.ready ? x.note : "Not set up")));
  const right = [];
  if (s && !s.ready) {
    right.push(h("div.unset", h("b", T("{0} is not set up on this Mac.", T(s.title))), h("p", T(["claude", "agy", "codex"].includes(s.id) || s.note === "Included in your plan"
      ? "Install it or sign in under Settings > Colleagues, then its models appear here." : "Save its API key under Settings > Models, then its models appear here."))));
  } else if (s) {
    const search = picking.search.trim(), all = s.families.filter((f) => !search || matches(f, search)), has = (id) => s.families.some((f) => f.variants.some((v) => v.id === id));
    const family = (f) => {
      const now = s.id === o.source ? f.variants.find((v) => v.id === o.model) : null;
      return [line(f.title, f.sees === true ? T("Reads the screen") : f.sees === false ? T("Text only") : null, !!now, () => pick(s.id, starts(f, now && now.level).id, f.variants.length > 1)),
        f.variants.length > 1 && now ? h("div.thinks", h("small", T("Thinks")), f.variants.map((v) => h("button" + (v === now ? ".on" : ""), { "aria-pressed": String(v === now), onclick: () => pick(s.id, v.id, true) }, T(v.level)))) : null];
    };
    if (s.typed || s.families.length > 8) {
      right.push(h("div.picksearch", h("input.field", { type: "text", "data-key": "picksearch", autocomplete: "off", spellcheck: "false", value: picking.search, placeholder: T(s.typed ? "Search, or type a model name" : "Search"), "aria-label": T("Search"),
        oninput: (e) => { picking.search = e.target.value; repick(); },
        onkeydown: (e) => { if (e.key !== "Enter" || e.isComposing || !search) return; if (all.length) pick(s.id, starts(all[0]).id); else if (s.typed) pick(s.id, search); } })));
    }
    right.push(h("div.picklist", { "data-scroll": s.id },
      s.own && !search ? (s.id ? line(T("Your setting in {0}", T(s.title)), T("The model you set up there yourself."), s.id === o.source && !o.model, () => pick(s.id, "")) : line(T(s.title), T(s.note), !o.source, () => pick("", ""))) : null,
      all.slice(0, 120).map(family),
      s.typed && search && !has(search) ? line(T("Use “{0}”", search), T("Exactly this name."), false, () => pick(s.id, search)) : null,
      !all.length && !search && !s.own ? h("p", T(s.typed ? "This service gave no list. Type the name of a model above." : "No list yet. It appears as soon as the tool has answered.")) : null,
      s.id === o.source && o.model && !search && !has(o.model) ? line(o.model, T("Chosen now"), true, () => {}) : null));
  }
  return h("div.pickbox", { role: "dialog", "aria-label": T("Model") }, o.sources.length > 1 ? h("div.picktabs", o.sources.map(tab)) : null, h("div.pickright", right));
}

// Draws what is open again, after its button was drawn again.
function repick() {
  const old = document.querySelector(".pickover"), o = picking && pickers[picking.key], b = picking && document.querySelector(`[data-pick="${CSS.escape(picking.key)}"]`);
  if (!o || !b) { picking = null; if (old) old.remove(); return; }
  const list = old && old.querySelector(".picklist"), at = list && list.dataset.scroll, y = list ? list.scrollTop : 0, tabs = old && old.querySelector(".picktabs"), y2 = tabs ? tabs.scrollTop : 0;
  const typing = old && document.activeElement && old.contains(document.activeElement) && document.activeElement.selectionStart;
  const over = h("div.pickover" + (old ? "" : ".fresh"), { onpointerdown: (e) => { if (e.target === over) unpick(); } }, h("i.pickarrow"), pickList(o));
  if (old) old.replaceWith(over); else document.body.append(over);
  const box = over.querySelector(".pickbox"), r = b.getBoundingClientRect(), wide = box.offsetWidth, high = box.offsetHeight, below = r.bottom + 12 + high <= innerHeight - 6, above = r.top - 12 - high >= 6;
  const x = Math.min(Math.max(8, r.left + r.width / 2 - wide / 2), innerWidth - wide - 8), top = below ? r.bottom + 12 : above ? r.top - 12 - high : Math.max(6, Math.min(innerHeight - high - 6, r.bottom + 12));
  box.style.setProperty("left", `${x}px`); box.style.setProperty("top", `${top}px`);
  const arrow = over.querySelector(".pickarrow");
  arrow.style.setProperty("left", `${r.left + r.width / 2 - 8}px`); arrow.style.setProperty("top", `${below ? top - 8 : top + high - 8}px`); arrow.hidden = !below && !above;
  over.style.setProperty("--from", `${r.left + r.width / 2}px ${below ? r.bottom : r.top}px`);
  const now = over.querySelector(".picklist"), tabs2 = over.querySelector(".picktabs");
  if (now && now.dataset.scroll === at) now.scrollTop = y;
  if (tabs2) tabs2.scrollTop = y2;
  const field = over.querySelector("input");
  if (field && (!old || typeof typing === "number")) { field.focus(); if (typeof typing === "number") field.setSelectionRange(typing, typing); }
}
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && picking) { e.preventDefault(); e.stopImmediatePropagation(); unpick(); } }, true);
window.addEventListener("resize", () => { if (picking) repick(); });
