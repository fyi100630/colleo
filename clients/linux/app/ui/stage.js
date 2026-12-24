"use strict";
// A helper's live page and what the user does on it (BrowserStage.swift).

const pictures = {}; // whose page -> its last picture
window.pictured = (who, jpeg) => {
  pictures[who] = "data:image/jpeg;base64," + jpeg;
  for (const e of document.querySelectorAll("img[data-shows]")) if (e.dataset.shows === who) e.src = pictures[who];
};
const pageShot = (who, more) => h("img", { src: pictures[who] || null, "data-shows": who, draggable: "false", alt: "", ...more });
const helperName = (who) => (who === "colleo" ? "Colleo" : nameOf(who));

const PAGE_KEYS = ["Enter", "Tab", "Backspace", "Delete", "Escape", "ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End", "PageUp", "PageDown"];
const modsOf = (e) => [["altKey", "alt"], ["ctrlKey", "control"], ["metaKey", "command"], ["shiftKey", "shift"]].filter(([k]) => e[k]).map(([, name]) => name);

// Fills `place` with the live page. What the user does on it goes to the page.
function livePage(place, who) {
  const img = pageShot(who), act = (kind, more) => post("stage_act", { who, kind, ...more });
  const field = h("textarea", { "aria-label": T("The live page. Click and type to use it."), autocomplete: "off", autocorrect: "off", spellcheck: "false" });
  let moved = 0, held = null;
  // Where on the page, 0...1; null beside it.
  const at = (e) => {
    const r = place.getBoundingClientRect(), k = Math.min(r.width / img.naturalWidth, r.height / img.naturalHeight), w = img.naturalWidth * k, hi = img.naturalHeight * k;
    const x = (e.clientX - r.left - (r.width - w) / 2) / w, y = (e.clientY - r.top - (r.height - hi) / 2) / hi;
    return x >= 0 && x <= 1 && y >= 0 && y <= 1 ? { x, y } : null;
  };
  const mouse = (kind, e, more) => { const p = at(e); if (p) act(kind, { ...p, ...more, mods: modsOf(e) }); };
  const due = (e) => { if (e.timeStamp - moved <= 25) return false; moved = e.timeStamp; return true; };
  place.append(img, field);
  place.onmousedown = (e) => {
    if (e.button === 1) return;
    e.preventDefault();
    post("stage_keys");
    const r = place.getBoundingClientRect(); // the list of characters opens where the user clicked
    field.style.setProperty("left", `${e.clientX - r.left}px`);
    field.style.setProperty("top", `${e.clientY - r.top}px`);
    field.focus();
    held = e.button;
    mouse("down", e, { clicks: e.detail || 1, right: e.button === 2 });
    const up = (u) => { if (u.button !== held) return; held = null; removeEventListener("mouseup", up); mouse("up", u, { clicks: u.detail || 1, right: u.button === 2 }); };
    addEventListener("mouseup", up);
  };
  place.oncontextmenu = (e) => e.preventDefault();
  // Only once the user has clicked into the page: passing over it is no help.
  place.onmousemove = (e) => { if (held !== null ? held === 0 && due(e) : document.activeElement === field && due(e)) mouse(held === 0 ? "drag" : "move", e); };
  place.addEventListener("wheel", (e) => { e.preventDefault(); const k = e.deltaMode ? 24 : 1; if (e.deltaX || e.deltaY) { const p = at(e); if (p) act("scroll", { ...p, dx: e.deltaX * k, dy: e.deltaY * k }); } }, { passive: false });
  const typed = () => { if (field.value) { act("text", { text: field.value }); field.value = ""; } };
  field.oninput = (e) => { if (!e.isComposing) typed(); };
  field.addEventListener("compositionend", () => setTimeout(typed));
  field.onpaste = (e) => { e.preventDefault(); const t = e.clipboardData.getData("text/plain"); if (t) act("text", { text: t }); };
  field.onkeydown = (e) => {
    if (e.isComposing || e.key === "Process") return;
    const letter = e.key.toLowerCase(), command = (e.ctrlKey || e.metaKey) && !e.altKey && ["a", "c", "x", "z"].includes(letter);
    if (!command && !PAGE_KEYS.includes(e.key)) return;
    e.preventDefault();
    e.stopPropagation();
    act("key", { text: command ? letter : e.key, mods: modsOf(e) });
  };
}

// A helper's page with who it is, what they ask for, and the way back.
function pageCard(who, onClose) {
  const p = S.browse.pages[who] || {}, ardia = p.place === "ardia", name = helperName(who);
  return h("div.pagecard" + (onClose ? ".afloat" : ""), { "data-id": "page" + who, "data-hit": !!onClose },
    h("header", p.asks ? h("div.helpline", h("b" + (ardia ? ".four" : ""), p.asks), h("small", ardia ? T("{0} moved this page to your Ardia and waits for you.", name) : T("{0} waits. Click and type right here.", name)))
      : h("div", h("b", name), h("small", p.host)), h("span.gap"),
    p.asks ? h("button.tb", { title: T("{0} goes on from here", name), onclick: () => post("stage_done", { who }) }, T("Done")) : null,
    onClose ? h("button.shut", { title: T("Close the stage. The work goes on."), "aria-label": T("Close the stage"), onclick: onClose }, sym("xmark", 11, "semibold")) : null),
    ardia ? h("div.pageshot", { "data-id": "still" + who }, pageShot(who)) : h("div.livepage", { "data-id": "live" + who, "data-keep": true, "data-page": who }));
}

// The small picture in the corner.
function pagePreview() {
  const who = S.browse.latest, p = who && S.browse.pages[who], own = S.browse.own, show = () => post("stage_present", { who });
  if (!p) return null;
  return h("div.smallpage", { "data-id": "small", "data-hit": true, onmousedown: (e) => { if (e.button === 0 && !e.target.closest("button, .pageshot")) post("drag"); } },
    h("header", sym("globe", 11, "semibold"), h("b", helperName(who)), h("small", p.host), h("span.gap"),
      own ? h("button.over", { title: T("Use this page yourself"), onclick: show }, T("Take over")) : null,
      h("button.shut", { title: T("Hide for this task"), "aria-label": T("Hide preview for this task"), onclick: () => post("stage_hide") }, sym("xmark", 10, "semibold"))),
    h("div.pageshot", { "data-id": "shot", "aria-label": p.title, role: "img", onclick: own ? show : null }, pageShot(who)));
}
const largePage = () => (S.browse.open && S.browse.pages[S.browse.open] ? pageCard(S.browse.open, () => post("stage_close")) : null);

let pagesLooked = "[]";
function lookPages(root_) {
  const there = [...root_.querySelectorAll(".livepage")];
  for (const place of there) if (!place.firstChild) livePage(place, place.dataset.page);
  const now = JSON.stringify([...new Set(there.map((e) => e.dataset.page))].sort());
  if (now !== pagesLooked) { pagesLooked = now; post("stage_look", { who: JSON.parse(now) }); }
}
