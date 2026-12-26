"use strict";
// Colleo's windows on Windows. This process draws and nothing else: what the
// app knows and decides is in ../colleo_app.py, which it starts and talks to
// in JSON lines, `do` in, `e` out. The pages are the ones of the Ubuntu app,
// with no access to Node, to files or to the network.

// Colleo Browser is the same program with a folder and windows of its own.
if (process.argv.includes("--light-browser")) require("./browser").main();
else if (process.argv.some((a) => a.split("=")[0] === "--draw-test")) require("./drawtest").main(require("./python"));
else colleo();

function colleo() {
const { spawn } = require("node:child_process");
const { createInterface } = require("node:readline");
const path = require("node:path");
const fs = require("node:fs");
const { setApart, showApart } = require("./apart");
const { fade } = require("./fade");
const pythonFor = require("./python");
const { quiet, noWordLists } = require("./quiet");
const { takes } = require("./through");
const {
  app, BrowserWindow, Menu, Notification, Tray, clipboard, dialog, ipcMain, nativeImage, nativeTheme, protocol, screen,
  session, systemPreferences,
} = require("electron");

const APP_ID = "ai.colleo.app";
const WINDOWS = process.platform === "win32";
// For a computer that cannot show see-through windows: only what is drawn over the whole screen stays one.
const SOLID = process.argv.includes("--no-transparency");
const views = new Map(); // id -> { win, floating, through, rects, fading, inside, ready }
const asked = new Map(); // number -> what answers a page's request for a file
let python = null;
let tray = null;
let sound = null;
let count = 0;
let leaving = false;
let protect = false; // whether captures leave our windows out

app.setAppUserModelId(APP_ID);
if (process.env.COLLEO_USER_DATA) app.setPath("userData", process.env.COLLEO_USER_DATA);
if (!app.requestSingleInstanceLock()) app.exit(0); // the one that runs hears our arguments
protocol.registerSchemesAsPrivileged([
  { scheme: "colleo", privileges: { standard: true, secure: true, supportFetchAPI: true, stream: true } },
]);
// Chromium would slow the pages down that lie under others; Colleo's are mostly see-through.
app.commandLine.appendSwitch("disable-features", "CalculateNativeWinOcclusion");
quiet();
app.commandLine.appendSwitch("autoplay-policy", "no-user-gesture-required");

const say = (e, more) => {
  if (python && python.stdin.writable) python.stdin.write(JSON.stringify({ e, ...more }) + "\n");
};

// ---- the app itself

const options = (argv) => argv.filter((a) => ["--stop", "--settings", "--quit", "--background", "--open", "--show-in-captures", "--no-transparency"].includes(a));

function start() {
  const [program, script, run] = pythonFor("colleo_app.py");
  python = spawn(program, ["-I", "-B", "-X", "utf8", script, ...options(process.argv)], {
    stdio: ["pipe", "pipe", "pipe"],
    windowsHide: true, // it has a console nobody sees, and so has all it starts
    env: {
      ...process.env, COLLEO_APPRUN: run, COLLEO_SHELL_PID: String(process.pid), COLLEO_APP_EXE: process.execPath,
    },
  });
  let last = [];
  python.on("error", (err) => gone(err.message));
  python.on("exit", (code) => { if (leaving || code === 0) app.exit(0); else gone(last.join("\n")); });
  python.stdin.on("error", () => {});
  createInterface({ input: python.stderr }).on("line", (line) => {
    last = [...last, line].slice(-12);
    if (process.env.COLLEO_UI_DEBUG) process.stderr.write(line + "\n");
  });
  createInterface({ input: python.stdout }).on("line", (line) => {
    let m;
    try { m = JSON.parse(line); } catch { return; }
    const does = Object.hasOwn(DOES, m.do) ? DOES[m.do] : null;
    if (!does) return;
    try { does(m); } catch (err) {
      if (process.env.COLLEO_UI_DEBUG) process.stderr.write(`${m.do}: ${err.stack}\n`);
    }
  });
}

function gone(why) {
  if (leaving) return app.exit(0);
  leaving = true;
  dialog.showErrorBox("Colleo", `Colleo stopped. Start it again; if that does not help, install it again.\n\n${why}`);
  return app.exit(1);
}

// ---- displays

function displays() {
  const primary = screen.getPrimaryDisplay().id;
  return screen.getAllDisplays().map((d) => ({
    id: d.id, name: d.label || "", primary: d.id === primary, bounds: d.bounds, work: d.workArea, scale: d.scaleFactor,
    // The same place in real pixels, as the client counts them.
    px: WINDOWS ? screen.dipToScreenRect(null, d.bounds) : d.bounds,
  }));
}

const animated = () => (WINDOWS ? systemPreferences.getAnimationSettings().shouldRenderRichAnimation : true);

// ---- files for the pages

const TYPES = { ".js": "text/javascript", ".html": "text/html" };
const SHELL_CSP = "default-src 'none'; script-src colleo:; media-src blob: mediastream:; connect-src colleo:";

function serve(request) {
  const url = new URL(request.url);
  if (url.hostname === "shell") {
    const name = url.pathname.slice(1);
    if (name === "sound.html") {
      return new Response('<!doctype html><meta charset="utf-8"><script src="colleo://shell/sound.js"></script>', {
        headers: { "content-type": "text/html", "content-security-policy": SHELL_CSP },
      });
    }
    if (!["sound.js", "worklet.js"].includes(name)) return new Response(null, { status: 404 });
    return new Response(fs.readFileSync(path.join(__dirname, name)), { headers: { "content-type": TYPES[path.extname(name)] } });
  }
  return new Promise((done) => {
    count += 1;
    asked.set(count, done);
    say("fetch", { n: count, url: request.url, range: request.headers.get("range") || "" });
  });
}

function guard(contents, own) {
  let touched = 0;
  contents.on("input-event", (_e, input) => {
    if (["mouseDown", "mouseUp", "rawKeyDown", "keyDown"].includes(input.type)) touched = Date.now();
  });
  // A link the user clicks opens in their browser; nothing else leaves the page.
  const out = (url) => { if (url.startsWith("https://") && Date.now() - touched < 1500) say("link", { url }); };
  contents.on("will-navigate", (e) => { if (e.url !== own) { e.preventDefault(); out(e.url); } });
  contents.on("will-attach-webview", (e) => e.preventDefault());
  contents.setWindowOpenHandler(({ url }) => { out(url); return { action: "deny" }; });
}

// ---- windows

const PREFERENCES = {
  preload: path.join(__dirname, "preload.js"), sandbox: true, contextIsolation: true, nodeIntegration: false,
  partition: "colleo", spellcheck: false, backgroundThrottling: false, devTools: !!process.env.COLLEO_UI_DEBUG,
};

function make(m) {
  const { x, y, w, h } = m;
  const bare = m.kind !== "plain"; // its page draws the frame
  const seeThrough = bare && !(SOLID && !m.through);
  const win = new BrowserWindow({
    x, y, width: w, height: h, show: false, title: m.title, frame: !bare, transparent: seeThrough, hasShadow: !bare,
    backgroundColor: seeThrough ? "#00000000" : bare ? (nativeTheme.shouldUseDarkColors ? "#1e1e1e" : "#ffffff") : undefined,
    resizable: !bare, maximizable: !bare,
    minimizable: m.kind !== "float", fullscreenable: false, skipTaskbar: m.kind === "float" || m.kind === "fill",
    focusable: m.kind !== "float" || !WINDOWS, alwaysOnTop: m.kind === "float", icon: path.join(__dirname, "icon.png"),
    // No round corners and no line around it from Windows 11: the page draws both.
    roundedCorners: !bare, thickFrame: !bare, webPreferences: PREFERENCES,
  });
  if (m.kind === "float") win.setAlwaysOnTop(true, "screen-saver");
  win.setMenu(null);
  const v = { win, kind: m.kind, through: !!m.through, rects: [], cut: SOLID && m.kind === "float" && !m.through, inside: null, apart: false, fading: 0, bounds: { x, y, width: w, height: h } };
  views.set(m.id, v);
  guard(win.webContents, m.url);
  win.on("focus", () => say("focus", { id: m.id, on: true }));
  win.on("blur", () => say("focus", { id: m.id, on: false }));
  win.on("minimize", () => say("minimized", { id: m.id, on: true }));
  win.on("restore", () => { keepApart(v); say("minimized", { id: m.id, on: false }); });
  win.on("close", (e) => { if (!leaving && views.has(m.id)) { e.preventDefault(); say("close", { id: m.id }); } });
  win.on("page-title-updated", (e) => e.preventDefault());
  if (m.kind === "plain") win.on("resize", () => say("sized", { id: m.id, ...win.getBounds() }));
  win.webContents.on("render-process-gone", () => { if (views.has(m.id)) { say("reloaded", { id: m.id }); win.webContents.reload(); } });
  if (process.env.COLLEO_UI_DEBUG) {
    win.webContents.on("console-message", (e) => process.stderr.write(`page ${m.url}: ${e.message} (${e.sourceId}:${e.lineNumber})\n`));
  }
  if (v.cut) cut(v);
  if (v.kind !== "plain") through(v, !pictures || v.through);
  win.loadURL(m.url);
}

// Without a graphics card Chromium gives Windows a picture of each see-through
// window (UpdateLayeredWindow). Windows then lets clicks through where nothing
// is drawn, and `setIgnoreMouseEvents(false)` would take the picture away.
let pictures = false;
function lookAtCard() {
  const now = WINDOWS && !String(app.getGPUFeatureStatus().gpu_compositing).startsWith("enabled");
  if (now === pictures) return;
  pictures = now;
  for (const v of views.values()) {
    if (v.kind === "plain" || v.win.isDestroyed()) continue;
    through(v, !takes(v, screen.getCursorScreenPoint(), pictures));
    v.win.webContents.invalidate();
  }
}

function through(v, on) {
  if (v.inside === !on) return;
  v.inside = !on;
  v.win.setIgnoreMouseEvents(on);
  if (pictures) v.win.webContents.invalidate();
}

// Every window as `protect` says, those in view now and the others when they come (./apart.js).
function keepApart(v) {
  if (v.apart === protect || v.win.isDestroyed()) return;
  if (v.kind === "plain") v.win.setContentProtection(protect);
  else if (!setApart(v.win, protect, !v.inside)) return;
  v.apart = protect;
}

function comes(v, show) {
  if (v.apart === protect || v.kind === "plain") show();
  else showApart(v.win, protect, !v.inside, show);
  v.apart = protect;
}

// Without transparency a floating window is only as large as what is in it.
// No parts at all would mean the whole window.
function cut(v) {
  v.win.setShape(v.rects.length ? v.rects.map(([x, y, width, height]) => ({
    x: Math.floor(x), y: Math.floor(y), width: Math.ceil(width), height: Math.ceil(height),
  })) : [{ x: 0, y: 0, width: 1, height: 1 }]);
}

// Windows sends a click to a see-through window wherever it is. So a window
// takes them only while the pointer is over a part of it that is really there.
function follow() {
  if (leaving) return; // the windows are gone
  const p = screen.getCursorScreenPoint();
  let near = false;
  for (const v of views.values()) {
    if (v.kind === "plain" || v.win.isDestroyed() || !v.win.isVisible()) continue;
    near = true;
    if (v.held) continue; // the user moves it
    through(v, !takes(v, p, pictures));
  }
  setTimeout(follow, near ? 16 : 150);
}

// It comes and goes in its page, never with the window's own `setOpacity`:
// that calls SetLayeredWindowAttributes, after which Windows takes no picture
// of a see-through window any more where Chromium draws without a graphics
// card, and the window is there but cannot be seen.
function show(v, on, long) {
  v.fading += 1;
  const mine = v.fading, { win } = v;
  if (v.kind === "float") win.webContents.executeJavaScript(fade(on, long * 1000, on && !win.isVisible())).catch(() => {});
  if (on) {
    if (win.isVisible()) return;
    comes(v, () => win.showInactive());
    if (v.kind === "float") win.moveTop();
  } else if (long) setTimeout(() => { if (mine === v.fading && !win.isDestroyed()) win.hide(); }, long * 1000);
  else win.hide();
}

function popup(m) {
  const v = views.get(m.id);
  let picked = null;
  const build = (rows) => rows.map((r) => {
    if (!r) return { type: "separator" };
    if (r.items) return { label: r.label, submenu: build(r.items) };
    return {
      label: r.label.replaceAll("&", "&&"), enabled: r.on !== false, type: r.checked === undefined ? "normal" : "checkbox",
      checked: !!r.checked, click: () => { picked = r.n; },
    };
  });
  const menu = Menu.buildFromTemplate(build(m.rows));
  const at = m.at ? { x: Math.round(m.at[0]), y: Math.round(m.at[1]) } : {};
  // Windows calls back before the click of the item.
  menu.popup({ window: v ? v.win : undefined, ...at, callback: () => setTimeout(() => say("answer", { n: m.n, value: picked }), 0) });
}

const image = (name) => {
  const base = path.join(__dirname, "tray", name);
  return nativeImage.createFromPath(WINDOWS ? `${base}.ico` : `${base}.png`);
};

function setTray(m) {
  tray ||= new Tray(image("auto-light"));
  // Windows' taskbar has a colour scheme of its own, which nativeTheme does not tell of; the app reads it.
  tray.setImage(image(m.icon));
  tray.setToolTip(m.tip.slice(0, 127));
  tray.removeAllListeners("click");
  tray.on("click", () => say("tray", { n: "open" }));
  tray.setContextMenu(Menu.buildFromTemplate(m.rows.map((r, n) => (r
    ? { label: r.replaceAll("&", "&&"), click: () => say("tray", { n }) } : { type: "separator" }))));
}

const parent = (m) => views.get(m.id)?.win;
const toSound = (fn, ...args) => sound?.webContents.executeJavaScript(`window.${fn}(${args.map((a) => JSON.stringify(a ?? null)).join(",")});0`).catch(() => {});

const DOES = {
  make,
  call(m) {
    const v = views.get(m.id);
    if (v) v.win.webContents.executeJavaScript(`window.${m.fn}&&window.${m.fn}(${m.args.map((a) => JSON.stringify(a)).join(",")});0`).catch(() => {});
  },
  place(m) {
    const v = views.get(m.id);
    if (!v) return;
    v.bounds = { x: Math.round(m.x), y: Math.round(m.y), width: Math.round(m.w), height: Math.round(m.h) };
    v.win.setBounds(v.bounds);
  },
  rects(m) { const v = views.get(m.id); if (v) { v.rects = m.rects; if (v.cut) cut(v); } },
  held(m) { const v = views.get(m.id); if (v) v.held = m.on; },
  show(m) { const v = views.get(m.id); if (v) show(v, m.on, m.long || 0); },
  front(m) {
    const v = views.get(m.id);
    if (!v) return;
    if (v.win.isMinimized()) v.win.restore();
    v.win.setFocusable(true);
    if (v.kind === "float") v.win.setSkipTaskbar(true);
    if (v.win.isVisible()) v.win.show(); else comes(v, () => v.win.show());
    v.win.focus();
    v.win.webContents.focus();
  },
  back(m) { const v = views.get(m.id); if (v && v.kind === "float") v.win.setFocusable(false); },
  raise(m) { views.get(m.id)?.win.moveTop(); },
  minimize(m) { views.get(m.id)?.win.minimize(); },
  title(m) { views.get(m.id)?.win.setTitle(m.title); },
  protect(m) { protect = m.on; for (const v of views.values()) keepApart(v); },
  reload(m) { views.get(m.id)?.win.webContents.reload(); },
  destroy(m) { const v = views.get(m.id); views.delete(m.id); v?.win.destroy(); },
  fetched(m) {
    const done = asked.get(m.n);
    asked.delete(m.n);
    done?.(new Response(m.body === null ? null : Buffer.from(m.body, "base64"), { status: m.status, headers: m.headers }));
  },
  menu: popup,
  tray: setTray,
  async ask(m) {
    const options_ = { type: "question", title: "Colleo", message: m.title, detail: m.text, buttons: m.buttons, defaultId: m.safe ?? 0, cancelId: m.buttons.length, noLink: true };
    const box = parent(m) ? await dialog.showMessageBox(parent(m), options_) : await dialog.showMessageBox(options_);
    say("answer", { n: m.n, value: box.response < m.buttons.length ? box.response : null });
  },
  async pick(m) {
    const more = m.folder ? { properties: ["openDirectory", "createDirectory", "promptToCreate"] } : { properties: ["openFile"], filters: m.filters };
    const all = { title: m.title, buttonLabel: m.button, ...more };
    const r = parent(m) ? await dialog.showOpenDialog(parent(m), all) : await dialog.showOpenDialog(all);
    say("answer", { n: m.n, value: r.canceled ? null : r.filePaths[0] });
  },
  copy(m) { clipboard.writeText(m.text); },
  copy_picture(m) {
    const picture = nativeImage.createFromBuffer(Buffer.from(m.png, "base64"));
    if (!picture.isEmpty()) clipboard.writeImage(picture);
    say("answer", { n: m.n, value: !picture.isEmpty() });
  },
  notify(m) {
    const n = new Notification({ title: m.title, body: m.text, silent: true, icon: path.join(__dirname, "icon.png") });
    n.on("click", () => say("tray", { n: "open" }));
    n.show();
  },
  sound(m) { toSound(m.fn, ...m.args); },
  quit() { leaving = true; tray?.destroy(); for (const v of views.values()) v.win.destroy(); views.clear(); python.stdin.end(); setTimeout(() => app.exit(0), 8000); },
};

ipcMain.on("said", (event, value) => {
  if (sound && event.sender === sound.webContents) {
    if (value && typeof value.e === "string") say("sound", { what: value });
    return;
  }
  for (const [id, v] of views) if (v.win.webContents === event.sender) say("said", { id, value });
});
app.on("second-instance", (_e, argv) => say("args", { args: options(argv) }));
app.on("window-all-closed", () => {}); // the tray stays
app.on("before-quit", (e) => { if (!leaving) { e.preventDefault(); say("quit"); } });

app.whenReady().then(() => {
  const own = session.fromPartition("colleo");
  for (const s of [own, session.defaultSession]) noWordLists(s);
  own.protocol.handle("colleo", serve);
  own.webRequest.onBeforeRequest((d, go) => go({ cancel: !/^(colleo|data|blob|devtools):/.test(d.url) }));
  // The microphone, for the page above that nobody else can load. Nothing else.
  const heard = (contents, what) => !!sound && contents === sound.webContents && ["media", "audioCapture", "speaker-selection"].includes(what);
  own.setPermissionRequestHandler((contents, what, go) => go(heard(contents, what)));
  own.setPermissionCheckHandler((contents, what) => heard(contents, what));
  sound = new BrowserWindow({ show: false, webPreferences: PREFERENCES });
  guard(sound.webContents, "colleo://shell/sound.html");
  start();
  say("hello", { displays: displays(), moves: animated(), dark: nativeTheme.shouldUseDarkColors, versions: process.versions, languages: app.getPreferredSystemLanguages() });
  sound.loadURL("colleo://shell/sound.html");
  const changed = () => say("displays", { displays: displays() });
  for (const e of ["display-added", "display-removed", "display-metrics-changed"]) screen.on(e, changed);
  nativeTheme.on("updated", () => say("theme", { dark: nativeTheme.shouldUseDarkColors, moves: animated() }));
  app.on("gpu-info-update", lookAtCard);
  lookAtCard();
  follow();
});
}
