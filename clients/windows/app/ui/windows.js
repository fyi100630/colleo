"use strict";
// Dragging the edge of a window: the app moves it (`Window.frame` in toolkit.py).
window.sizes_ = (on) => {
  for (const e of document.querySelectorAll(".edge")) e.remove();
  if (!on) return;
  for (const side of ["n", "s", "w", "e", "nw", "ne", "sw", "se"]) {
    document.body.append(h("div.edge." + side, { onmousedown: (e) => { if (e.button === 0) { e.preventDefault(); post("frame", { does: "size-" + side }); } } }));
  }
};
