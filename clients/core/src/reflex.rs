//! One `react` line: watch small boxes of the screen and act the moment a
//! check holds, with no model call. Same grammar as `reflex.py`, which says
//! what each check and action means; same decisions as the Mac app's Reflex.swift.

use std::collections::{HashSet, VecDeque};

pub type Rgb = [u8; 3];

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Box4 {
    pub x: i64,
    pub y: i64,
    pub w: i64,
    pub h: i64,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Side {
    Right,
    Left,
    Top,
    Bottom,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Check {
    Object,
    Clear,
    Color(Rgb),
    Arrives { ms: u64, from: Side },
    Line { color: Rgb, below: bool, at: i64 },
    Gap { color: Rgb, below: bool, wall: Rgb },
    Still { ms: u64 },
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Action {
    Stop,
    Press(String),
    Hold(String, u64),
    Click(i64, i64),
    ClickIt,
    Steer { body: Rgb, goal: Rgb, step: usize },
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Rule {
    pub check: Check,
    pub area: Box4,
    pub action: Action,
    pub every: u64,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Reflex {
    pub seconds: u64,
    pub rules: Vec<Rule>,
}

// ---- the line

struct Words<'a> {
    w: Vec<&'a str>,
    i: usize,
}

impl<'a> Words<'a> {
    fn peek(&self) -> &'a str {
        self.w.get(self.i).copied().unwrap_or("")
    }
    fn next(&mut self, what: &str) -> Result<&'a str, String> {
        let t = self.w.get(self.i).ok_or_else(|| format!("react is missing {what}"))?;
        self.i += 1;
        Ok(t)
    }
    fn take(&mut self, word: &str) -> bool {
        let there = self.peek() == word;
        self.i += there as usize;
        there
    }
    fn number(&mut self, what: &str, lo: i64, hi: i64) -> Result<i64, String> {
        let t = self.next(what)?;
        let t = t.strip_suffix("ms").unwrap_or(t);
        let digits = t.strip_prefix('-').unwrap_or(t);
        (!digits.is_empty() && digits.bytes().all(|b| b.is_ascii_digit()))
            .then(|| t.parse().ok())
            .flatten()
            .filter(|n| (lo..=hi).contains(n))
            .ok_or_else(|| format!("react needs {what} from {lo} to {hi}, not {t}"))
    }
    fn color(&mut self) -> Result<Rgb, String> {
        let t = self.next("a colour")?;
        color(t).ok_or_else(|| format!("react colours are #RRGGBB, not {t}"))
    }
    fn area(&mut self) -> Result<Box4, String> {
        let b = Box4 {
            x: self.number("X", 0, 100_000)?,
            y: self.number("Y", 0, 100_000)?,
            w: self.number("W", 4, 100_000)?,
            h: self.number("H", 4, 100_000)?,
        };
        if b.w * b.h > 4_000_000 {
            return Err("a react box is too large".into());
        }
        Ok(b)
    }
    fn key(&mut self) -> Result<String, String> {
        let k = self.next("a key")?;
        let k = k.strip_prefix("arrow").unwrap_or(k).trim_matches(['_', '-']);
        let single = k.len() == 1 && k.bytes().all(|b| b.is_ascii_alphanumeric());
        if single || matches!(k, "up" | "down" | "left" | "right" | "space") {
            Ok(k.into())
        } else {
            Err(format!("react only presses arrows, space, letters and digits, not {k}"))
        }
    }
    fn check(&mut self) -> Result<(Check, Box4), String> {
        let word = self.next("a check")?;
        let check = match word {
            "object" => Check::Object,
            "clear" => Check::Clear,
            "color" | "colour" => Check::Color(self.color()?),
            "still" => Check::Still {
                ms: self.number("MS", 200, 10_000)? as u64,
            },
            "arrives" => {
                let ms = self.number("MS", 10, 2000)? as u64;
                let area = self.area()?;
                let mut from = Side::Right;
                if self.take("from") {
                    from = match self.next("a side")? {
                        "right" => Side::Right,
                        "left" => Side::Left,
                        "top" => Side::Top,
                        "bottom" => Side::Bottom,
                        _ => return Err("react arrives from right, left, top, bottom".into()),
                    };
                }
                return Ok((Check::Arrives { ms, from }, area));
            }
            _ => {
                let color = color(word).ok_or_else(|| format!("react does not know the check '{word}'"))?;
                let below = match self.next("below or above")? {
                    "below" => true,
                    "above" => false,
                    _ => return Err("react compares a colour with below or above".into()),
                };
                if self.take("gap") {
                    let wall = self.color()?;
                    Check::Gap { color, below, wall }
                } else {
                    let at = self.number("a screen line", 0, 100_000)?;
                    Check::Line { color, below, at }
                }
            }
        };
        Ok((check, self.area()?))
    }
    fn action(&mut self) -> Result<Action, String> {
        self.take("then");
        Ok(match self.next("an action")? {
            "press" => Action::Press(self.key()?),
            "hold" => {
                let k = self.key()?;
                Action::Hold(k, self.number("MS", 20, 3000)? as u64)
            }
            "click" if self.take("it") => Action::ClickIt,
            "click" => Action::Click(self.number("X", 0, 100_000)?, self.number("Y", 0, 100_000)?),
            "steer" => {
                let body = self.color()?;
                if !self.take("to") {
                    return Err("react steers one colour to another: steer #BODY to #GOAL step N".into());
                }
                let goal = self.color()?;
                if !self.take("step") {
                    return Err("react steer needs step N (the cell size in px)".into());
                }
                let step = self.number("the cell size", 4, 200)? as usize;
                Action::Steer { body, goal, step }
            }
            word => return Err(format!("react does not know the action '{word}'")),
        })
    }
}

fn color(t: &str) -> Option<Rgb> {
    let hex = t.strip_prefix('#')?;
    if hex.len() != 6 || !hex.bytes().all(|b| b.is_ascii_hexdigit()) {
        return None;
    }
    let v = u32::from_str_radix(hex, 16).ok()?;
    Some([(v >> 16) as u8, (v >> 8) as u8, v as u8])
}

impl Reflex {
    pub fn parse(rest: &str) -> Result<Reflex, String> {
        let text = rest.trim().to_lowercase().replace(',', " ");
        let (head, tail) = text.split_once(char::is_whitespace).unwrap_or((&text, ""));
        let head = head.strip_suffix('s').unwrap_or(head);
        let seconds = head
            .parse::<u64>()
            .ok()
            .filter(|n| (1..=60).contains(n) && head.bytes().all(|b| b.is_ascii_digit()))
            .ok_or("react starts with how long it runs, 1s to 60s")?;
        let mut rules = Vec::new();
        for part in tail.split(';').filter(|p| !p.trim().is_empty()) {
            let mut t = Words {
                w: part.split_whitespace().collect(),
                i: 0,
            };
            let stop = t.take("stop");
            if !t.take("when") {
                return Err("each react rule starts with when, or stop when".into());
            }
            let (check, area) = t.check()?;
            let (mut action, mut every) = (Action::Stop, 120);
            if !stop {
                action = t.action()?;
                if t.take("every") {
                    every = t.number("MS", 16, 10_000)? as u64;
                }
            }
            if !t.peek().is_empty() {
                return Err(format!("react did not expect '{}'", t.peek()));
            }
            rules.push(Rule {
                check,
                area,
                action,
                every,
            });
        }
        if !(1..=8).contains(&rules.len()) {
            return Err("react takes 1 to 8 rules".into());
        }
        if rules.iter().all(|r| r.action == Action::Stop) {
            return Err("react needs a rule that does something".into());
        }
        Ok(Reflex { seconds, rules })
    }

    /// The smallest box around everything the rules watch.
    pub fn area(&self) -> Box4 {
        let of = |f: fn(&Box4) -> i64| self.rules.iter().map(move |r| f(&r.area));
        let (x, y) = (of(|b| b.x).min().unwrap_or(0), of(|b| b.y).min().unwrap_or(0));
        Box4 {
            x,
            y,
            w: of(|b| b.x + b.w).max().unwrap_or(0) - x,
            h: of(|b| b.y + b.h).max().unwrap_or(0) - y,
        }
    }

    /// Every point that must be on the screenshot.
    pub fn fits(&self, [w, h]: [u32; 2]) -> bool {
        let inside = |x: i64, y: i64| x >= 0 && y >= 0 && x < w as i64 && y < h as i64;
        self.rules.iter().all(|r| {
            let b = r.area;
            inside(b.x, b.y)
                && inside(b.x + b.w - 1, b.y + b.h - 1)
                && match r.action {
                    Action::Click(x, y) => inside(x, y),
                    _ => true,
                }
        })
    }
}

// ---- the picture

/// RGB pixels of the watched area. Coordinates are screenshot pixels:
/// (`x0`, `y0`) is the place of the first pixel on the screenshot.
#[derive(Debug, Clone)]
pub struct Picture {
    pub rgb: Vec<u8>,
    pub width: usize,
    pub height: usize,
    pub x0: i64,
    pub y0: i64,
}

/// A part of the picture, in its own coordinates; the ends are not in it.
#[derive(Clone, Copy)]
struct Part {
    x1: usize,
    x2: usize,
    y1: usize,
    y2: usize,
}

impl Part {
    fn w(&self) -> usize {
        self.x2 - self.x1
    }
    fn h(&self) -> usize {
        self.y2 - self.y1
    }
    fn size(&self) -> usize {
        self.w() * self.h()
    }
    /// One in this many pixels each way, to look at about `n`.
    fn step(&self, n: f64) -> usize {
        ((self.size() as f64 / n).sqrt() as usize).max(1)
    }
}

/// Pixels that match: how many, their middle and their extent.
#[derive(Default)]
struct Blob {
    count: usize,
    cx: f64,
    cy: f64,
    x1: usize,
    x2: usize,
    y1: usize,
    y2: usize,
}

const FOREIGN: u8 = 36;
const SAME: u8 = 40;

fn near(p: &[u8], c: Rgb, tolerance: u8) -> bool {
    p[0].abs_diff(c[0]) <= tolerance && p[1].abs_diff(c[1]) <= tolerance && p[2].abs_diff(c[2]) <= tolerance
}

impl Picture {
    fn at(&self, x: usize, y: usize) -> &[u8] {
        let i = (y * self.width + x) * 3;
        &self.rgb[i..i + 3]
    }

    fn part(&self, b: Box4) -> Option<Part> {
        let clip = |v: i64, max: usize| v.clamp(0, max as i64) as usize;
        let p = Part {
            x1: clip(b.x - self.x0, self.width),
            x2: clip(b.x - self.x0 + b.w, self.width),
            y1: clip(b.y - self.y0, self.height),
            y2: clip(b.y - self.y0 + b.h, self.height),
        };
        (p.x1 < p.x2 && p.y1 < p.y2 && self.rgb.len() >= self.width * self.height * 3).then_some(p)
    }

    /// The part's most common colour.
    fn background(&self, p: Part) -> Rgb {
        let step = p.step(5000.0);
        let bin = |c: &[u8]| (c[0] as usize >> 4) << 8 | (c[1] as usize >> 4) << 4 | c[2] as usize >> 4;
        let all = || {
            (p.y1..p.y2)
                .step_by(step)
                .flat_map(move |y| (p.x1..p.x2).step_by(step).map(move |x| self.at(x, y)))
        };
        let mut bins = vec![0u32; 4096];
        let mut best = 0;
        for c in all() {
            let k = bin(c);
            bins[k] += 1;
            if bins[k] > bins[best] {
                best = k;
            }
        }
        // The mean of the winning bin, so a colour near a bin's edge is not off by half a bin.
        let mut sum = [0u32; 3];
        let mut n = 0;
        for c in all().filter(|c| bin(c) == best) {
            for (s, v) in sum.iter_mut().zip(c) {
                *s += *v as u32;
            }
            n += 1;
        }
        sum.map(|s| s.checked_div(n).unwrap_or(0) as u8)
    }

    fn blob(&self, p: Part, color: Rgb, inverted: bool, tolerance: u8) -> Blob {
        let mut b = Blob {
            x1: usize::MAX,
            y1: usize::MAX,
            ..Blob::default()
        };
        let (mut sx, mut sy) = (0u64, 0u64);
        // Every column, but in a large box not every row: a look stays quick
        // whatever the box, and a front moving sideways keeps its exact place.
        let step = (p.size() / 30_000).max(1);
        for y in (p.y1..p.y2).step_by(step) {
            for x in p.x1..p.x2 {
                if near(self.at(x, y), color, tolerance) != inverted {
                    b.count += 1;
                    sx += x as u64;
                    sy += y as u64;
                    b.x1 = b.x1.min(x);
                    b.x2 = b.x2.max(x);
                    b.y1 = b.y1.min(y);
                    b.y2 = y;
                }
            }
        }
        if b.count > 0 {
            b.cx = sx as f64 / b.count as f64;
            b.cy = sy as f64 / b.count as f64;
            b.count *= step;
        }
        b
    }

    /// The middle of the opening in the nearest wall whose far edge is not
    /// behind `after` yet.
    fn gap(&self, p: Part, wall: Rgb, after: usize) -> Option<f64> {
        let is_wall = |x: usize, y: usize| near(self.at(x, y), wall, SAME);
        let rows: Vec<usize> = (p.y1..p.y2).step_by((p.h() / 60).max(2)).collect();
        // At least an eighth of the box is wall there.
        let column = |x: usize| rows.iter().filter(|y| is_wall(x, **y)).count() * 8 >= rows.len();
        let first = (p.x1.max(after)..p.x2).find(|x| column(*x))?;
        let last = (first..p.x2).take_while(|x| column(*x)).last()?;
        let mid = (first + last) / 2;
        let mut best: Option<(usize, usize)> = None;
        let mut open = None;
        for y in p.y1..=p.y2 {
            if y == p.y2 || is_wall(mid, y) {
                if let Some(o) = open.take()
                    && best.is_none_or(|(a, b)| y - o > b - a)
                {
                    best = Some((o, y));
                }
            } else if open.is_none() {
                open = Some(y);
            }
        }
        best.map(|(a, b)| (a + b) as f64 / 2.0)
    }
}

// ---- deciding

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Act {
    Press(String),
    Hold(String, u64),
    Click(i64, i64),
    Stop,
}

struct State {
    fired: f64,
    // still
    reference: Vec<u8>,
    changed: Option<f64>,
    /// arrives: where the leading edge was
    edges: VecDeque<(f64, f64)>,
    // steer
    body: HashSet<usize>,
    head: Option<usize>,
    heading: Option<usize>,
    asked: Option<(usize, f64)>,
}

/// Decides, picture by picture, what a `react` line does. Pure: no screen, no
/// input, the caller says what time it is.
pub struct Player {
    pub spec: Reflex,
    state: Vec<State>,
}

impl Player {
    pub fn new(spec: Reflex) -> Player {
        let state = spec
            .rules
            .iter()
            .map(|_| State {
                fired: f64::NEG_INFINITY,
                reference: Vec::new(),
                changed: None,
                edges: VecDeque::new(),
                body: HashSet::new(),
                head: None,
                heading: None,
                asked: None,
            })
            .collect();
        Player { spec, state }
    }

    /// `at`: when the pixels were on screen, seconds. `now`: when an action
    /// taken now reaches the game.
    pub fn step(&mut self, image: &Picture, at: f64, now: f64) -> Vec<(usize, Act)> {
        let mut acts = Vec::new();
        for i in 0..self.spec.rules.len() {
            let rule = &self.spec.rules[i];
            let Some(act) = decide(&mut self.state[i], rule, image, at, now) else {
                continue;
            };
            if act == Act::Stop {
                return vec![(i, Act::Stop)];
            }
            if now - self.state[i].fired < rule.every as f64 / 1000.0 {
                continue;
            }
            self.state[i].fired = now;
            acts.push((i, act));
        }
        acts
    }
}

fn decide(state: &mut State, rule: &Rule, image: &Picture, at: f64, now: f64) -> Option<Act> {
    let p = image.part(rule.area)?;
    let mut middle = None;
    let hit = match rule.check {
        Check::Object | Check::Clear => {
            let blob = image.blob(p, image.background(p), true, FOREIGN);
            let there = blob.count >= (p.size() / 250).max(6);
            middle = there.then_some((blob.cx, blob.cy));
            there == (rule.check == Check::Object)
        }
        Check::Color(c) => {
            let blob = image.blob(p, c, false, SAME);
            let hit = blob.count >= (p.size() / 2000).max(4);
            middle = hit.then_some((blob.cx, blob.cy));
            hit
        }
        Check::Arrives { ms, from } => {
            let blob = image.blob(p, image.background(p), true, FOREIGN);
            if blob.count < (p.size() / 500).max(6) {
                state.edges.clear();
                return None;
            }
            middle = Some((blob.cx, blob.cy));
            // How far the front of the nearest thing is from the player's side.
            let d = match from {
                Side::Right => blob.x1 - p.x1,
                Side::Left => p.x2 - 1 - blob.x2,
                Side::Bottom => blob.y1 - p.y1,
                Side::Top => p.y2 - 1 - blob.y2,
            };
            arrives(state, d as f64, at, now, ms as f64 / 1000.0)
        }
        Check::Line { color, below, at: line } => {
            let blob = image.blob(p, color, false, SAME);
            if blob.count < 4 {
                return None;
            }
            middle = Some((blob.cx, blob.cy));
            let cy = blob.cy + image.y0 as f64;
            if below { cy > line as f64 } else { cy < line as f64 }
        }
        Check::Gap { color, below, wall } => {
            let blob = image.blob(p, color, false, SAME);
            if blob.count < 4 {
                return None;
            }
            middle = Some((blob.cx, blob.cy));
            // No wall in sight: keep to the middle of the box.
            let target = image.gap(p, wall, blob.x1).unwrap_or((p.y1 + p.y2) as f64 / 2.0);
            if below { blob.cy > target } else { blob.cy < target }
        }
        Check::Still { ms } => still(state, image, p, at, ms as f64 / 1000.0),
    };
    if !hit {
        return None;
    }
    match &rule.action {
        Action::Stop => Some(Act::Stop),
        Action::Press(k) => Some(Act::Press(k.clone())),
        Action::Hold(k, ms) => Some(Act::Hold(k.clone(), *ms)),
        Action::Click(x, y) => Some(Act::Click(*x, *y)),
        Action::ClickIt => middle.map(|(x, y)| Act::Click(x.round() as i64 + image.x0, y.round() as i64 + image.y0)),
        Action::Steer { body, goal, step } => {
            steer(state, image, p, *body, *goal, *step, at).map(|way| Act::Press(WAYS[way].into()))
        }
    }
}

/// The front moves towards 0; a jump back means the next thing.
fn arrives(state: &mut State, d: f64, at: f64, now: f64, within: f64) -> bool {
    let e = &mut state.edges;
    if e.back().is_some_and(|last| d > last.1 + 3.0) {
        e.clear();
    }
    if e.back().is_none_or(|last| at > last.0) {
        e.push_back((at, d));
    }
    e.retain(|(t, _)| at - t <= 0.2);
    let (Some(first), Some(last)) = (e.front(), e.back()) else {
        return false;
    };
    if d <= 0.0 || last.0 - first.0 < 0.012 || first.1 - last.1 < 2.0 {
        return false;
    }
    let speed = (first.1 - last.1) / (last.0 - first.0);
    last.1 / speed - (now - last.0).max(0.0) <= within
}

fn still(state: &mut State, image: &Picture, p: Part, at: f64, wait: f64) -> bool {
    let step = p.step(10_000.0);
    let grey = |c: &[u8]| ((c[0] as u32 + 2 * c[1] as u32 + c[2] as u32) / 4) as u8;
    let sample: Vec<u8> = (p.y1..p.y2)
        .step_by(step)
        .flat_map(|y| (p.x1..p.x2).step_by(step).map(move |x| grey(image.at(x, y))))
        .collect();
    let old = &state.reference;
    let moved = old.len() != sample.len()
        || sample.iter().zip(old).filter(|(a, b)| a.abs_diff(**b) > 24).count() > (sample.len() / 2000).max(1);
    if moved {
        state.reference = sample;
        state.changed = Some(at);
    }
    at - state.changed.unwrap_or(at) >= wait
}

// ---- steering on a grid

const WAYS: [&str; 4] = ["up", "right", "down", "left"];

fn steer(state: &mut State, image: &Picture, p: Part, body: Rgb, goal: Rgb, step: usize, at: f64) -> Option<usize> {
    let (cols, rows) = (p.w() / step, p.h() / step);
    if cols < 2 || rows < 2 {
        return None;
    }
    let back = image.background(p);
    let mut blocked = vec![false; cols * rows];
    let mut cells = HashSet::new();
    let mut goals = Vec::new();
    let (inset, every) = (step / 5, (step / 6).max(1));
    for r in 0..rows {
        for c in 0..cols {
            let (mut b, mut g, mut bg, mut n) = (0, 0, 0, 0);
            for y in (p.y1 + r * step + inset..p.y1 + (r + 1) * step - inset).step_by(every) {
                for x in (p.x1 + c * step + inset..p.x1 + (c + 1) * step - inset).step_by(every) {
                    let px = image.at(x, y);
                    n += 1;
                    if near(px, goal, SAME) {
                        g += 1;
                    } else if near(px, body, SAME) {
                        b += 1;
                    } else if near(px, back, FOREIGN) {
                        bg += 1;
                    }
                }
            }
            let cell = r * cols + c;
            if g * 3 >= n {
                goals.push(cell);
            } else if b * 2 >= n {
                cells.insert(cell);
                blocked[cell] = true;
            } else if bg * 2 < n {
                blocked[cell] = true;
            }
        }
    }
    let mut new: Vec<usize> = cells.difference(&state.body).copied().collect();
    new.sort_unstable();
    let mut head = state.head.filter(|h| cells.contains(h));
    if !state.body.is_empty()
        && let Some(lowest) = new.first()
    {
        // The head is the new cell next to the old head (or the only new one).
        let next = head
            .and_then(|h| new.iter().find(|n| beside(**n, h, cols).is_some()))
            .unwrap_or(lowest);
        if let Some(way) = head.and_then(|h| beside(*next, h, cols)) {
            state.heading = Some(way);
        }
        head = Some(*next);
        state.asked = None;
    }
    // Not moving yet: the end nearest the goal is as good a guess as any.
    let far = |a: usize, b: usize| (a / cols).abs_diff(b / cols) + (a % cols).abs_diff(b % cols);
    let from = head.or_else(|| {
        cells
            .iter()
            .copied()
            .min_by_key(|c| (goals.first().map_or(0, |g| far(*c, *g)), *c))
    })?;
    let length = cells.len();
    state.body = cells;
    state.head = Some(from);
    let goals: HashSet<usize> = goals.into_iter().collect();
    let way = route(from, &goals, &blocked, cols, rows, state.heading, length)?;
    // Already going there, or already asked for on this cell.
    if Some(way) == state.heading || state.asked.is_some_and(|(w, t)| w == way && at - t < 0.25) {
        return None;
    }
    state.asked = Some((way, at));
    Some(way)
}

/// Which way `a` lies from `b` when they touch (0 up, 1 right, 2 down, 3 left).
fn beside(a: usize, b: usize, cols: usize) -> Option<usize> {
    let d = |a: usize, b: usize| a as i64 - b as i64;
    match (d(a / cols, b / cols), d(a % cols, b % cols)) {
        (-1, 0) => Some(0),
        (0, 1) => Some(1),
        (1, 0) => Some(2),
        (0, -1) => Some(3),
        _ => None,
    }
}

fn neighbours(cell: usize, cols: usize, rows: usize) -> impl Iterator<Item = (usize, usize)> {
    let (r, c) = (cell / cols, cell % cols);
    [
        (r > 0).then(|| (0, cell - cols)),
        (c + 1 < cols).then_some((1, cell + 1)),
        (r + 1 < rows).then_some((2, cell + cols)),
        (c > 0).then(|| (3, cell - 1)),
    ]
    .into_iter()
    .flatten()
}

/// The first step of the shortest way to a goal that does not lead into a
/// pocket smaller than the body; else the step with the most room.
fn route(
    from: usize,
    goals: &HashSet<usize>,
    blocked: &[bool],
    cols: usize,
    rows: usize,
    heading: Option<usize>,
    length: usize,
) -> Option<usize> {
    let flood = |start: usize| {
        let mut seen = blocked.to_vec();
        seen[from] = true;
        seen[start] = true;
        let mut queue = vec![(start, 1)];
        let (mut k, mut found) = (0, None);
        while let Some(&(cell, d)) = queue.get(k) {
            k += 1;
            if found.is_none() && goals.contains(&cell) {
                found = Some(d);
            }
            for (_, n) in neighbours(cell, cols, rows) {
                if !seen[n] {
                    seen[n] = true;
                    queue.push((n, d + 1));
                }
            }
        }
        (found, queue.len())
    };
    let options: Vec<(usize, Option<usize>, usize)> = neighbours(from, cols, rows)
        .filter(|(way, cell)| !blocked[*cell] && Some(*way) != heading.map(|h| (h + 2) % 4))
        .map(|(way, cell)| {
            let (goal, room) = flood(cell);
            (way, goal, room)
        })
        .collect();
    // On a tie keep going straight: fewer keys.
    let turns = |way: usize| Some(way) != heading;
    let safe = options
        .iter()
        .filter_map(|(way, goal, room)| goal.filter(|_| *room >= length).map(|g| (g, turns(*way), *way)))
        .min_by_key(|(g, t, _)| (*g, *t));
    match safe {
        Some((_, _, way)) => Some(way),
        None => options
            .iter()
            .max_by_key(|(way, _, room)| (*room, !turns(*way)))
            .map(|o| o.0),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::lines::{Line, parse};

    const WHITE: Rgb = [255, 255, 255];
    const DARK: Rgb = [83, 83, 83];

    fn canvas(w: usize, h: usize, c: Rgb) -> Picture {
        Picture {
            rgb: c.repeat(w * h),
            width: w,
            height: h,
            x0: 0,
            y0: 0,
        }
    }

    fn fill(p: &mut Picture, x: i64, y: i64, w: i64, h: i64, c: Rgb) {
        for j in y.max(0)..(y + h).min(p.height as i64) {
            for i in x.max(0)..(x + w).min(p.width as i64) {
                let at = (j as usize * p.width + i as usize) * 3;
                p.rgb[at..at + 3].copy_from_slice(&c);
            }
        }
    }

    fn player(line: &str) -> Player {
        match parse(line) {
            Ok(Line::React(s)) => Player::new(s),
            other => panic!("not a react line: {line}: {other:?}"),
        }
    }

    #[test]
    fn the_grammar_is_the_brains_grammar() {
        let all: serde_json::Value =
            serde_json::from_str(include_str!("../../../tests/fixtures/reflex/samples.json")).unwrap();
        let (ok, bad) = (all["ok"].as_array().unwrap(), all["bad"].as_array().unwrap());
        assert!(ok.len() >= 7 && bad.len() >= 15);
        for good in ok {
            let [line, same] = ["line", "canonical"].map(|k| parse(good[k].as_str().unwrap()));
            assert!(line.is_ok() && line == same, "{good}");
        }
        for line in bad {
            assert!(parse(line.as_str().unwrap()).is_err(), "{line}");
        }
        let Ok(Line::React(s)) = parse("react 5s when object 90 1 40 9 press up") else {
            panic!()
        };
        assert!(!s.fits([100, 100]) && s.fits([130, 10]));
    }

    /// A runner game at a speed that grows: jump over every obstacle.
    /// Actions reach the game 60 ms after the picture, like the real loop.
    #[test]
    fn it_plays_a_runner() {
        for speed in [360.0, 600.0, 900.0] {
            let mut p = player("react 30s when arrives 170 120 100 380 50 from right press up every 200");
            let mut things = VecDeque::from([600.0]);
            let (mut y, mut vy, mut t, mut passed, mut seed): (f64, f64, f64, i32, f64) = (0.0, 0.0, 0.0, 0, 7.0);
            let mut keys = VecDeque::new();
            let dt = 1.0 / 60.0;
            while t < 12.0 {
                t += dt;
                things.iter_mut().for_each(|x| *x -= speed * dt);
                if things.front().is_some_and(|x| *x < -30.0) {
                    things.pop_front();
                    passed += 1;
                }
                if things.back().copied().unwrap_or(-999.0) < 600.0 - speed * 0.95 {
                    seed = (seed * 16807.0) % 2_147_483_647.0;
                    things.push_back(600.0 + seed / 2_147_483_647.0 * speed * 0.6);
                }
                if keys.front().is_some_and(|k| *k <= t) {
                    keys.pop_front();
                    if y == 0.0 {
                        vy = 620.0;
                    }
                }
                y = (y + vy * dt).max(0.0);
                vy = if y > 0.0 { vy - 2400.0 * dt } else { 0.0 };
                let crashed = things.iter().any(|x| *x < 115.0 && x + 18.0 > 80.0 && y < 34.0);
                assert!(!crashed, "{speed}: crashed at {t} s after {passed}");
                let mut c = canvas(600, 160, WHITE);
                fill(&mut c, 0, 150, 600, 2, DARK);
                fill(&mut c, 80, 110 - y as i64, 35, 40, DARK);
                for x in &things {
                    fill(&mut c, *x as i64, 116, 18, 34, DARK);
                }
                if !p.step(&c, t, t + 0.04).is_empty() {
                    keys.push_back(t + 0.06);
                }
            }
            assert!(passed >= 6, "{speed}: {passed}");
        }
    }

    /// A bird through moving gaps: flap whenever it is below the gap's middle.
    #[test]
    fn it_plays_a_bird_through_gaps() {
        let (bird, pipe, sky) = ([248, 231, 28], [115, 191, 46], [78, 192, 202]);
        let mut p = player("react 60s when #F8E71C below gap #73BF2E 40 0 320 400 press space every 200");
        let gaps = [120.0, 260.0, 180.0, 300.0, 140.0, 220.0, 100.0, 280.0];
        let mut pipes = VecDeque::from([(420.0, 200.0)]);
        let (mut n, mut passed, mut y, mut vy, mut t) = (0, 0, 200.0, 0.0, 0.0);
        let mut keys = VecDeque::new();
        let dt = 1.0 / 60.0;
        while t < 20.0 {
            t += dt;
            pipes.iter_mut().for_each(|p| p.0 -= 120.0 * dt);
            if pipes[pipes.len() - 1].0 < 210.0 {
                n += 1;
                pipes.push_back((420.0, gaps[n % gaps.len()]));
            }
            if pipes[0].0 < -52.0 {
                pipes.pop_front();
                passed += 1;
            }
            if keys.front().is_some_and(|k| *k <= t) {
                keys.pop_front();
                vy = -270.0;
            }
            vy += 900.0 * dt;
            y += vy * dt;
            let hit =
                |p: &(f64, f64)| p.0 < 84.0 && p.0 + 52.0 > 60.0 && (y - 9.0 < p.1 - 70.0 || y + 9.0 > p.1 + 70.0);
            let crashed = !(0.0..=390.0).contains(&y) || pipes.iter().any(hit);
            assert!(!crashed, "crashed at {t} s, {passed} pipes");
            let mut c = canvas(360, 400, sky);
            for p in &pipes {
                fill(&mut c, p.0 as i64, 0, 52, p.1 as i64 - 70, pipe);
                fill(&mut c, p.0 as i64, p.1 as i64 + 70, 52, 400, pipe);
            }
            fill(&mut c, 60, y as i64 - 9, 24, 18, bird);
            if !p.step(&c, t, t + 0.04).is_empty() {
                keys.push_back(t + 0.06);
            }
        }
        assert!(passed >= 7, "{passed}");
    }

    /// Snake on a grid: reach many apples without hitting itself or a wall.
    #[test]
    fn it_steers_a_snake() {
        const SIDE: i64 = 15;
        let mut p = player("react 60s when color #00C800 0 0 300 300 steer #00C800 to #E60000 step 20 every 30");
        let mut snake = VecDeque::from([(7, 7), (6, 7), (5, 7)]);
        let (mut way, mut next, mut apple, mut eaten, mut seed) = ((1, 0), (1, 0), (11, 3), 0, 11i64);
        let mut keys: VecDeque<(f64, (i64, i64))> = VecDeque::new();
        let (mut t, mut tick) = (0.0, 0.0);
        while t < 90.0 && eaten < 12 {
            t += 1.0 / 60.0;
            tick += 1.0 / 60.0;
            while keys.front().is_some_and(|k| k.0 <= t) {
                let to = keys.pop_front().unwrap().1;
                if to != (-way.0, -way.1) {
                    next = to;
                }
            }
            if tick >= 0.12 {
                tick = 0.0;
                way = next;
                let head = (snake[0].0 + way.0, snake[0].1 + way.1);
                let inside = (0..SIDE).contains(&head.0) && (0..SIDE).contains(&head.1);
                let itself = snake.iter().take(snake.len() - 1).any(|s| *s == head);
                assert!(inside && !itself, "crashed after {eaten} apples at {t} s");
                snake.push_front(head);
                if head == apple {
                    eaten += 1;
                    while snake.contains(&apple) {
                        seed = seed * 16807 % 2_147_483_647;
                        apple = (seed % SIDE, seed / SIDE % SIDE);
                    }
                } else {
                    snake.pop_back();
                }
            }
            let mut c = canvas(300, 300, [0, 0, 0]);
            for s in &snake {
                fill(&mut c, s.0 * 20 + 1, s.1 * 20 + 1, 18, 18, [0, 200, 0]);
            }
            fill(&mut c, apple.0 * 20 + 1, apple.1 * 20 + 1, 18, 18, [230, 0, 0]);
            for (_, a) in p.step(&c, t, t + 0.03) {
                let Act::Press(k) = a else { panic!("{a:?}") };
                let to = [(0, -1), (1, 0), (0, 1), (-1, 0)][WAYS.iter().position(|w| *w == k).unwrap()];
                keys.push_back((t + 0.05, to));
            }
        }
        assert!(eaten >= 12, "{eaten}");
    }

    #[test]
    fn still_stops_only_after_the_wait() {
        let mut p = player("react 9s when color #FF0000 0 0 40 40 press up; stop when still 500 0 0 100 100");
        let mut c = canvas(100, 100, WHITE);
        for i in 0..20 {
            c = canvas(100, 100, WHITE);
            fill(&mut c, i * 3, 50, 10, 10, DARK);
            assert!(p.step(&c, i as f64 * 0.05, i as f64 * 0.05).is_empty());
        }
        let stopped = (20..40)
            .map(|i| i as f64 * 0.05)
            .find(|t| p.step(&c, *t, *t).iter().any(|a| a.1 == Act::Stop))
            .unwrap();
        assert!((1.44..=1.56).contains(&stopped), "{stopped}");
    }

    #[test]
    fn click_it_aims_at_what_it_saw() {
        let mut p = player("react 9s when object 0 0 200 100 click it every 500");
        let mut c = canvas(200, 100, WHITE);
        assert!(p.step(&c, 0.0, 0.0).is_empty());
        fill(&mut c, 140, 60, 20, 20, DARK);
        assert_eq!(p.step(&c, 0.1, 0.1), [(0, Act::Click(150, 70))]);
        assert!(p.step(&c, 0.2, 0.2).is_empty()); // not again within `every`
        assert_eq!(p.step(&c, 0.7, 0.7).len(), 1);
    }
}
