"use strict";
// Colleo Browser on Windows: the Chromium that is already in Colleo, in a
// program and with a folder of its own, for Colleo's helpers. It does, step
// for step, what app/Sources/colleo-webkit does on the Mac and light_browser.py
// on Linux, with the same script in the page and the same answers. The brain
// (src/colleo/browser/engine.py) starts it, and talks to it over a port that
// only somebody who can read the user's own folder has the token for:
//   Colleo.exe --light-browser --folder DIR --store UUID --how hidden|shown|sign-in [ADDRESS ...]

const crypto = require("node:crypto");
const fs = require("node:fs");
const net = require("node:net");
const path = require("node:path");
const { app, BaseWindow, BrowserWindow, Menu, WebContentsView, ipcMain, session: sessions } = require("electron");

const WORLD = "colleo";
const SIZE = { width: 1280, height: 900 };
const MOST_TABS = 24;
const BAR = 46;
const HIDDEN = "hidden", SIGN_IN = "sign-in";
const PICTURE_MS = 80;
// What the stage may ask of a page: to see it, and the user's own hand.
const HAND = new Set(["Input.dispatchMouseEvent", "Input.dispatchKeyEvent", "Input.insertText"]);

class Failure extends Error {}

const wait = (ms) => new Promise((done) => setTimeout(done, ms));
const cut = (s, n) => (s.length <= n ? s : `${s.slice(0, n)}\n(cut)`);
const listed = (lines) => lines.map((x) => `- ${x}`).join("\n") || "No controls on this page.";
const decimal = (s) => /^\d+$/.test(s || "");

function limited(promise, ms, why = "the page did not answer") {
  let timer;
  return Promise.race([
    promise, new Promise((_, no) => { timer = setTimeout(() => no(new Failure(why)), ms); }),
  ]).finally(() => clearTimeout(timer));
}

function originOf(url) {
  try {
    const u = new URL(url);
    return ["http:", "https:"].includes(u.protocol) && u.hostname ? u.origin : null;
  } catch { return null; }
}

function pageScript() {
  const own = path.join(__dirname, "page.js"); // in the package
  if (fs.existsSync(own)) return fs.readFileSync(own, "utf8");
  const swift = path.join(__dirname, "../../../../app/Sources/colleo-webkit/PageScript.swift");
  return fs.readFileSync(swift, "utf8").split('##"""')[1].split('"""##')[0];
}

// ---- one page of one helper

class Tab {
  constructor(id, session, browser, given = null) {
    Object.assign(this, { id, session, browser, web: null, window: null, bar: null, kept: null, loads: 0, failed: null, notes: [], live: null });
    this.make(given);
  }

  get hidden() { return this.browser.how === HIDDEN; }
  get asleep() { return this.kept !== null; }
  get url() { return (this.kept ? this.kept.url : this.web && !this.web.isDestroyed() && this.web.getURL()) || "about:blank"; }
  get title() { return (this.kept ? this.kept.title : this.web && !this.web.isDestroyed() && this.web.getTitle()) || ""; }

  make(given, kept = null) {
    this.frames = []; // embedded pages in the order they came; the number of one stays its own
    this.main = this.top = null; // where the script lives in the page itself, and that page's frame
    const prefs = {
      session: this.browser.session, sandbox: true, contextIsolation: true, nodeIntegration: false, webviewTag: false,
      disableDialogs: this.hidden, spellcheck: false, backgroundThrottling: !this.hidden, offscreen: this.hidden,
      devTools: true, // else Electron keeps its own debugger out as well
    };
    if (this.hidden) {
      const more = given ? { webContents: given.webContents } : {};
      this.window = new BrowserWindow({ ...SIZE, show: false, frame: false, webPreferences: prefs, ...more });
      this.web = this.window.webContents;
      this.web.setFrameRate(12);
      this.web.setAudioMuted(true);
      this.web.on("paint", (_e, _dirty, image) => this.live && this.live.painted(image));
    } else {
      this.window = this.chrome();
      const view = new WebContentsView({ webPreferences: prefs, ...(given ? { webContents: given.webContents } : {}) });
      this.view = view;
      this.web = view.webContents;
      this.window.contentView.addChildView(view);
      this.lay();
    }
    const w = this.web;
    this.ready = this.browser.how === SIGN_IN ? Promise.resolve() : this.listen(w, kept);
    w.on("did-navigate", (_e, url) => { this.loads += 1; this.failed = null; this.browser.visited(url); this.told(); });
    w.on("did-navigate-in-page", () => this.told());
    w.on("page-title-updated", () => this.told());
    w.on("did-fail-load", (_e, code, why, _url, top) => {
      if (top && code !== -3 && code !== -2) this.failed = /CERT|SSL/.test(why) ? "its certificate is not valid" : why || "no answer"; // -3: replaced by another address
    });
    w.on("render-process-gone", () => { this.failed = "the page crashed"; this.frames = []; this.main = null; });
    w.on("will-frame-navigate", (e) => {
      const scheme = (e.url || "").split(":")[0].toLowerCase();
      if (["http", "https", "about", "blob", "data"].includes(scheme)) return;
      e.preventDefault();
      this.notes.push(`The page tried to open another app (${scheme}). That was not done.`);
    });
    w.on("will-prevent-unload", (e) => e.preventDefault()); // "leave this page?" is answered with yes
    w.setWindowOpenHandler(({ url }) => {
      const scheme = (url || "about:blank").split(":")[0].toLowerCase();
      if (!["http", "https", "about", "blob"].includes(scheme) || this.browser.tabs.length >= MOST_TABS) return { action: "deny" };
      return { action: "allow", outlivesOpener: true, createWindow: (options) => this.browser.newTab(this.session, options).web };
    });
    w.on("destroyed", () => { if (this.web === w && !this.ending) this.browser.close(this); });
    if (!this.hidden) w.on("before-input-event", (e, input) => this.key(e, input));
  }

  // ---- the script in the page, over Electron's own debugger: no port is open for it

  async listen(w, kept) {
    const bug = w.debugger;
    bug.attach("1.3");
    bug.on("message", (_e, method, p, sid) => {
      if (this.web === w) this.heard(method, p, sid || "");
    });
    // An empty page first: nothing can be asked of one that never loaded.
    if (kept) w.navigationHistory.restore({ entries: kept.entries, index: kept.index }).catch(() => {});
    else if (!w.getURL() && !w.isLoading()) await w.loadURL("about:blank").catch(() => {});
    this.top = await bug.sendCommand("Page.getFrameTree").then((r) => r.frameTree.frame.id).catch(() => null);
    await this.enter(w, "");
    await w.debugger.sendCommand("Emulation.setFocusEmulationEnabled", { enabled: this.hidden }).catch(() => {});
  }

  async enter(w, sid) {
    const ask = (method, more = {}) => w.debugger.sendCommand(method, more, sid || undefined);
    try {
      await Promise.all([
        ask("Page.enable"),
        ask("Runtime.enable"),
        ask("Page.addScriptToEvaluateOnNewDocument", { source: this.browser.script, worldName: WORLD, runImmediately: true }),
        ask("Target.setAutoAttach", { autoAttach: true, waitForDebuggerOnStart: true, flatten: true }),
        this.hidden ? ask("Page.setInterceptFileChooserDialog", { enabled: true }) : null,
      ]);
    } catch { /* a page that is already gone */ }
    if (sid) ask("Runtime.runIfWaitingForDebugger").catch(() => {});
  }

  heard(method, p, sid) {
    if (method === "Runtime.executionContextCreated") {
      const c = p.context, frame = c.auxData && c.auxData.frameId;
      if (c.name !== WORLD || !frame) return;
      if (!sid && frame === this.top) { this.main = { sid, ctx: c.id }; return; }
      const f = this.frames.find((x) => x.id === frame);
      if (f) Object.assign(f, { sid, ctx: c.id, gone: false });
      else this.frames.push({ id: frame, sid, ctx: c.id, gone: false });
    } else if (method === "Runtime.executionContextDestroyed") {
      if (this.main && !sid && this.main.ctx === p.executionContextId) this.main = null;
      for (const f of this.frames) if (f.sid === sid && f.ctx === p.executionContextId) f.gone = true;
    } else if (method === "Runtime.executionContextsCleared") {
      if (!sid) this.main = null;
      for (const f of this.frames) if (f.sid === sid) f.gone = true;
    } else if (method === "Page.frameNavigated" && !p.frame.parentId && !sid) {
      this.frames = [];
    } else if (method === "Target.attachedToTarget") {
      this.enter(this.web, p.sessionId);
    } else if (method === "Target.detachedFromTarget") {
      for (const f of this.frames) if (f.sid === p.sessionId) f.gone = true;
    } else if (method === "Page.javascriptDialogOpening" && this.hidden) { // answered already, see disableDialogs
      const text = String(p.message || "").slice(0, 300);
      if (p.type === "alert") this.notes.push(`The page said: ${text}`);
      else if (p.type === "prompt") this.notes.push(`The page asked for a text: ${text} It got no answer.`);
      else if (p.type === "confirm") this.notes.push(`The page asked: ${text} It was answered with Cancel, because nobody could be asked here.`);
    }
  }

  async run(where, body, given) {
    if (!where) throw new Failure("the page did not answer");
    const names = Object.keys(given);
    let r;
    try {
      r = await limited(this.web.debugger.sendCommand("Runtime.callFunctionOn", {
        functionDeclaration: `async function(${names.join(",")}) {${body}\n}`, executionContextId: where.ctx,
        arguments: names.map((n) => ({ value: given[n] })), returnByValue: true, awaitPromise: true,
      }, where.sid || undefined), 60_000);
    } catch (e) {
      throw e instanceof Failure ? e : new Failure("the page did not answer");
    }
    if (r.exceptionDetails) {
      const said = String((r.exceptionDetails.exception || {}).description || r.exceptionDetails.text || "").split("\n")[0];
      throw new Failure(said.replace(/^(?:Uncaught )?(?:\w*(?:Error|Exception): )+/, "") || "the page did not answer");
    }
    return r.result.value ?? null;
  }

  async call(body, given = {}) {
    for (let i = 0; i < 100 && !this.main && this.web; i += 1) await wait(20); // a page that only just came
    return this.run(this.main, body, given);
  }

  async ask(frame, what, ...given) {
    const body = `return colleo.${what}(...JSON.parse(given)) ?? null`, text = JSON.stringify(given);
    if (!frame) return this.call(body, { given: text });
    if (frame.gone) throw new Failure("that element is gone. Look again");
    if (what === "act" || what === "press") { // the keyboard goes to the embedded page first
      const bug = this.web.debugger;
      await bug.sendCommand("DOM.getFrameOwner", { frameId: frame.id })
        .then((o) => bug.sendCommand("DOM.focus", { backendNodeId: o.backendNodeId })).catch(() => {});
    }
    return this.run(frame, body, { given: text });
  }

  async inUse(frame) { // the page embedded in this one whose place has the keyboard
    for (let i = 0; i < 100 && !this.main; i += 1) await wait(20);
    const where = frame || this.main, bug = this.web.debugger, sid = where.sid || undefined;
    const { result } = await bug.sendCommand("Runtime.evaluate", {
      expression: "/^I?FRAME$/.test(document.activeElement?.tagName) ? document.activeElement : null", contextId: where.ctx,
    }, sid);
    if (!result.objectId) return null;
    const { node } = await bug.sendCommand("DOM.describeNode", { objectId: result.objectId }, sid);
    return this.frames.find((f) => f.id === node.frameId && !f.gone) || null;
  }

  async parts() {
    const out = [["", null]];
    for (const [i, f] of [...this.frames].entries()) {
      if (f.gone) continue;
      const s = await this.ask(f, "size").catch(() => null);
      if (s && s[0] > 40 && s[1] > 24) out.push([`f${i + 1}`, f]);
    }
    return out;
  }

  async look() {
    const out = [];
    for (const [prefix, frame] of await this.parts()) {
      try { out.push(...((await this.ask(frame, "look", prefix)) || [])); } catch (e) { if (!frame) throw e; }
    }
    return out;
  }

  async text() {
    const out = [];
    for (const [, frame] of await this.parts()) out.push(await this.ask(frame, "text").catch(() => ""));
    return out.filter(Boolean).join("\n");
  }

  element(ref) { // "@f2e14" is element 14 of the second embedded page
    const m = /^@?(?:f(\d+))?e(\d+)$/.exec(ref);
    if (!m) throw new Failure("that is not an element number");
    if (!m[1]) return [Number(m[2]), null];
    const f = this.frames[Number(m[1]) - 1];
    if (!f) throw new Failure("that element is gone. Look again");
    return [Number(m[2]), f];
  }

  async picture(quality) {
    try {
      if (this.hidden) this.web.startPainting();
      const r = await limited(this.web.debugger.sendCommand("Page.captureScreenshot", { format: "jpeg", quality }), 15_000);
      return Buffer.from(r.data, "base64");
    } catch { throw new Failure("no picture of this page"); }
  }

  // ---- loading

  async open(url) {
    await this.ready;
    const before = this.loads;
    this.failed = null;
    this.web.loadURL(url).catch(() => {}); // did-fail-load says why
    await this.loaded(before);
  }

  async loaded(before) {
    const began = Date.now();
    while (this.web && (this.loads === before || this.web.isLoading())) {
      if (this.failed) {
        const why = this.failed;
        this.failed = null;
        throw new Failure(`The page did not open: ${why}`);
      }
      if (Date.now() - began > (this.loads === before ? 25_000 : 8000)) {
        if (this.loads === before) throw new Failure("The page did not answer in time.");
        break;
      }
      await wait(40);
    }
    if (this.failed) { // it had already stopped loading
      const why = this.failed;
      this.failed = null;
      throw new Failure(`The page did not open: ${why}`);
    }
    // A page without scripts is as full as it gets; the others may still build themselves.
    if (await this.call("return document.scripts.length").catch(() => 1) === 0) return;
    const full = "return document.body ? document.body.innerText.trim().length + document.body.querySelectorAll('input,button,iframe,img').length : 0";
    for (let i = 0; i < 15; i += 1) {
      await wait(120);
      if ((await this.call(full).catch(() => 0)) > 20) break;
    }
  }

  async settle(before) { // after a click or a key: a page it opened is waited for
    for (let i = 0; i < 5; i += 1) {
      await wait(60);
      if (!this.web) return;
      if (this.web.isLoadingMainFrame() || this.loads !== before) { await this.loaded(before); return; }
    }
  }

  // ---- in use, quiet, or asleep

  async life(state) {
    await this.web.debugger.sendCommand("Page.setWebLifecycleState", { state }).catch(() => {});
  }

  async quiet() { // nobody uses it for the moment: it is not drawn, and its work stops
    if (this.asleep || !this.hidden || !this.web || this.live) return;
    this.web.stopPainting();
    this.still = true;
    await this.life("frozen");
  }

  async sleep() {
    if (this.asleep || !this.hidden || this.live) return;
    await this.wake();
    // What was typed and not sent stays.
    const typed = "return [...document.querySelectorAll('input,textarea')].some((e) => !/^(hidden|submit|button|checkbox|radio|image|reset)$/.test(e.type) && e.value && e.value !== e.defaultValue)";
    if ((await this.call(typed).catch(() => true)) !== false) { await this.quiet(); return; }
    const h = this.web.navigationHistory;
    this.kept = { url: this.url, title: this.title, entries: h.getAllEntries(), index: h.getActiveIndex() };
    this.end();
  }

  async wake() {
    if (this.kept) {
      const kept = this.kept, before = this.loads;
      this.kept = null;
      if (kept.entries.length) {
        this.make(null, kept);
        await this.ready;
        await this.loaded(before);
      } else this.make(null);
    }
    await this.ready;
    if (this.still) {
      this.still = false;
      this.web.startPainting();
      await this.life("active");
      await this.web.debugger.sendCommand("Emulation.setFocusEmulationEnabled", { enabled: true }).catch(() => {});
    }
  }

  end() {
    this.ending = true;
    const { window, web } = this;
    this.web = this.window = this.main = null;
    this.frames = [];
    if (this.live) this.live.over();
    if (web && !web.isDestroyed()) web.close();
    if (window && !window.isDestroyed()) window.destroy();
    this.ending = false;
  }

  // ---- the window a person uses

  chrome() {
    const w = new BaseWindow({ ...SIZE, title: "Colleo Browser", icon: path.join(__dirname, "icon.ico") });
    w.setMenu(null);
    const bar = this.bar = new WebContentsView({ webPreferences: { preload: path.join(__dirname, "browser-bar.js"), sandbox: true, contextIsolation: true } });
    bar.webContents.loadFile(path.join(__dirname, "browser-bar.html"));
    bar.webContents.on("did-finish-load", () => this.told());
    w.contentView.addChildView(bar);
    w.on("resize", () => this.lay());
    w.on("close", (e) => { if (this.window === w) { e.preventDefault(); this.browser.windowClosed(this); } });
    return w;
  }

  lay() {
    const [width, height] = this.window.getContentSize();
    this.bar.setBounds({ x: 0, y: 0, width, height: BAR });
    this.view.setBounds({ x: 0, y: BAR, width, height: Math.max(0, height - BAR) });
  }

  told() {
    if (this.hidden || !this.window || !this.bar) return;
    this.window.setTitle(this.title || "Colleo Browser");
    const h = this.web.navigationHistory;
    this.bar.webContents.send("at", { url: this.url === "about:blank" ? "" : this.url, back: h.canGoBack(), forward: h.canGoForward() });
  }

  does(what, text) {
    const h = this.web.navigationHistory;
    if (what === "back") h.goBack();
    else if (what === "forward") h.goForward();
    else if (what === "reload") this.web.reload();
    else if (what === "go") {
      const t = String(text || "").trim(), url = t.includes("://") ? t : `https://${t}`;
      if (originOf(url)) { this.web.loadURL(url).catch(() => {}); this.web.focus(); }
    }
  }

  key(e, input) {
    if (input.type !== "keyDown" || !input.control || input.alt) return;
    const what = input.key.toLowerCase();
    if (what === "w") this.browser.windowClosed(this);
    else if (what === "l") { this.bar.webContents.focus(); this.bar.webContents.send("type"); }
    else if (what === "r") this.web.reload();
    else return;
    e.preventDefault();
  }
}

// ---- every helper's tabs

class Browser {
  constructor(how, store, folder) {
    Object.assign(this, { how, folder, script: pageScript(), tabs: [], current: new Map(), made: 0, soon: null, leaving: false });
    try {
      this.origins = JSON.parse(fs.readFileSync(path.join(folder, "origins.json"), "utf8")).map(String);
    } catch { this.origins = []; }
    const s = this.session = sessions.fromPath(path.join(folder, "webkit", store));
    s.setUserAgent(s.getUserAgent().replace(/ (?:Electron|colleo|Colleo)\/\S+/g, ""));
    s.setPermissionRequestHandler((_w, _what, answer) => answer(false));
    s.setPermissionCheckHandler(() => false);
    s.setSpellCheckerEnabled(false);
    s.on("will-download", (e, item, web) => {
      e.preventDefault();
      const t = this.tabs.find((x) => x.web === web);
      if (!t) return;
      t.notes.push(`That address is a file to download (${item.getFilename() || "unknown"}). Files are not downloaded here.`);
      t.failed = "it is a file to download, and files are not downloaded here";
    });
    s.cookies.on("changed", () => this.changed());
  }

  write(name, value) {
    fs.writeFileSync(path.join(this.folder, name), JSON.stringify(value), { mode: 0o600 });
  }

  visited(url) {
    const o = originOf(url);
    if (!o || this.origins[0] === o) return;
    this.origins = [o, ...this.origins.filter((x) => x !== o)].slice(0, 150);
    this.write("origins.json", this.origins);
  }

  newTab(session, given = null) {
    if (this.tabs.length >= MOST_TABS) return null;
    this.made += 1;
    const t = new Tab(`t${this.made}`, session, this, given);
    this.tabs.push(t);
    this.current.set(session, t.id);
    return t;
  }

  close(t) {
    if (!this.tabs.includes(t)) return;
    this.tabs = this.tabs.filter((x) => x !== t);
    if (this.current.get(t.session) === t.id) this.current.set(t.session, this.tabs.findLast((x) => x.session === t.session)?.id);
    t.end();
  }

  windowClosed(t) { // with the last window the browser ends; helpers can start it again without one
    this.close(t);
    if (!this.tabs.length) this.leave();
  }

  async leave() {
    if (this.leaving) return;
    this.leaving = true;
    setTimeout(() => app.exit(0), 3000); // what was kept before then stays
    await this.remember().catch(() => {});
    await this.session.cookies.flushStore().catch(() => {});
    this.session.flushStorageData();
    app.exit(0);
  }

  async tab(session) {
    const t = this.tabs.find((x) => x.session === session && x.id === this.current.get(session));
    if (!t) throw new Failure("No page is open yet. Begin with: open URL");
    await t.wake();
    return t;
  }

  async run(session, argv) {
    const [verb, ...rest] = argv, first = rest[0];
    if (verb === "open" && first) {
      const t = await this.tab(session).catch(() => this.newTab(session));
      if (!t) throw new Failure("Too many pages are open. Close one first.");
      await t.open(first);
      return [await this.page(t)];
    }
    if (verb === "read") {
      const urls = [];
      let most = 9000;
      for (let i = 0; i < rest.length; i += 1) {
        if (rest[i] === "--max-chars") { i += 1; most = Number(rest[i]) || most; } else urls.push(rest[i]);
      }
      return [urls.length ? await this.read(urls, most, session) : cut(await (await this.tab(session)).text(), most)];
    }
    if (verb === "snapshot" && first === "find") {
      const t = await this.tab(session), what = rest.slice(1).join(" ").toLowerCase();
      const hits = [...(await t.look()), ...(await t.text()).split("\n")].filter((x) => x.toLowerCase().includes(what));
      return [hits.slice(0, 40).map((x) => cut(x, 400)).join("\n") || "Not on this page."];
    }
    if (verb === "snapshot") return [listed(await (await this.tab(session)).look())];
    if (verb === "wait" && first) {
      const t = await this.tab(session);
      if (decimal(first)) { await wait(Math.min(Number(first), 15_000)); return ["✓"]; }
      const what = first.replace(/^--text=/, "").toLowerCase(), end = Date.now() + 15_000;
      while (!(await t.text()).toLowerCase().includes(what)) {
        if (Date.now() > end) throw new Failure("That text did not appear within 15 seconds.");
        await wait(200);
      }
      return ["✓ It is there."];
    }
    if (verb === "scroll" && first) {
      const px = decimal(rest[1]) ? Number(rest[1]) : 700, t = await this.tab(session);
      const at = await t.ask(null, "scroll", first === "up" ? -px : px);
      await wait(150); // more may load now
      return [`✓ ${at}`];
    }
    if (["back", "forward", "reload"].includes(verb)) {
      const t = await this.tab(session), before = t.loads, h = t.web.navigationHistory;
      if ((verb === "back" && !(h.canGoBack() && h.getEntryAtIndex(h.getActiveIndex() - 1)?.url !== "about:blank")) || (verb === "forward" && !h.canGoForward())) {
        throw new Failure("There is no page to go to.");
      }
      if (verb === "back") h.goBack(); else if (verb === "forward") h.goForward(); else t.web.reload();
      await t.settle(before);
      return [await this.page(t)];
    }
    if (verb === "tab" && first === "list") {
      const now = this.current.get(session), mine = this.tabs.filter((t) => t.session === session);
      const tabs = mine.map((t) => ({ tabId: t.id, targetId: t.id, title: t.title, url: t.url, active: t.id === now, openedBySession: true }));
      return [mine.map((t) => `${t.id === now ? "→" : " "} [${t.id}] ${t.title} - ${t.url}`).join("\n") || "No page is open.", { tabs }];
    }
    if (verb === "tab" && first === "close") { this.close(await this.tab(session)); return ["✓ Closed."]; }
    if (verb === "tab" && first) {
      if (!this.tabs.some((t) => t.session === session && t.id === first)) throw new Failure(`There is no tab ${first}.`);
      this.current.set(session, first);
      return [await this.page(await this.tab(session))];
    }
    if (verb === "press" && first) return [await this.act(session, async (t) => t.ask(await this.focused(t), "press", first))];
    if (["click", "fill", "select", "check", "uncheck"].includes(verb) && first) {
      return [await this.act(session, async (t) => { const [n, f] = t.element(first); await t.ask(f, "act", verb, n, rest[1] ?? ""); })];
    }
    if (verb === "get" && first) return ["", await this.get(first, rest, session)];
    if (verb === "screenshot" && first) {
      const i = rest.indexOf("--screenshot-quality"), q = i > 0 && decimal(rest[i + 1]) ? Number(rest[i + 1]) : 75;
      fs.writeFileSync(first, await (await this.tab(session)).picture(q));
      return ["✓"];
    }
    if (verb === "close") { for (const t of this.tabs.filter((x) => x.session === session)) this.close(t); return ["✓"]; }
    if (verb === "quiet") { for (const t of this.tabs) await t.quiet(); return [""]; }
    if (verb === "sleep") { for (const t of this.tabs.filter((x) => x.session === session)) await t.sleep(); return [""]; }
    throw new Failure("that is not a browser step");
  }

  async get(what, rest, session) {
    const t = await this.tab(session);
    if (what === "url") return { url: t.url };
    if (what === "title") return { title: t.title };
    if (what === "facts") { const [n, f] = t.element(rest[1] || ""); return { facts: (await t.ask(f, "facts", n)) || {} }; }
    if (what === "focus-facts") return { facts: (await t.ask(await this.focused(t), "facts", 0)) || {} };
    throw new Failure("that is not a browser step");
  }

  async focused(t) { // the embedded page that has the keyboard; null is the page itself
    let at = null;
    for (let deep = 0; deep < 8; deep += 1) {
      const next = await t.inUse(at).catch(() => null);
      if (!next) return at;
      at = next;
    }
    return at;
  }

  async act(session, what) { // does something, then says what is different
    const t = await this.tab(session), before = new Set(await t.look()), loads = t.loads, had = this.tabs.length;
    await what(t);
    await t.settle(loads);
    const last = this.tabs.at(-1);
    if (this.tabs.length > had && last.session === session && last !== t) {
      await last.ready;
      await last.loaded(0);
      return `${this.notes(t)}It opened in a new tab, ${last.id}.\n${await this.page(last)}`;
    }
    if (!this.tabs.includes(t)) return "✓ The page closed itself.";
    if (t.loads !== loads) return this.notes(t) + await this.page(t);
    const fresh = (await t.look()).filter((x) => !before.has(x));
    return `✓\n${this.notes(t)}${fresh.length ? `changes:\n${fresh.map((x) => `+ ${x}`).join("\n")}` : "No control changed."}`;
  }

  notes(t) {
    const said = t.notes.slice(-5);
    t.notes = [];
    return said.map((x) => `${x}\n`).join("");
  }

  async page(t) {
    const lines = await t.look();
    return `✓ ${cut(t.title, 200)}\n  ${cut(t.url, 500)}\n${this.notes(t)}${listed(lines)}`;
  }

  async read(urls, most, session) { // several pages at once, in tabs that close again
    const back = this.current.get(session), reading = urls.map((u) => [u, this.newTab(session)]);
    this.current.set(session, back);
    const out = await Promise.all(reading.map(async ([u, t]) => {
      if (!t) return `## ${u}\nToo many pages are open.`;
      try {
        await t.open(u);
        return `## ${u}\n${t.title}\n${cut(await t.text(), most)}`;
      } catch (e) { return `## ${u}\n${e.message}`; }
    }));
    for (const [, t] of reading) if (t) this.close(t);
    this.current.set(session, back);
    return out.join("\n\n");
  }

  // ---- sign-ins, for the bridge and across starts

  /** Runs on an empty page of each address. Nothing is asked of the website. */
  async at(origins, body, given) {
    const w = new BrowserWindow({ show: false, webPreferences: { session: this.session, sandbox: true, contextIsolation: true } });
    const bug = w.webContents.debugger, out = new Map();
    try {
      bug.attach("1.3");
      bug.on("message", (_e, method, p) => {
        if (method !== "Fetch.requestPaused") return;
        bug.sendCommand("Fetch.fulfillRequest", {
          requestId: p.requestId, responseCode: 200, responseHeaders: [{ name: "Content-Type", value: "text/html" }],
          body: Buffer.from("<!doctype html>").toString("base64"),
        }).catch(() => {});
      });
      await bug.sendCommand("Fetch.enable", { patterns: [{ urlPattern: "*" }] });
      for (const o of origins) {
        try {
          await limited(w.loadURL(`${o}/`), 5000);
          const { result, exceptionDetails } = await limited(bug.sendCommand("Runtime.evaluate", {
            expression: `(async (kept) => {${body}})(${JSON.stringify(given[o] ?? null)})`, awaitPromise: true, returnByValue: true,
          }), 20_000);
          if (!exceptionDetails) out.set(o, result.value);
        } catch { /* that address keeps nothing we can read */ }
      }
    } finally { w.destroy(); }
    return out;
  }

  async dump(script, only) {
    const storage = {};
    for (const [o, s] of await this.at(only || this.origins, `return await ${script.trim()}.dump()`, {})) if (s) storage[o] = s;
    return { cookies: (await this.session.cookies.get({})).map(neutral), storage };
  }

  async load(data, script) { // without `drop` the cookies become exactly these; else only those in it go
    const cookies = data.cookies || [], key = (...x) => JSON.stringify(x);
    const keep = new Set(cookies.map((c) => key(c.name, c.domain || host(c.url), c.path)));
    const drop = data.drop ? new Set(data.drop.map((x) => key(...x))) : null;
    for (const c of await this.session.cookies.get({})) {
      const who = key(c.name, c.domain, c.path);
      if (drop ? drop.has(who) : !keep.has(who)) await this.session.cookies.remove(address(c), c.name).catch(() => {});
    }
    await this.put(cookies);
    const places = Object.keys(data.storage || {}).filter(originOf);
    await this.at(places, `return await ${script.trim()}.load(kept)`, data.storage || {});
    this.origins.push(...places.filter((o) => !this.origins.includes(o)));
    this.write("origins.json", this.origins);
  }

  changed() { // sign-ins "until the browser closes" would be lost each time it closes to save memory
    clearTimeout(this.soon);
    this.soon = setTimeout(() => this.remember().catch(() => {}), 500);
  }

  async remember() {
    const left = (await this.session.cookies.get({})).map(neutral).filter((c) => !("expires" in c));
    if (left.length) this.write("webkit-session.json", left);
    else fs.rmSync(path.join(this.folder, "webkit-session.json"), { force: true });
  }

  async recall() {
    let kept;
    try { kept = JSON.parse(fs.readFileSync(path.join(this.folder, "webkit-session.json"), "utf8")); } catch { return; }
    await this.put(kept);
  }

  async put(cookies) {
    let done = 0;
    for (const c of cookies) {
      const at = c.domain || host(c.url);
      if (typeof c.name !== "string" || typeof c.value !== "string" || !at) continue;
      const k = {
        url: `${c.secure ? "https" : "http"}://${at.replace(/^\./, "")}${c.path || "/"}`, name: c.name, value: c.value, path: c.path || "/",
        secure: c.secure === true, httpOnly: c.httpOnly === true,
        sameSite: { Lax: "lax", Strict: "strict", None: "no_restriction" }[c.sameSite] || "unspecified",
      };
      if (c.domain) k.domain = c.domain; // without one it belongs to that very host
      if (typeof c.expires === "number") k.expirationDate = c.expires;
      try { await this.session.cookies.set(k); done += 1; } catch { /* the others still come */ }
    }
    return done;
  }
}

const host = (url) => { try { return new URL(url).hostname; } catch { return ""; } };
const address = (c) => `${c.secure ? "https" : "http"}://${c.domain.replace(/^\./, "")}${c.path}`;

function neutral(c) { // the same shape as in src/colleo/browser/bridge.py
  const out = { name: c.name, value: c.value, path: c.path, secure: !!c.secure, httpOnly: !!c.httpOnly };
  if (c.hostOnly) out.url = address(c); else out.domain = c.domain.startsWith(".") ? c.domain : `.${c.domain}`;
  if (c.expirationDate) out.expires = Math.trunc(c.expirationDate);
  const same = { lax: "Lax", strict: "Strict" }[c.sameSite];
  if (same || c.secure) out.sameSite = same || "None";
  return out;
}

// ---- the page on the stage of the app, live, while somebody looks

class Live {
  constructor(tab, send) {
    Object.assign(this, { tab, send, due: true, last: null, at: 0 });
    tab.live = this;
    tab.web.startPainting();
    tab.web.invalidate();
  }

  painted(image) { this.last = image; this.give(); }

  give() { // the next picture comes only after the one before was taken
    const rest = this.at + PICTURE_MS - Date.now();
    if (!this.due || !this.last || this.later) return;
    if (rest > 0) { this.later = setTimeout(() => { this.later = null; this.give(); }, rest); return; }
    const image = this.last, { width, height } = image.getSize();
    this.last = null;
    if (!width) return;
    this.due = false;
    this.at = Date.now();
    this.send({ jpeg: image.toJPEG(65).toString("base64"), width: SIZE.width, height: Math.round(SIZE.width * height / width) });
  }

  heard(m) {
    if (m.next) { this.due = true; this.give(); }
    if (HAND.has(m.method) && this.tab.web) this.tab.web.debugger.sendCommand(m.method, m.params || {}).catch(() => {});
  }

  over() {
    clearTimeout(this.later);
    if (this.tab.live === this) this.tab.live = null;
    this.send(null);
  }
}

// ---- one JSON line in, one out, per connection

async function answer(browser, r) {
  if (r.leave) { setTimeout(() => browser.leave(), 0); return { success: true }; }
  if (browser.how === SIGN_IN) return { success: false, error: "the user is signing in" }; // nobody steers it meanwhile
  try {
    if (Array.isArray(r.cookies)) return { success: true, data: { count: await browser.put(r.cookies) } };
    if (typeof r.dump === "string") return { success: true, data: await browser.dump(r.dump, r.only) };
    if (r.load && typeof r.script === "string") { await browser.load(r.load, r.script); return { success: true }; }
    const [text, data = {}] = await browser.run(String(r.session || ""), (r.argv || []).map(String));
    return { success: true, text, data };
  } catch (e) {
    if (!(e instanceof Failure) && process.env.COLLEO_UI_DEBUG) process.stderr.write(`${e.stack}\n`);
    return { success: false, error: e.message };
  }
}

function listen(browser, ready) {
  const token = crypto.randomBytes(32).toString("hex"), same = Buffer.from(token);
  const server = net.createServer((socket) => {
    let had = Buffer.alloc(0), known = false, busy = false, live = null;
    const send = (value) => (value === null ? socket.end() : !socket.destroyed && socket.write(`${JSON.stringify(value)}\n`));
    const line = async (text) => {
      if (!known) {
        const said = Buffer.from(text.trim());
        known = said.length === same.length && crypto.timingSafeEqual(said, same);
        if (!known) socket.destroy();
        return;
      }
      let r;
      try { r = JSON.parse(text); } catch { socket.destroy(); return; }
      if (!r || typeof r !== "object") { socket.destroy(); return; }
      if (live) { live.heard(r); return; }
      if (busy) return;
      busy = true;
      if (r.live !== undefined && browser.how === HIDDEN) {
        try { live = new Live(await browser.tab(String(r.live)), send); } catch { socket.end(); }
        return;
      }
      send(await answer(browser, r));
      socket.end();
    };
    setTimeout(() => { if (!known) socket.destroy(); }, 10_000).unref();
    socket.on("error", () => {});
    socket.on("close", () => live && live.over());
    socket.on("data", (more) => {
      had = Buffer.concat([had, more]);
      if (!known && had.length > 4096 && had.subarray(0, 4096).indexOf(10) < 0) { socket.destroy(); return; }
      for (let i = had.indexOf(10); i >= 0; i = had.indexOf(10)) {
        const text = had.subarray(0, i).toString("utf8");
        had = had.subarray(i + 1);
        line(text);
      }
    });
  });
  server.listen(0, "127.0.0.1", () => {
    const file = path.join(browser.folder, "webkit.sock"), part = `${file}.${process.pid}`;
    fs.writeFileSync(part, JSON.stringify({ port: server.address().port, token }), { mode: 0o600 });
    fs.renameSync(part, file);
    ready();
  });
}

function main() {
  const given = process.argv.slice(process.argv.indexOf("--light-browser") + 1), options = {}, addresses = [];
  while (given.length) {
    const a = given.shift();
    if (["--folder", "--store", "--how"].includes(a)) options[a.slice(2)] = given.shift(); else if (!a.startsWith("-")) addresses.push(a);
  }
  const { folder, how, store } = options;
  if (!/^[0-9A-Fa-f-]{36}$/.test(store || "") || !folder || ![HIDDEN, "shown", SIGN_IN].includes(how)) {
    process.stderr.write("error: --folder, --store and --how are needed\n");
    app.exit(2);
    return;
  }
  app.setPath("userData", path.join(folder, "webkit", "program"));
  app.setAppUserModelId("ai.colleo.browser");
  // Nothing of Chromium's own goes to the network.
  for (const off of ["disable-component-update", "disable-background-networking", "disable-domain-reliability", "no-pings"]) app.commandLine.appendSwitch(off);
  if (how === HIDDEN) app.disableHardwareAcceleration();
  Menu.setApplicationMenu(null);
  app.on("window-all-closed", () => {});
  process.on("SIGTERM", () => browser && browser.leave());
  let browser = null;
  app.whenReady().then(async () => {
    browser = new Browser(how, store, folder);
    ipcMain.on("bar", (e, what, text) => browser.tabs.find((t) => t.bar && t.bar.webContents === e.sender)?.does(what, text));
    await browser.recall();
    if (how !== HIDDEN) {
      for (const a of addresses.length ? addresses : ["about:blank"]) {
        const t = browser.newTab("user");
        if (t) t.ready.then(() => t.web.loadURL(originOf(a) ? a : "about:blank").catch(() => {}));
      }
    }
    listen(browser, () => process.stdout.write("ready\n"));
  });
}

module.exports = { main };
