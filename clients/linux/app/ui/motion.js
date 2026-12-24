"use strict";
// Moves shared things between the dashboard's screens (TeamMotion.swift). Each
// screen lays out its own elements; one with data-go="id" is drawn where that
// thing was before and springs to its place. A new place keeps the speed, so any
// move can be interrupted. Nothing runs while nothing moves.

const FEELS = {
  calm: { damping: 1, response: 0.4, hop: 10, stretch: 0, gap: 0.012 },
  lively: { damping: 0.8, response: 0.44, hop: 40, stretch: 0.00016, gap: 0.03 },
  showy: { damping: 0.62, response: 0.56, hop: 84, stretch: 0.00032, gap: 0.055 },
};
const HOP_S = 0.5, LAND_S = 0.22;
const far = (v, points, part) => Math.max(Math.abs(v[0]), Math.abs(v[1]), Math.abs(v[2])) > points || Math.abs(v[3]) > part;
const lack = (a, b) => a.map((x, i) => x - b[i]);

const motion = {
  feel: FEELS.showy,
  bodies: new Map(), // id -> {at, speed, goal, waiting, page, hops}; values are x, y, size, opacity
  flights: [], fills: new Map(), cheers: new Map(), gazes: new Map(),
  now: 0, page: "", before: "", entered: -1, resizing: 0, held: null, pointer: null, looking: false, frame: 0, last: 0,
  drawn: () => {}, // the page draws its lines and flights after every step
  still: () => matchMedia("(prefers-reduced-motion: reduce)").matches,

  // ---- places

  enter(page, scrolled = 0) { // another screen shows; `scrolled`: how far the old one was scrolled down
    if (page === this.page) return;
    this.before = this.page;
    this.page = page;
    this.entered = this.now;
    this.held = null;
    for (const b of this.bodies.values()) { b.at[1] -= scrolled; b.goal[1] -= scrolled; }
  },

  place(id, values, { order = 0, delay = 0, from = null } = {}) {
    const old = this.bodies.get(id), still = this.still();
    if (!old || (old.page !== this.page && old.page !== this.before)) {
      const b = { at: [...values], speed: [0, 0, 0, 0], goal: values, waiting: null, page: this.page, hops: [] };
      const giver = from ? this.bodies.get(from) : null;
      if (!still && giver) { // out of a colleague's hands
        b.at = [giver.at[0], giver.at[1], values[2] * 0.12, 0];
        b.speed[1] = -this.feel.hop * 9;
      } else if (!still && from !== null && this.now - this.entered < 0.25) { // nobody there to hand it over: it slides in
        b.at = [values[0] + 40, values[1], values[2], 0];
        b.goal = [...b.at];
        b.waiting = { time: this.now + order * this.feel.gap + delay, goal: values };
      }
      this.bodies.set(id, b);
      return;
    }
    old.page = this.page;
    const wait = this.now - this.entered < 0.25 ? order * this.feel.gap + delay : 0;
    if (still || performance.now() < this.resizing) Object.assign(old, { at: [...values], goal: values, speed: [0, 0, 0, 0], waiting: null });
    else if (old.waiting) old.waiting.goal = values;
    else if (wait > 0 && far(lack(values, old.goal), 0.2, 0.002)) old.waiting = { time: this.now + wait, goal: values };
    else old.goal = values;
  },
  resized() { this.resizing = performance.now() + 200; },

  // ---- moments

  hop(id, delay = 0, scale = 1) {
    const b = this.bodies.get(id);
    if (this.still() || !b) return;
    b.hops.push({ start: this.now + delay, height: this.feel.hop * scale });
    this.wake();
  },
  fly(text, quiet, rect, to) { // the chosen answer flies to the one who asked
    if (this.still() || !this.bodies.has(to)) return;
    const id = "flight:" + text + this.now, at = [rect[0], rect[1], 1, 1];
    this.bodies.set(id, { at, speed: [0, 0, 0, 0], goal: [...at], waiting: null, page: this.page, hops: [] });
    this.flights.push({ id, text, quiet, to, end: this.now + 0.42 });
    this.hop(to, 0.3, 0.6);
  },
  celebrate(project, people) {
    if (this.still()) return;
    this.cheers.set(project, 0);
    people.forEach((who, i) => { this.hop(`orb:${project}:${who}`, 0.25 + i * 0.1); this.hop(`orb:${project}:${who}`, 1 + i * 0.1, 0.55); });
    this.wake();
  },
  green(p) { return ["ready", "merged"].includes(p.state) ? this.cheers.get(p.project_id) ?? p.steps.length : 0; },
  fill(id, goal) {
    const f = this.fills.get(id);
    if (!f || this.still()) this.fills.set(id, { at: goal, goal }); else f.goal = goal;
  },
  filled(id) { return this.fills.get(id)?.at ?? 0; },

  // ---- the pointer

  grab(id) { const b = this.bodies.get(id); if (b) { this.held = id; b.waiting = null; } },
  drag(id, x, y) { const b = this.bodies.get(id); if (this.held !== id || !b) return; b.at[0] = x; b.at[1] = y; b.speed = [0, 0, 0, 0]; this.wake(); },
  release(id, vx, vy) {
    if (this.held !== id) return;
    this.held = null;
    const b = this.bodies.get(id);
    if (this.still()) b.at = [...b.goal]; else { b.speed[0] = vx; b.speed[1] = vy; }
    this.wake();
  },

  // ---- drawing

  look(id) { // how it is drawn right now, compared with its own place
    const b = this.bodies.get(id);
    if (!b || this.still() || performance.now() < this.resizing) return null;
    const l = { x: b.at[0], y: b.at[1], size: b.at[2], opacity: Math.min(1, Math.max(0, b.at[3])), lift: 0, angle: 0, stretch: 0, squash: 0 };
    const face = id.startsWith("orb:"); // only faces are soft
    for (const h of b.hops) {
      const t = this.now - h.start;
      if (t > 0 && t < HOP_S) l.lift += Math.sin((Math.PI * t) / HOP_S) * h.height;
      else if (t >= HOP_S && this.feel.stretch > 0 && face) l.squash = Math.max(0, Math.sin((Math.PI * (t - HOP_S)) / LAND_S)) * 0.16;
    }
    const v = Math.hypot(b.speed[0], b.speed[1]), k = Math.min(v * this.feel.stretch, 0.28);
    if (face && k > 0.01) { l.stretch = k; l.angle = Math.atan2(b.speed[1], b.speed[0]); }
    return l;
  },
  at(id) { const b = this.bodies.get(id); return b ? [b.at[0], b.at[1]] : null; },

  // ---- the clock

  busy() {
    if (this.flights.length || this.cheers.size || this.looking) return true;
    for (const b of this.bodies.values()) if (moves(b)) return true;
    for (const f of this.fills.values()) if (Math.abs(f.goal - f.at) > 0.002) return true;
    return false;
  },
  wake() {
    if (this.frame) return;
    this.last = 0;
    this.frame = requestAnimationFrame((t) => this.tick(t));
  },
  tick(t) {
    const dt = this.last ? (t - this.last) / 1000 : 1 / 60;
    this.last = t;
    this.advance(Math.min(Math.max(dt, 0), 0.05));
    this.frame = this.busy() ? requestAnimationFrame((n) => this.tick(n)) : 0;
    if (!this.frame) this.settle();
    this.drawn();
  },
  settle() {
    for (const [id, b] of this.bodies) if (id !== this.held) { b.goal = b.waiting?.goal ?? b.goal; b.at = [...b.goal]; b.speed = [0, 0, 0, 0]; b.waiting = null; }
  },
  advance(dt) {
    const n = Math.max(1, Math.ceil(dt / 0.004)), step = dt / n, w = (2 * Math.PI) / this.feel.response, c = (2 * Math.PI) / 0.24;
    const pull = [w * w, w * w, w * w, c * c];
    // Faces bounce as much as the user likes; what one reads settles sooner.
    const brake = (damping) => { const d = 2 * damping * w; return [d, d, d, 2 * c]; };
    const soft = brake(this.feel.damping), firm = brake(Math.max(this.feel.damping, 0.8));
    for (const f of this.flights) { const t = this.bodies.get(f.to); if (t) this.bodies.get(f.id).goal = [t.at[0], t.at[1], 0.3, this.now > f.end - 0.12 ? 0 : 1]; }
    for (const [id, b] of this.bodies) {
      if (id === this.held || !moves(b)) continue;
      const stop = id.startsWith("orb:") ? soft : firm;
      for (let i = 0; i < n; i++) {
        if (b.waiting && this.now + i * step >= b.waiting.time) { b.goal = b.waiting.goal; b.waiting = null; }
        for (let a = 0; a < 4; a++) {
          b.speed[a] += (pull[a] * (b.goal[a] - b.at[a]) - stop[a] * b.speed[a]) * step;
          b.at[a] += b.speed[a] * step;
        }
      }
      b.hops = b.hops.filter((h) => this.now + dt <= h.start + HOP_S + LAND_S);
    }
    this.now += dt;
    for (const f of this.flights) if (this.now > f.end) this.bodies.delete(f.id);
    this.flights = this.flights.filter((f) => this.now <= f.end);
    for (const f of this.fills.values()) f.at = Math.abs(f.goal - f.at) < 0.002 ? f.goal : f.at + (f.goal - f.at) * (1 - Math.exp(-7 * dt));
    for (const [p, v] of this.cheers) if (v > 40) this.cheers.delete(p); else this.cheers.set(p, v + dt * 5);
    this.watch(dt);
  },
  watch(dt) { // eyes go where their owner goes, else to a pointer that is near
    this.looking = false;
    for (const [id, b] of this.bodies) {
      if (!id.startsWith("orb:") || b.page !== this.page) continue;
      let to = [0, 0];
      const v = Math.hypot(b.speed[0], b.speed[1]);
      if (v > 60) to = [b.speed[0] / v, b.speed[1] / v];
      else if (this.pointer && !this.still()) {
        const dx = this.pointer[0] - b.at[0], dy = this.pointer[1] - b.at[1], away = Math.max(Math.hypot(dx, dy), 1), near = Math.min(1, Math.max(0, 1 - away / 480) * 1.6);
        to = [(dx / away) * near, (dy / away) * near];
      }
      const g = this.gazes.get(id) || [0, 0], k = Math.min(1, dt * 12);
      if (Math.hypot(to[0] - g[0], to[1] - g[1]) > 0.02) this.looking = true;
      this.gazes.set(id, [g[0] + (to[0] - g[0]) * k, g[1] + (to[1] - g[1]) * k]);
    }
  },
};
const moves = (b) => !!b.waiting || b.hops.length > 0 || far(lack(b.goal, b.at), 0.2, 0.002) || far(b.speed, 3, 0.02);

// ---- in the page: `space` is the content the places are measured in

const goes = (space) => [...space.querySelectorAll("[data-go]")];
function measure(space) {
  const all = goes(space);
  for (const e of all) e.style.transform = "none";
  const o = space.getBoundingClientRect();
  for (const e of all) {
    const r = e.getBoundingClientRect(), corner = e.dataset.corner !== undefined;
    e._rest = [r.left - o.left + (corner ? 0 : r.width / 2), r.top - o.top + (corner ? 0 : r.height / 2), Number(e.dataset.size) || r.width, r.height];
    motion.place(e.dataset.go, [e._rest[0], e._rest[1], e._rest[2], 1], { order: Number(e.dataset.order) || 0, delay: Number(e.dataset.delay) || 0, from: e.dataset.from ?? null });
  }
  motion.wake();
  draw(space);
}
function draw(space) {
  for (const e of goes(space)) {
    const l = motion.look(e.dataset.go), own = e._rest;
    if (!own) continue;
    if (!l) { e.style.transform = ""; e.style.opacity = ""; continue; }
    const s = l.size / Math.max(own[2], 0.01), turn = l.stretch ? ` rotate(${l.angle}rad) scale(${1 + l.stretch}, ${1 - l.stretch * 0.7}) rotate(${-l.angle}rad)` : "";
    const down = (own[3] / 2) * s * l.squash;
    e.style.transformOrigin = e.dataset.corner !== undefined ? "0 0" : "50% 50%";
    const x = l.x - own[0], y = l.y - own[1] - l.lift + down;
    const plain = Math.abs(x) < 0.05 && Math.abs(y) < 0.05 && Math.abs(s - 1) < 0.001 && !turn && !l.squash;
    e.style.transform = plain ? "" : `translate(${x}px, ${y}px)${turn} scale(${s * (1 + l.squash)}, ${s * (1 - l.squash)})`;
    e.style.opacity = l.opacity > 0.998 ? "" : l.opacity;
    if (e.dataset.go.startsWith("orb:")) { const g = motion.gazes.get(e.dataset.go) || [0, 0]; e.style.setProperty("--gx", g[0].toFixed(3)); e.style.setProperty("--gy", g[1].toFixed(3)); }
  }
}
