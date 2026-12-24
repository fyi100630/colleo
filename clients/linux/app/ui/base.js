"use strict";
// What every page shares: the bridge to the app, words, small builders, icons.

const post = (a, more) => webkit.messageHandlers.colleo.postMessage(JSON.stringify({ a, ...more }));
let table = {};
let here = [];

// The person's language. The code says it in English; `{0}` takes the parts.
function T(text, ...parts) {
  let out = table[text];
  if (out === undefined) out = here.reduce((t, [mac, own]) => t.replaceAll(mac, own), text);
  return out.replace(/\{(\d)\}/g, (all, i) => (i < parts.length ? parts[i] : all));
}

// h("div.card.on", {onclick}, child, "text"): text is text, never markup.
function h(what, props, ...kids) {
  const [tag, ...classes] = what.split(".");
  const e = document.createElement(tag || "div");
  if (classes.length) e.className = classes.join(" ");
  if (props && (props.nodeType || typeof props !== "object" || Array.isArray(props))) { kids.unshift(props); props = null; }
  for (const [k, v] of Object.entries(props || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k.startsWith("on")) { e[k] = v; (e._on ||= []).push(k); }
    else if (k === "style") for (const [n, s] of Object.entries(v)) e.style.setProperty(n, s);
    else if (k in e && k !== "list" && typeof v !== "string") e[k] = v;
    else if (k === "value") { e.value = v; e._value = v; }
    else e.setAttribute(k, v === true ? "" : v);
  }
  e.append(...kids.flat(9).filter((k) => k !== null && k !== undefined && k !== false && k !== true));
  return e;
}

const NS = "http://www.w3.org/2000/svg";
function svg(box, w, height, shapes, width = 1.8, cls = "") {
  const e = document.createElementNS(NS, "svg");
  e.setAttribute("viewBox", box);
  e.setAttribute("width", w);
  e.setAttribute("height", height);
  e.setAttribute("stroke-width", width);
  e.setAttribute("aria-hidden", "true");
  if (cls) e.setAttribute("class", cls);
  for (const s of [shapes].flat()) {
    const p = document.createElementNS(NS, "path");
    p.setAttribute("d", s);
    e.append(p);
  }
  return e;
}

// The bar's own icons, point for point (SpotlightMenu.swift).
const DIGITS = {
  1: ["421.4 21 14 18", "M425 24.7L428.6 21.5L428.6 38.5M424.4 38.5L432.4 38.5"],
  2: ["485.1 21 14 18", "M487.2 25.1C487.2 22.6 489.4 21.5 492 21.5C494.8 21.5 496.9 23.2 496.9 25.7C496.9 28.4 494.5 30.6 487.2 38.5L497 38.5"],
  3: ["549.1 21 14 18", "M551.4 24.6C551.8 22.5 553.7 21.5 556.1 21.5C558.8 21.5 560.7 23.1 560.7 25.5C560.7 27.9 558.9 29.7 555.2 29.7C559.1 29.7 561.1 31.6 561.1 34.3C561.1 37 558.9 38.5 556 38.5C553.3 38.5 551.4 37.2 551.1 35.2"],
  4: ["613.1 21 14 18", "M622.6 38.5L622.6 21.5L614.8 33L625.4 33"],
};
// `w` is the line on the screen, whatever the size.
const line_ = (box, s, d, w) => { const e = svg(box, s, s, d, w); for (const p of e.children) p.setAttribute("vector-effect", "non-scaling-stroke"); return e; };
const icon = {
  cursor: (s = 24, w = 1.8) => line_("21 17.9 19.2 21", s, "M24.5 19L24.5 35.5L28.6 31.8L31.4 37.8L34 36.6L31.3 30.7L36.7 30.3Z", w),
  mic: (s = 24, w = 1.8) => line_("20.8 18 19.4 21", s, ["M26.9 23.1a3.6 3.6 0 0 1 7.2 0v4.4a3.6 3.6 0 0 1-7.2 0Z", "M23.9 27.3C23.9 31.5 26.9 34.1 30.5 34.1C34.1 34.1 37.1 31.5 37.1 27.3M30.5 34.1L30.5 37.5M26.9 37.5L34.1 37.5"], w),
  cancel: (s = 20) => svg("0 0 20 20", s, s, "M1.2 1.2L18.8 18.8M18.8 1.2L1.2 18.8", 2),
  confirm: (s = 20, w = 2) => line_("611.8 24 16.8 12.2", s, "M611.8 30.6L617.3 36.2L628.6 24", w),
  digit: (n) => line_(DIGITS[n][0], 20, DIGITS[n][1], 2),
};

// A part of a circle, from the right (Circle().trim). `d`: how wide the circle is.
function ring(fraction, color, width = 1.8, d = 54) {
  const r = d / 2, e = svg(`0 0 ${d} ${d}`, d, d, `M${d} ${r}A${r} ${r} 0 1 1 0 ${r}A${r} ${r} 0 1 1 ${d} ${r}`, width, "ring");
  e.style.color = color;
  e.firstChild.setAttribute("pathLength", "1");
  if (fraction < 1) e.firstChild.style.strokeDasharray = `${fraction} 2`;
  return e;
}

// The written answer: headings, lists, code, rules. Links stay plain text.
function markdown(text) {
  const box = h("div.md");
  const inline = (s) => s.split(/(\*\*[^*]+\*\*|`[^`]+`)/).map((p) => (
    /^\*\*.+\*\*$/.test(p) ? h("b", p.slice(2, -2)) : /^`.+`$/.test(p) ? h("code", p.slice(1, -1)) : p.replace(/\[([^\]]*)\]\([^)]*\)/g, "$1")));
  const lines = text.split("\n");
  for (let i = 0; i < lines.length; i++) {
    const s = lines[i];
    let m;
    if (/^\s*```/.test(s)) {
      const code = [];
      while (++i < lines.length && !/^\s*```/.test(lines[i])) code.push(lines[i]);
      box.append(h("pre", code.join("\n")));
    } else if ((m = /^(#{1,6})\s+(.*)/.exec(s))) box.append(h(m[1].length < 2 ? "h3" : "h4", inline(m[2])));
    else if (/^\s*(---+|\*\*\*+)\s*$/.test(s)) box.append(h("hr"));
    else if ((m = /^\s*([-*•]|\d+[.)])\s+(.*)/.exec(s))) {
      const kind = /\d/.test(m[1]) ? "ol" : "ul";
      let list = box.lastChild;
      if (!list || list.localName !== kind) box.append((list = h(kind)));
      list.append(h("li", { "data-n": parseInt(m[1], 10) || null }, inline(m[2])));
    } else if (s.trim()) box.append(h("p", inline(s)));
  }
  return box;
}

const since = (s) => (s < 60 ? `${Math.floor(s)}s` : `${Math.floor(s / 60)}m ${String(Math.floor(s % 60)).padStart(2, "0")}s`);

// The parts of a floating window that are really there: the rest lets clicks through.
let lastRects = "";
function rects() {
  const all = [...document.querySelectorAll("[data-hit]")].filter((e) => e.offsetParent !== null).map((e) => {
    const r = e.getBoundingClientRect();
    return [Math.floor(r.left), Math.floor(r.top), Math.ceil(r.width), Math.ceil(r.height), parseInt(getComputedStyle(e).borderTopLeftRadius, 10) || 0];
  });
  const now = JSON.stringify(all);
  if (now !== lastRects) post("rects", { rects: all });
  lastRects = now;
}
// The desktop keeps a window that can type inside the screen; the page then moves in it.
window.shift = (x, y) => { document.body.style.translate = x || y ? `${x}px ${y}px` : ""; rects(); };
function watchRects(element) {
  new ResizeObserver(rects).observe(element);
  new MutationObserver(() => requestAnimationFrame(rects)).observe(element, { childList: true, subtree: true, attributes: true });
  document.addEventListener("animationend", rects);
  document.addEventListener("transitionend", rects);
}

// A window's own frame, as the Mac draws it: the three buttons at the top left, and a bar to drag it by.
let behind = false, filled = false;
const lamp = (cls, says_, act, d, off) => h("button." + cls, { title: T(says_), "aria-label": T(says_), disabled: !!off, onclick: act, tabindex: "-1" }, d ? svg("0 0 12 12", 12, 12, d[0], 1.3, d[1]) : null);
function frame(inside, o = {}) {
  if (location.hash.startsWith("#fill:")) { document.body.append(inside); return; }
  const does = (what) => () => post("frame", { does: what });
  const bar = h("div.titlebar"), draw = () => bar.replaceChildren(h("div.lamps", lamp("shut", "Close", does("close"), ["M3.6 3.6L8.4 8.4M8.4 3.6L3.6 8.400", ""]), lamp("fold", "Minimize", does("mini"), ["M3 6H9", ""]), lamp("zoom", "Zoom", does("zoom"), ["M4 7.900V4.500Q4 4 4.500 4H7.900ZM8 4.100V7.500Q8 8 7.500 8H4.100Z", "fill"], !o.zooms)), ...(o.title ? [h("b", T(o.title))] : []));
  let from = null;
  bar.onmousedown = (e) => { from = e.button === 0 && !e.target.closest("button") ? [e.screenX, e.screenY] : null; };
  bar.onmousemove = (e) => { if (from && e.buttons & 1 && Math.hypot(e.screenX - from[0], e.screenY - from[1]) > 2) { from = null; post("frame", { does: "move" }); } };
  bar.ondblclick = (e) => { if (o.zooms && !e.target.closest("button")) post("frame", { does: "zoom" }); };
  document.body.classList.toggle("titled", !!o.title);
  document.body.append(h("div.framed", inside, bar));
  frame.draw = draw;
  draw();
}
window.front = (on) => { behind = !on; document.body.classList.toggle("behind", behind); };
window.filled_ = (on) => { filled = on; document.body.classList.toggle("filled", on); };

let S = null; // the last state the app sent
let render = () => {};
window.words = (w) => { table = w.table; here = w.here; document.documentElement.lang = w.code; document.documentElement.dir = w.rtl ? "rtl" : "ltr"; if (frame.draw) frame.draw(); if (S) render(S, true); };
window.show = (state) => { S = state; render(state); };
let mic = 0;
window.level = (v) => { mic = v; document.documentElement.style.setProperty("--mic", v.toFixed(2)); };
window.onload = () => post("loaded");
// The app menu's keys on the Mac.
document.addEventListener("keydown", (e) => {
  const does = e.ctrlKey && !e.altKey && !e.shiftKey && { n: "new_window", q: "quit" }[e.key];
  if (does) { e.preventDefault(); post(does); }
});
document.addEventListener("contextmenu", (e) => { if (e.target.localName !== "input") e.preventDefault(); });
