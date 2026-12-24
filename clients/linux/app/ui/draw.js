"use strict";
// Drawings over the screen, where Colleo acted, the plan's sticky note and the live
// preview (DrawLayer.swift, BuddyViews.swift, PlanViews.swift). The page to be
// is in the address: #draw, #ripple, #note, #preview, #hands.

const PAGE = location.hash.slice(1);
const root = h("div");
document.body.append(root);

// ---- drawings

const COLORS = { red: "#ff3b30", orange: "#ff9500", yellow: "#ffcc00", green: "#34c759", mint: "#00c7be", teal: "#30b0c7", cyan: "#32ade6", blue: "#007aff", indigo: "#5856d6", purple: "#af52de", pink: "#ff2d55", brown: "#a2845e", gray: "#8e8e93", white: "#ffffff", black: "#000000" };
const canopy = () => getComputedStyle(document.documentElement).getPropertyValue("--canopy").trim();
const colorOf = (i) => COLORS[i.color] || i.color || canopy();
const born = new Map();
let layer, cards = new Map(), drawing = 0;

const opacity = (i, t) => Math.min(1, t / 0.15) * (i.left === null ? 1 : Math.min(1, Math.max(0, (i.left - t + 0.8) / 0.8)));
function progress(i, t) {
  const u = Math.min(1, t / i.drawTime);
  return ["pen", "marker", "stroke"].includes(i.shape) ? u : 1 - (1 - u) ** 3;
}

function bend(i) {
  const [a, b] = [i.points[0], i.points[i.points.length - 1]], d = Math.hypot(b[0] - a[0], b[1] - a[1]);
  if (i.straight || d <= 1) return null;
  let n = [-(b[1] - a[1]) / d, (b[0] - a[0]) / d];
  if (n[1] > 0 || (n[1] === 0 && n[0] > 0)) n = [-n[0], -n[1]];
  const by = Math.min(d * 0.2, 80);
  return [(a[0] + b[0]) / 2 + n[0] * by, (a[1] + b[1]) / 2 + n[1] * by];
}

// The shape as points, so any part of it can be drawn while it grows.
function outline(i) {
  const [x, y, w, k] = i.rect, out = [];
  if (["box", "highlight"].includes(i.shape)) {
    const r = Math.min(8, Math.min(w, k) / 3);
    out.push([x + r, y]);
    for (const [cx, cy, from] of [[x + w - r, y + r, -90], [x + w - r, y + k - r, 0], [x + r, y + k - r, 90], [x + r, y + r, 180]]) {
      for (let a = 0; a <= 90; a += 15) out.push([cx + r * Math.cos(((from + a) * Math.PI) / 180), cy + r * Math.sin(((from + a) * Math.PI) / 180)]);
    }
    out.push([x + r, y]);
  } else if (["circle", "ellipse"].includes(i.shape)) {
    for (let a = 0; a <= 72; a++) out.push([x + w / 2 + (w / 2) * Math.cos(-Math.PI / 2 + (a * Math.PI) / 36), y + k / 2 + (k / 2) * Math.sin(-Math.PI / 2 + (a * Math.PI) / 36)]);
  } else if (i.shape === "arrow" && bend(i)) {
    const [a, b, c] = [i.points[0], i.points[1], bend(i)];
    for (let t = 0; t <= 1.0001; t += 0.04) out.push([0, 1].map((n) => (1 - t) ** 2 * a[n] + 2 * t * (1 - t) * c[n] + t * t * b[n]));
  } else if (["stroke", "pen", "marker"].includes(i.shape)) {
    const p = i.points;
    for (let j = 0; j < p.length - 1; j++) { // Catmull-Rom, as Smooth.segments
      const [p0, p1, p2, p3] = [p[Math.max(0, j - 1)], p[j], p[j + 1], p[Math.min(p.length - 1, j + 2)]];
      const c1 = [0, 1].map((n) => p1[n] + (p2[n] - p0[n]) / 6), c2 = [0, 1].map((n) => p2[n] - (p3[n] - p1[n]) / 6);
      for (let t = 0; t <= 1; t += 0.125) out.push([0, 1].map((n) => (1 - t) ** 3 * p1[n] + 3 * t * (1 - t) ** 2 * c1[n] + 3 * t * t * (1 - t) * c2[n] + t ** 3 * p2[n]));
    }
  } else out.push(...i.points);
  return out;
}

function trace(c, points, k) {
  let total = 0;
  const parts = points.slice(1).map((p, n) => { const d = Math.hypot(p[0] - points[n][0], p[1] - points[n][1]); total += d; return d; });
  let left = total * k;
  c.beginPath();
  c.moveTo(...points[0]);
  for (let n = 0; n < parts.length && left > 0; n++) {
    const f = Math.min(1, parts[n] ? left / parts[n] : 1);
    c.lineTo(...[0, 1].map((a) => points[n][a] + (points[n + 1][a] - points[n][a]) * f));
    left -= parts[n];
  }
}

const SANS = "Inter, 'Noto Sans CJK TC', system-ui, sans-serif", LABEL = `600 12.5px ${SANS}`, TEXT = LABEL.replace("12.5", "15");
const ruler = document.createElement("canvas").getContext("2d");
const wide = (text, font) => { ruler.font = font; return Math.ceil(ruler.measureText(text).width); };
const inside = ([x, y, w, k], [px, py]) => px >= x && py >= y && px < x + w && py < y + k;
// The display a drawing is on.
const screenOf = (i) => S.screens.find((s) => inside(s, i.anchor || S.pointer)) || S.screens[0];

// A label's frame, its top in the middle of `at`, kept on the display.
function labelRect(i, text, at, glyph = i.icon) {
  const w = Math.min(420, wide(text, LABEL)) + 38 + (SYMBOLS[glyph] ? 18 : 0), k = 23, [x, y, sw, sh] = screenOf(i);
  return [Math.max(x + 4, Math.min(x + sw - w - 4, at[0] - w / 2)), Math.max(y + 4, Math.min(y + sh - k - 4, at[1])), w, k];
}

// Beside the shape when there is room, else under it, else over it: beside covers the least of the app.
function labelAt(i) {
  const [w, k] = labelRect(i, i.text, [0, 0], null).slice(2), [sx, sy, sw, sh] = screenOf(i);
  if (["arrow", "line"].includes(i.shape)) {
    const a = i.points[0], b = i.points[i.points.length - 1];
    return [a[0], a[1] <= b[1] ? a[1] - k - 8 : a[1] + 8]; // at the tail, away from the head
  }
  if (i.shape === "step") {
    const [x, y] = i.anchor, left = x - 19 - w / 2;
    return [(left - w / 2 >= sx + 8 ? left : x + 19 + w / 2) + (SYMBOLS[i.icon] ? 9 : 0), y - k / 2];
  }
  const [x, y, rw, rh] = i.rect, side = x + rw + 10 + w / 2;
  if (side + w / 2 <= sx + sw - 8) return [side, y + rh / 2 - k / 2];
  return [x + rw / 2, y + rh + 16 + k > sy + sh ? y - k - 8 : y + rh + 8];
}

function pill(c, i, [left, top, w, k], glyph = i.icon) {
  const color = colorOf(i), mark = SYMBOLS[glyph];
  c.save();
  Object.assign(c, { shadowColor: "rgba(0,0,0,.25)", shadowBlur: 8, shadowOffsetY: 2, fillStyle: color });
  c.beginPath(); c.roundRect(left, top, w, k, k / 2); c.fill();
  c.restore();
  Object.assign(c, { strokeStyle: "rgba(255,255,255,.85)", lineWidth: 1 });
  c.stroke();
  brand(c, left + 15, top + k / 2, "#fff", color);
  if (mark) stamp(c, glyph, left + 28, top + k / 2 - 7);
  Object.assign(c, { font: LABEL, fillStyle: "#fff", textAlign: "left", textBaseline: "middle" });
  c.fillText(i.text, left + (mark ? 46 : 28), top + k / 2 + 0.5, 420);
}

// A white symbol, 14 points wide and high.
const stamps = {};
function stamp(c, name, x, y) {
  if (!stamps[name]) {
    const e = sym(name, 13, "medium");
    e.setAttribute("xmlns", NS);
    e.setAttribute("color", "#fff");
    e.setAttribute("preserveAspectRatio", "none");
    e.setAttribute("width", 56);
    e.setAttribute("height", 56);
    stamps[name] = new Image();
    stamps[name].onload = () => { if (!drawing) drawing = requestAnimationFrame(paint); };
    stamps[name].src = "data:image/svg+xml," + encodeURIComponent(new XMLSerializer().serializeToString(e));
  }
  if (stamps[name].complete) c.drawImage(stamps[name], x, y, 14, 14);
}

// Colleo's own mark: a drawing never passes for the app under it.
function brand(c, x, y, disc, ink) {
  c.fillStyle = disc;
  c.beginPath(); c.arc(x, y, 7, 0, 7); c.fill();
  Object.assign(c, { font: `800 9.5px ${SANS}`, fillStyle: ink, textAlign: "center", textBaseline: "middle" });
  c.fillText("F", x, y + 0.5);
}

function one(c, i, t) {
  const color = colorOf(i), k = progress(i, t), alpha = opacity(i, t);
  c.globalAlpha = alpha;
  if (i.shape === "step") {
    const s = k < 0.7 ? 0.6 + (0.48 * k) / 0.7 : 1.08 - (0.08 * (k - 0.7)) / 0.3, [x, y] = i.anchor;
    c.save();
    Object.assign(c, { shadowColor: "rgba(0,0,0,.3)", shadowBlur: 8, shadowOffsetY: 2, fillStyle: color });
    c.beginPath(); c.arc(x, y, 13 * s, 0, 7); c.fill();
    c.restore();
    Object.assign(c, { strokeStyle: "#fff", lineWidth: 2 });
    c.stroke();
    Object.assign(c, { font: `700 ${13 * s}px ${SANS}`, fillStyle: "#fff", textAlign: "center", textBaseline: "middle" });
    c.fillText(String(i.step || 1), x, y + 0.5);
    if (i.text && k > 0.5) pill(c, i, labelRect(i, i.text, labelAt(i)));
    return;
  }
  if (i.shape === "label") return pill(c, i, labelRect(i, i.text, i.anchor));
  if (i.shape === "text") {
    brand(c, i.anchor[0] + 7, i.anchor[1], color, "#fff");
    c.save();
    Object.assign(c, { font: TEXT, fillStyle: color, textAlign: "left", textBaseline: "middle", shadowColor: "rgba(0,0,0,.55)", shadowBlur: 4 });
    c.fillText(i.text, i.anchor[0] + 18, i.anchor[1]);
    c.restore();
    return;
  }
  const w = inkWidth(i), points = outline(i);
  Object.assign(c, { lineCap: "round", lineJoin: "round" });
  if (i.shape === "marker") {
    trace(c, points, k);
    Object.assign(c, { globalAlpha: alpha * 0.38, strokeStyle: color, lineWidth: w });
    c.stroke();
    return;
  }
  c.save();
  Object.assign(c, { shadowColor: color, shadowBlur: 10, strokeStyle: color, lineWidth: w, globalAlpha: alpha * 0.55 });
  trace(c, points, k); c.stroke();
  c.restore();
  Object.assign(c, { strokeStyle: "rgba(0,0,0,.28)", lineWidth: w + 2.5 });
  trace(c, points, k); c.stroke();
  Object.assign(c, { strokeStyle: color, lineWidth: w });
  c.stroke();
  if (["box", "highlight"].includes(i.shape) && k >= 1) { c.globalAlpha = alpha * 0.08; c.fillStyle = color; c.fill(); c.globalAlpha = alpha; }
  if (i.shape === "arrow" && k > 0.8) {
    const from = bend(i) || i.points[0], b = i.points[1], a = Math.atan2(b[1] - from[1], b[0] - from[0]), size = 11 + w * 1.6;
    c.globalAlpha = alpha * Math.min(1, (k - 0.8) / 0.2);
    c.beginPath(); c.moveTo(...b);
    for (const by of [-Math.PI / 7, Math.PI / 7]) c.lineTo(b[0] - Math.cos(a + by) * size, b[1] - Math.sin(a + by) * size);
    c.closePath();
    Object.assign(c, { strokeStyle: "rgba(0,0,0,.28)", lineWidth: 2.5, fillStyle: color });
    c.stroke(); c.fill();
  }
  if (i.text && k > 0.6) {
    c.globalAlpha = alpha * Math.min(1, (k - 0.6) / 0.4);
    pill(c, i, labelRect(i, i.text, labelAt(i), null), null);
  }
}

// ---- what the pointer is on

const isCard = (i) => ["card", "answer"].includes(i.shape);
const inkWidth = (i) => i.width || { marker: 16, arrow: 3.5, stroke: 3.5, pen: 3.5 }[i.shape] || 3;
const age = (i) => performance.now() / 1000 - born.get(i.id);
let hover = null;

function closeRect(i) {
  const [x, y] = ["arrow", "line"].includes(i.shape) ? i.points[0] : ["step", "label", "text"].includes(i.shape) ? [i.anchor[0] + 14, i.anchor[1] - 14] : [i.rect[0] + i.rect[2], i.rect[1]];
  return [x - 9, y - 9, 18, 18];
}

// Badge, label and text: all of it.
function solids(i) {
  const [x, y] = i.anchor;
  if (i.shape === "step") return [[x - 13, y - 13, 26, 26], ...(i.text ? [labelRect(i, i.text, labelAt(i))] : [])];
  if (i.shape === "label") return [labelRect(i, i.text, i.anchor)];
  if (i.shape === "text") return [[x, y - 9, wide(i.text, TEXT) + 18, 18]];
  return i.text ? [labelRect(i, i.text, labelAt(i), null)] : [];
}

// A shape: a band along its line, so what is inside a box still takes the clicks.
function band(i) {
  if (["step", "label", "text"].includes(i.shape)) return [];
  const by = Math.max(12, inkWidth(i) + 8) / 2;
  if (["box", "highlight"].includes(i.shape)) {
    const [x, y, w, k] = i.rect;
    return [[x - by, y - by, w + 2 * by, 2 * by], [x - by, y + k - by, w + 2 * by, 2 * by], [x - by, y - by, 2 * by, k + 2 * by], [x + w - by, y - by, 2 * by, k + 2 * by]];
  }
  const points = outline(i), out = [points[0]];
  for (let n = 1; n < points.length; n++) {
    const a = points[n - 1], b = points[n], steps = Math.ceil(Math.hypot(b[0] - a[0], b[1] - a[1]) / by);
    for (let m = 1; m <= steps; m++) out.push([a[0] + ((b[0] - a[0]) * m) / steps, a[1] + ((b[1] - a[1]) * m) / steps]);
  }
  const apart = out.filter((p, n) => !n || n === out.length - 1 || n % 2 === 0 || Math.hypot(p[0] - out[n - 1][0], p[1] - out[n - 1][1]) > by * 0.7);
  return apart.map(([x, y]) => [x - by, y - by, 2 * by, 2 * by]);
}

const solid = (i) => born.has(i.id) && opacity(i, age(i)) > 0.3;
const grown = ([x, y, w, k], by) => [x - by, y - by, w + 2 * by, k + 2 * by];
const closing = () => S.items.find((i) => i.id === hover && !isCard(i));

// The drawing there, the last one drawn first. `close`: it is on its button.
function hit(p) {
  const over = closing();
  if (over && inside(grown(closeRect(over), 3), p)) return { id: over.id, close: true };
  const i = [...S.items].reverse().find((x) => solid(x) && (isCard(x) ? inside(cards.get(x.id).at, p) : [...solids(x), ...band(x)].some((r) => inside(r, p))));
  return i ? { id: i.id, card: isCard(i) } : null;
}

// The window is only there where something is drawn; the rest goes to the app under it.
let told = "";
function touchable() {
  const over = closing(), all = [];
  for (const i of S.items) if (solid(i)) all.push(...(isCard(i) ? [cards.get(i.id).at] : [...solids(i), ...band(i)]));
  if (over) all.push(grown(closeRect(over), 3));
  const list = all.map(([x, y, w, k]) => [Math.floor(x), Math.floor(y), Math.ceil(w), Math.ceil(k), 0]), now = JSON.stringify(list);
  if (now !== told) post("rects", { rects: list });
  told = now;
}

function point(at) {
  const found = at && hit(at), id = found && !found.card ? found.id : null;
  if (id === hover) return;
  hover = id;
  touchable();
  if (!drawing) drawing = requestAnimationFrame(paint);
}

function closeButton(c, [x, y, w]) {
  const look = getComputedStyle(document.documentElement), ink = look.getPropertyValue("--ink-rgb").trim(), r = w / 2;
  c.save();
  Object.assign(c, { shadowColor: "rgba(0,0,0,.3)", shadowBlur: 6, shadowOffsetY: 1, fillStyle: look.getPropertyValue("--card").trim() || "#fff" });
  c.beginPath(); c.arc(x + r, y + r, r, 0, 7); c.fill();
  c.restore();
  Object.assign(c, { strokeStyle: `rgba(${ink}, .15)`, lineWidth: 0.5 });
  c.stroke();
  c.beginPath(); c.moveTo(x + 5.5, y + 5.5); c.lineTo(x + 12.5, y + 12.5); c.moveTo(x + 12.5, y + 5.5); c.lineTo(x + 5.5, y + 12.5);
  Object.assign(c, { strokeStyle: `rgba(${ink}, .8)`, lineWidth: 1.6, lineCap: "round" });
  c.stroke();
}

// ---- notes and the answer

const target = (i) => (i.anchor ? (i.onElement ? i.rect : [...i.anchor, 0, 0]) : null);

// To the right of its target, else to the left, else under it; the answer without one in the corner by the pointer.
function placeCard(i, w, k) {
  const answer = i.shape === "answer", [sx, sy, sw, sh] = screenOf(i), side = answer ? 16 : 8, top = answer ? 40 : 8;
  const area = [sx + side, sy + top, sw - 2 * side, sh - top - side], right = area[0] + area[2], t = target(i);
  let at = [right - w, area[1]];
  if (t) {
    const r = answer ? t : i.anchor ? grown([...i.anchor, 0, 0], 1) : t;
    const places = [[r[0] + r[2] + 14, r[1]], [r[0] - 14 - w, r[1]], [r[0], r[1] + r[3] + 14]];
    at = places.find(([x, y]) => inside(area, [x, y]) && inside(area, [x + w, y])) || places[0];
  }
  return [Math.max(area[0], Math.min(right - w, at[0])), Math.max(area[1], Math.min(Math.max(area[1], area[1] + area[3] - k), at[1])), w, k];
}

// Where the line from `p` to the middle of `r` meets its edge.
function edgeOf([x, y, w, k], p) {
  const m = [x + w / 2, y + k / 2], d = [p[0] - m[0], p[1] - m[1]];
  const t = Math.min(1, d[0] ? w / 2 / Math.abs(d[0]) : Infinity, d[1] ? k / 2 / Math.abs(d[1]) : Infinity);
  return [m[0] + d[0] * t, m[1] + d[1] * t];
}

// A thin dashed line from a card to what it is about.
function connector(c, i, t) {
  const r = target(i), card = cards.get(i.id).at;
  if (!r) return;
  const from = edgeOf(card, [r[0] + r[2] / 2, r[1] + r[3] / 2]), to = edgeOf(grown(r, 4), from);
  if (Math.hypot(to[0] - from[0], to[1] - from[1]) <= 12) return;
  Object.assign(c, { globalAlpha: opacity(i, t) * 0.8, strokeStyle: colorOf(i), fillStyle: colorOf(i), lineWidth: 1.5, lineCap: "round" });
  c.setLineDash([4, 4]);
  c.beginPath(); c.moveTo(...from); c.lineTo(...to); c.stroke();
  c.setLineDash([]);
  c.beginPath(); c.arc(...to, 3, 0, 7); c.fill();
}

function callout(i) {
  const answer = i.shape === "answer", color = colorOf(i), name = SYMBOLS[i.icon] ? i.icon : "text.bubble.fill";
  const copy = h("button.cardkey", { title: T("Copy the answer"), "aria-label": T("Copy the answer") }, sym("doc.on.doc", 10, "bold"), T("Copy"));
  copy.onclick = (e) => { e.stopPropagation(); post("copy", { text: i.text.trim() }); copy.replaceChildren(sym("checkmark", 10, "bold"), T("Copied")); };
  const e = h("div.sheet.floating" + (answer ? ".answer" : ""), { role: answer ? "group" : "note", "aria-label": answer ? T("Colleo's answer") : T("Colleo note: {0}", i.text), style: { "--accent": color } },
    h("header", h("i.sign", sym(name, answer ? 12 : 11, "semibold")), h("span", "Colleo"),
      answer ? [copy, h("button.cardkey.only", { title: T("Dismiss the answer (Esc)"), "aria-label": T("Dismiss the answer (Esc)") }, sym("xmark", 10, "bold"))] : null),
    h("div.body", answer ? markdown(i.text) : i.text.split("\n").map((l) => h("div", l))));
  if (answer) e.onclick = () => post("drop", { id: i.id });
  root.append(e);
  return e;
}
function settle(i) {
  const e = cards.get(i.id);
  e.at = placeCard(i, e.offsetWidth, e.offsetHeight);
  Object.assign(e.style, { left: `${e.at[0]}px`, top: `${e.at[1]}px` });
}

function paint() {
  drawing = 0;
  const d = devicePixelRatio, c = layer.getContext("2d"), now = performance.now() / 1000;
  if (layer.width !== innerWidth * d || layer.height !== innerHeight * d) { layer.width = innerWidth * d; layer.height = innerHeight * d; }
  c.setTransform(d, 0, 0, d, 0, 0);
  c.clearRect(0, 0, innerWidth, innerHeight);
  let moving = false;
  for (const i of S.items) {
    const t = now - born.get(i.id);
    moving = moving || t < i.drawTime + 0.2 || i.left !== null;
    if (cards.has(i.id)) cards.get(i.id).style.opacity = opacity(i, t);
    else one(c, i, t);
  }
  for (const i of S.items) if (isCard(i)) connector(c, i, now - born.get(i.id));
  c.globalAlpha = 1;
  const over = closing();
  if (over) closeButton(c, closeRect(over));
  touchable();
  if (moving) drawing = requestAnimationFrame(paint);
}

const PAGES = {
  draw(s) {
    if (!layer) { root.className = "board"; layer = h("canvas"); layer.style.cssText = "width:100%;height:100%"; root.append(layer);
      document.addEventListener("mousemove", (e) => point([e.clientX, e.clientY]));
      document.documentElement.addEventListener("mouseleave", () => point(null));
      document.addEventListener("mousedown", (e) => {
        const found = hit([e.clientX, e.clientY]);
        if (!found) return;
        if (e.button === 2 || (e.button === 0 && e.ctrlKey)) post("draw_menu", { id: found.id });
        else if (e.button === 0 && !found.card) post("drop", { id: found.id });
      });
    }
    const now = performance.now() / 1000, ids = new Set(s.items.map((i) => i.id));
    for (const i of s.items) {
      if (!born.has(i.id)) born.set(i.id, now);
      if (isCard(i)) { if (!cards.has(i.id)) cards.set(i.id, callout(i)); settle(i); }
    }
    for (const [id, e] of cards) if (!ids.has(id)) { e.remove(); cards.delete(id); }
    for (const id of born.keys()) if (!ids.has(id)) born.delete(id);
    if (!ids.has(hover)) hover = null;
    if (!drawing) drawing = requestAnimationFrame(paint);
  },

  // Where Colleo acted (OverlayRootView).
  ripple() { root.replaceChildren(h("i.ripple")); },

  note(s) {
    if (s.project) return projectNote(s);
    const p = s.plan;
    if (!p) return root.replaceChildren();
    const counted = p.steps.filter((x) => x.status !== "skipped");
    const status = s.run.paused ? T("Paused") : { fixing: T("Finding another way"), waiting: T("Waiting for you"), done: T("All done"), stopped: T("Stopped") }[p.state] || T("{0} of {1}", counted.filter((x) => x.status === "done").length, counted.length);
    let from = 0;
    if (p.steps.length > 8) {
      const at = [p.steps.findIndex((x) => x.status === "active"), p.steps.findIndex((x) => x.status === "pending"), p.steps.length].find((n) => n >= 0);
      from = Math.min(Math.max(0, at - 2), p.steps.length - 8);
    }
    const shown = p.steps.slice(from, from + 8), after = p.steps.length - from - shown.length;
    const boxed = "M10 16Q48 7 86 12Q93 50 88 90Q50 97 8 92Q5 52 12 10";
    const pen = { done: "M24 48Q38 60 46 76Q66 22 110 -10", failed: "M26 28Q54 48 74 76M74 26Q46 54 24 76", skipped: "M26 54Q50 47 74 50", active: "M24 52Q50 47 74 51M54 31Q68 40 75 51Q67 62 53 72" };
    const over = ["done", "failed", "skipped"], busy = ["running", "fixing", "waiting"].includes(p.state);
    root.replaceChildren(h("div.note", { "data-hit": true, title: p.title, "aria-label": T("Plan progress: {0}, {1}", p.title, status) }, h("header", h("span.two", p.title), h("small", status)),
      from ? h("small", T("{0} earlier", from)) : null,
      shown.map((x) => h("div.job", h("div.item." + x.status, svg("0 0 100 100", 12, 12, [boxed, ...(pen[x.status] ? [pen[x.status]] : [])], 11.7), h("span.two" + (over.includes(x.status) ? ".gone" : x.status === "active" ? ".active" : ""), x.title), ["fix", "added"].includes(x.origin) ? h("small", `(${T(x.origin)})`) : null),
        x.status === "active" ? (x.details || []).slice(0, 6).map(jot) : null)),
      after > 0 ? h("small", T("{0} more", after)) : null, p.note && busy ? h("div.aside.two", p.note) : null));
    rects();
  },

  // A phone has the mouse and keyboard, with a way to end it (HandsPill.swift).
  hands(s) {
    root.replaceChildren(h("div.hands", { "data-hit": true, role: "status", onmousedown: (e) => { if (e.button === 0 && !e.target.closest("button")) post("drag"); } },
      sym(s.name === "iPad" ? "ipad" : "iphone", 14, "medium"),
      h("span", T("{0} controls this Mac", s.name)), btn("Stop", () => post("hands_stop"))));
    rects();
  },

  preview(s) {
    if (!surface) root.append((surface = new Surface(s.who ? desk : own, { who: s.who, drag: () => post("drag") })).el);
    surface.show(s);
    rects();
  },
};
const jot = (d) => h("div.sub", h("i", d.done ? "✓" : "–"), h("span.two" + (d.done ? ".gone" : ""), d.text));
// The project the team works on (ProjectNoteView).
function projectNote({ project: p, others, people }) {
  const rows = 7, of = (id) => people.find((x) => x.id === id) || {}, name = (id) => of(id).name || "Colleo";
  const at = p.steps.findIndex((x) => x.status !== "done");
  const from = p.steps.length > rows ? Math.min(Math.max(0, (at < 0 ? p.steps.length : at) - 1), p.steps.length - rows) : 0;
  const after = p.steps.length - from - rows, done = p.steps.filter((x) => x.status === "done").length;
  root.replaceChildren(h("div.note.wide", { "data-hit": true }, h("header", h("span.two", p.title), h("small", p.state === "paused" ? T("Paused") : p.state === "ready" ? T("All done") : T("{0} of {1}", done, p.steps.length))),
    from ? h("small", T("{0} done before", from)) : null,
    p.steps.slice(from, from + rows).map((x) => h("div.job", h("div.item", orb(of(x.who).color, 17, "calm", { still: true }), h("span.two" + (x.status === "done" ? ".gone" : x.status === "working" ? ".active" : ""), x.title)),
      x.status === "working" ? (x.details || []).slice(0, 6).map(jot) : null)),
    after > 0 ? h("small", T("{0} more", after)) : null,
    p.asks.slice(0, 2).map((a) => h("div.urgent.two", T("{0} asks: {1}", name(a.who), a.prompt))),
    others.map((o) => h("div.other", h("span", o.title), h("small" + (o.asks.length ? ".urgent" : ""), o.asks.length ? T("needs you") : `${Math.round(o.progress * 100)}%`))),
    p.state === "ready" ? h("div.urgent", T("Your turn: look, then merge")) : null));
  rects();
}
let surface;
const own = (what, more) => ({ size: () => post("preview_size"), take: () => post("preview_take"), hide: () => post("preview_hide"), steer: () => post("preview_nudge", more), nudge: () => post("ask", more), pause: () => post("pause"), resume: () => post("resume") })[what]();
const desk = (what, more) => ({ size: () => post("desk_size"), steer: () => post("preview_nudge", more), nudge: () => post("team", { action: "say", text: more.text, to: [S.who] }) }[what] || (() => post("desk", { who: S.who, what: what === "resume" ? "pause" : what })))();
if (["note", "preview", "hands"].includes(PAGE)) watchRects(root);
render = (s) => PAGES[PAGE](s);
