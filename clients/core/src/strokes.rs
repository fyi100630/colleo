//! One `drag` line that follows a whole path: a pen stroke or an item moved
//! along a way. Same grammar and geometry as `strokes.py` and Stroke.swift; the
//! brain expands shapes (circle, arc, bezier) to points before a line gets here.

use crate::lines::Button;
use crate::plan::PlannedEvent;

pub const MAX_POINTS: usize = 64;
const MIN_SECONDS: f64 = 0.12;
const MAX_SECONDS: f64 = 8.0;
pub const TICK_MS: u64 = 8;
/// A plain drag goes at this speed and rests on the target for a moment, so
/// the app sees a drag, not jumps, and drop targets can react.
const PLAIN_SPEED: f64 = 1600.0;
const PLAIN_REST_MS: u64 = 60;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Ease {
    None,
    In,
    Out,
    Both,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Stroke {
    pub points: Vec<(i64, i64)>,
    smooth: Option<bool>,
    close: bool,
    speed: f64,
    ease: Option<Ease>,
    wobble: f64,
    pause_ms: u64,
    button: Button,
}

type P = (f64, f64);

fn number(t: &str) -> Option<f64> {
    let unsigned = t.strip_prefix('-').unwrap_or(t);
    let (whole, part) = unsigned.split_once('.').unwrap_or((unsigned, "0"));
    let digits = |s: &str| !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit());
    (digits(whole) && digits(part)).then(|| t.parse().ok()).flatten()
}

impl Stroke {
    /// `drag X1 Y1 X2 Y2`, the plain command.
    pub fn plain(from: (i64, i64), to: (i64, i64)) -> Stroke {
        Stroke {
            points: vec![from, to],
            smooth: None,
            close: false,
            speed: PLAIN_SPEED,
            ease: None,
            wobble: 0.0,
            pause_ms: PLAIN_REST_MS,
            button: Button::Left,
        }
    }

    pub fn parse(tokens: &[&str]) -> Result<Stroke, String> {
        let count = tokens.iter().take_while(|t| number(t).is_some()).count();
        if count < 4 || count % 2 == 1 {
            return Err("drag needs X1 Y1 X2 Y2, then more X Y pairs".into());
        }
        if count > 2 * MAX_POINTS {
            return Err(format!("drag takes at most {MAX_POINTS} points"));
        }
        let mut at = Vec::with_capacity(count);
        for t in &tokens[..count] {
            let v = number(t).unwrap_or_default();
            if !(i32::MIN as f64..=i32::MAX as f64).contains(&v) {
                return Err("number out of range".into());
            }
            at.push(v.round_ties_even() as i64);
        }
        let points: Vec<_> = at.chunks(2).map(|c| (c[0], c[1])).collect();
        if points.iter().all(|p| *p == points[0]) {
            return Err("drag needs two different points".into());
        }
        let mut s = Stroke {
            points,
            speed: 900.0,
            pause_ms: 0,
            ..Stroke::plain((0, 0), (0, 0))
        };
        for token in &tokens[count..] {
            let word = token.to_lowercase();
            match word.as_str() {
                "smooth" => s.smooth = Some(true),
                "straight" => s.smooth = Some(false),
                "close" | "closed" => s.close = true,
                _ => {
                    let (name, value) = word
                        .split_once('=')
                        .ok_or_else(|| format!("unknown drag option '{token}'"))?;
                    s.option(name, value, token)?;
                }
            }
        }
        Ok(s)
    }

    fn option(&mut self, name: &str, value: &str, token: &str) -> Result<(), String> {
        let v = number(value);
        match name {
            "speed" => {
                let named = match value {
                    "slow" => Some(350.0),
                    "normal" => Some(900.0),
                    "fast" => Some(2400.0),
                    _ => v,
                };
                self.speed = named
                    .filter(|v| (50.0..=6000.0).contains(v))
                    .ok_or("speed is slow, normal, fast or 50-6000")?;
            }
            "ease" => {
                self.ease = Some(match value {
                    "none" => Ease::None,
                    "in" => Ease::In,
                    "out" => Ease::Out,
                    "both" => Ease::Both,
                    _ => return Err("ease is none, in, out or both".into()),
                })
            }
            "wobble" => {
                self.wobble = v.filter(|v| (0.0..=8.0).contains(v)).ok_or("wobble is 0-8")?;
            }
            // Checked like the others say it, then left out: the pointer of X11
            // and of the portal is a mouse, which has no pressure.
            "pressure" => {
                let parts: Vec<_> = value.split('-').map(|p| p.parse::<u32>().ok()).collect();
                if parts.len() > 8 || parts.iter().any(|p| p.is_none_or(|p| p > 100)) {
                    return Err("pressure is 0-100, or 2-8 such values joined by -".into());
                }
            }
            "pause" => {
                self.pause_ms = value.parse().ok().filter(|v| *v <= 3000).ok_or("pause is 0-3000 ms")?;
            }
            "button" => {
                self.button = match value {
                    "left" => Button::Left,
                    "right" => Button::Right,
                    "middle" => Button::Middle,
                    _ => return Err("button is left, right or middle".into()),
                }
            }
            _ => return Err(format!("unknown drag option '{token}'")),
        }
        Ok(())
    }

    /// Where the pointer is every tick along the stroke, the start included.
    /// `global`: this stroke's points on the screen.
    fn samples(&self, global: &[P]) -> Vec<P> {
        let smooth = self.smooth.unwrap_or(self.points.len() > 2);
        let path = if smooth {
            curve(global, self.close)
        } else {
            let back = self.close.then(|| global[0]);
            global.iter().copied().chain(back).collect()
        };
        let mut along = vec![0.0];
        for w in path.windows(2) {
            along.push(along[along.len() - 1] + distance(w[0], w[1]));
        }
        let total = along[along.len() - 1];
        let seconds = (total / self.speed).clamp(MIN_SECONDS, MAX_SECONDS);
        let ease = self
            .ease
            .unwrap_or(if self.points.len() == 2 { Ease::Both } else { Ease::None });
        let phase = (global[0].0 * 0.7 + global[0].1 * 1.3) % (2.0 * std::f64::consts::PI);
        let steps = ((seconds * 1000.0 / TICK_MS as f64).round_ties_even() as usize).max(2);
        let mut out = Vec::with_capacity(steps + path.len());
        let mut seg = 0;
        for i in 0..=steps {
            let d = eased(ease, i as f64 / steps as f64) * total;
            while seg + 2 < path.len() && along[seg + 1] < d {
                seg += 1;
                if !smooth {
                    out.push(path[seg]); // corners are kept exactly, whatever the speed
                }
            }
            let length = along[seg + 1] - along[seg];
            let span = if length > 0.0 { length } else { 1.0 };
            let k = (d - along[seg]) / span;
            let (a, b) = (path[seg], path[seg + 1]);
            let (mut x, mut y) = (a.0 + (b.0 - a.0) * k, a.1 + (b.1 - a.1) * k);
            if self.wobble > 0.0 {
                let fade = (d / 20.0).min((total - d) / 20.0).min(1.0); // both ends stay where asked
                let off = self.wobble * fade * (0.6 * (d / 23.0 + phase).sin() + 0.4 * (d / 9.1 + 2.0 * phase).sin());
                x -= (b.1 - a.1) / span * off;
                y += (b.0 - a.0) / span * off;
            }
            out.push((x, y));
        }
        out
    }

    /// The input events of the stroke.
    pub fn events(&self, global: &[P]) -> Vec<PlannedEvent> {
        use PlannedEvent::*;
        let path = self.samples(global);
        let button = self.button;
        let mut out = vec![
            MouseMove {
                x: path[0].0,
                y: path[0].1,
            },
            MouseDown { button },
            Sleep { ms: 40 },
        ];
        for (x, y) in &path[1..] {
            out.push(MouseMove { x: *x, y: *y });
            out.push(Sleep { ms: TICK_MS });
        }
        if self.pause_ms > 0 {
            out.push(Sleep { ms: self.pause_ms });
        }
        out.push(MouseUp { button });
        out
    }
}

fn distance(a: P, b: P) -> f64 {
    (a.0 - b.0).hypot(a.1 - b.1)
}

fn eased(kind: Ease, t: f64) -> f64 {
    match kind {
        Ease::None => t,
        Ease::In => t * t,
        Ease::Out => 1.0 - (1.0 - t) * (1.0 - t),
        Ease::Both => t * t * (3.0 - 2.0 * t),
    }
}

/// A centripetal Catmull-Rom curve through every point.
fn curve(input: &[P], closed: bool) -> Vec<P> {
    const PER_SEGMENT: usize = 16;
    let mut p: Vec<P> = input.to_vec();
    p.dedup();
    if closed && p.len() > 1 && p[0] == p[p.len() - 1] {
        p.pop();
    }
    let n = p.len();
    if n < 3 {
        if closed {
            p.push(p[0]);
        }
        return p;
    }
    let beyond = |a: P, b: P| (2.0 * a.0 - b.0, 2.0 * a.1 - b.1);
    let mut q = vec![if closed { p[n - 1] } else { beyond(p[0], p[1]) }];
    q.extend(&p);
    if closed {
        q.extend([p[0], p[1]]);
    } else {
        q.push(beyond(p[n - 1], p[n - 2]));
    }
    let knot = |a: P, b: P| match distance(a, b).sqrt() {
        d if d > 0.0 => d,
        _ => 1e-6,
    };
    let mix = |u: P, v: P, tu: f64, tv: f64, t: f64| {
        let k = (t - tu) / (tv - tu);
        (u.0 + (v.0 - u.0) * k, u.1 + (v.1 - u.1) * k)
    };
    let mut out = vec![q[1]];
    for w in q.windows(4) {
        let (a, b, c, d) = (w[0], w[1], w[2], w[3]);
        let t1 = knot(a, b);
        let t2 = t1 + knot(b, c);
        let t3 = t2 + knot(c, d);
        for s in 1..=PER_SEGMENT {
            let t = t1 + (t2 - t1) * s as f64 / PER_SEGMENT as f64;
            let (a1, a2, a3) = (mix(a, b, 0.0, t1, t), mix(b, c, t1, t2, t), mix(c, d, t2, t3, t));
            out.push(mix(mix(a1, a2, 0.0, t2, t), mix(a2, a3, t1, t3, t), t1, t2, t));
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::lines::{Line, parse};

    /// The same strokes as the brain and the Mac app, point for point.
    #[test]
    fn strokes_are_the_brains_strokes() {
        let all: serde_json::Value =
            serde_json::from_str(include_str!("../../../tests/fixtures/strokes/samples.json")).unwrap();
        for case in all.as_array().unwrap() {
            let line = case["line"].as_str().unwrap();
            let s = match parse(line).unwrap() {
                Line::Stroke(s) => s,
                // The fixture has the path of a plain drag at the usual speed.
                _ => Stroke::parse(&line.split_whitespace().skip(1).collect::<Vec<_>>()).unwrap(),
            };
            let global: Vec<P> = s.points.iter().map(|p| (p.0 as f64, p.1 as f64)).collect();
            let path = s.samples(&global);
            assert_eq!(path.len() as u64, case["count"].as_u64().unwrap(), "{line}");
            let every = (path.len() / 12).max(1);
            let kept = path.iter().step_by(every).chain(path.last());
            let wanted = case["samples"].as_array().unwrap();
            assert_eq!(kept.clone().count(), wanted.len(), "{line}");
            for (got, want) in kept.zip(wanted) {
                let (x, y) = (want[0].as_f64().unwrap(), want[1].as_f64().unwrap());
                assert!(distance(*got, (x, y)) < 0.01, "{line}: {got:?} is not {x} {y}");
            }
        }
    }

    #[test]
    fn a_stroke_presses_moves_rests_and_lets_go() {
        let Line::Stroke(s) = parse("drag 10 10 60 90 140 20 pause=200 button=right").unwrap() else {
            panic!("not a path");
        };
        let ev = s.events(&[(10.0, 10.0), (60.0, 90.0), (140.0, 20.0)]);
        assert_eq!(ev[0], PlannedEvent::MouseMove { x: 10.0, y: 10.0 });
        assert_eq!(ev[1], PlannedEvent::MouseDown { button: Button::Right });
        assert_eq!(ev[ev.len() - 2], PlannedEvent::Sleep { ms: 200 });
        assert_eq!(ev[ev.len() - 1], PlannedEvent::MouseUp { button: Button::Right });
    }

    #[test]
    fn what_is_no_stroke_is_refused() {
        for bad in [
            "drag 1 2 3",
            "drag 1 2 3 4 5",
            "drag 5 5 5 5 smooth",
            "drag 1 2 3 4 5 6 speed=9000",
            "drag 1 2 3 4 5 6 pressure 20 80",
            "drag 1 2 3 4 5 6 pressure=20-101",
            "drag 1 2 3 4 5 6 pause=4000",
            "drag 1 2 3 4 5 6 sideways",
            "drag circle 50 50 20",
        ] {
            assert!(parse(bad).is_err(), "{bad}");
        }
        let many = "1 2 ".repeat(MAX_POINTS + 1);
        assert!(parse(&format!("drag {many}")).is_err());
    }
}
