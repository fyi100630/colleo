"use strict";
// What a floating window's page runs to come (`on`) or go in `ms`: quick at
// first when it comes, even when it goes. From where it is now, or from
// nothing when the window was not there (`fresh`).

const fade = (on, ms, fresh) => `(() => {
  const r = document.documentElement, from = ${fresh ? "0" : "getComputedStyle(r).opacity"}, to = ${on ? 1 : 0};
  window.fading_?.cancel();
  r.style.opacity = to;
  window.fading_ = ${ms} > 0 ? r.animate({ opacity: [from, to] }, { duration: ${ms}, easing: "cubic-bezier(${on ? ".22,1,.36,1" : ".4,0,.6,1"})" }) : null;
})(); 0`;

module.exports = { fade };
