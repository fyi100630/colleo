"use strict";
// Whether a see-through window takes the clicks now. `v`: its bounds, its kind,
// and the parts of it that are really there; `p`: where the pointer is; `pictures`:
// Windows itself knows where something is drawn.

function takes(v, p, pictures = false) {
  if (v.through) return false;
  if (pictures) return true;
  const x = p.x - v.bounds.x, y = p.y - v.bounds.y;
  if (x < 0 || y < 0 || x >= v.bounds.width || y >= v.bounds.height) {
    // A finger, a pen or a program puts the pointer into the window and clicks
    // at once, before anybody can look where it is. An ordinary window is there
    // for that but for its shadow; the bar is mostly empty and stays open.
    return v.kind === "frame";
  }
  return v.rects.some((r) => x >= r[0] && x < r[0] + r[2] && y >= r[1] && y < r[1] + r[3]);
}

module.exports = { takes };
