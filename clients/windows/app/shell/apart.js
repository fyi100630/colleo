"use strict";
// Keeping a see-through window out of captures. Windows 10 and Server 2022
// refuse that (SetWindowDisplayAffinity, error 8) while the window has the style
// WS_EX_LAYERED, which letting clicks through needs, and Chromium without a
// graphics card too. Electron says nothing of it. What was set before stays
// when the style comes back. `setIgnoreMouseEvents(false)` is what takes it off.

const WINDOWS = process.platform === "win32";

// `act` while the style is off. `lets`: whether the window lets clicks through afterwards.
function plainly(win, lets, act) {
  if (WINDOWS) win.setIgnoreMouseEvents(false);
  act();
  if (WINDOWS && lets) win.setIgnoreMouseEvents(true);
  if (WINDOWS) win.webContents.invalidate(); // the picture went with the style
}

// Electron asks Windows only for a window in view, and only when it is something new to it.
function setApart(win, on, lets) {
  if (!win.isVisible()) return false; // `showApart` does it
  plainly(win, lets, () => { win.setContentProtection(!on); win.setContentProtection(on); });
  return true;
}

function showApart(win, on, lets, show) {
  win.setContentProtection(on);
  plainly(win, lets, show); // Chromium asks Windows just before the window comes
}

module.exports = { setApart, showApart };
