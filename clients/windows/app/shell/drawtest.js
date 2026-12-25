"use strict";
// Colleo.exe --draw-test: which kinds of window can be seen on this computer.
// It opens small ones of each kind, one after the other, asks Windows about
// each (../drawtest.py) and writes what it found into a file. Nothing else of
// Colleo runs, and nothing is sent.

const { spawn } = require("node:child_process");
const { createInterface } = require("node:readline");
const fs = require("node:fs");
const path = require("node:path");
const { app, BrowserWindow, screen, session } = require("electron");
const { quiet, noWordLists } = require("./quiet");

const SIZE = { width: 240, height: 160 };
const FIRST = "#ff00ff", THEN = "#00ff00"; // a second picture: some ways to lose it only show then
const wait = (ms) => new Promise((done) => setTimeout(done, ms));
const card = `<!doctype html><style>html,body{margin:0;height:100%;background:transparent}
  i{position:fixed;inset:40px;background:${FIRST}}</style><i></i>`;

// name -> [see-through, what is done to it before it is shown]
const KINDS = {
  "opaque, no frame": [false, () => {}],
  "opaque, cut to a shape (--no-transparency)": [false, (w) => w.setShape([{ x: 40, y: 40, width: 160, height: 80 }])],
  "see-through": [true, () => {}],
  "see-through, lets clicks through": [true, (w) => w.setIgnoreMouseEvents(true)],
  "see-through, let clicks through and takes them again": [true, (w) => { w.setIgnoreMouseEvents(true); w.setIgnoreMouseEvents(false); }],
  "see-through, setOpacity(1)": [true, (w) => w.setOpacity(1)],
  "see-through, lets clicks through, setOpacity(1)": [true, (w) => { w.setIgnoreMouseEvents(true); w.setOpacity(1); }],
  "see-through, as Colleo makes its windows": [true, (w, soft) => w.setIgnoreMouseEvents(!soft)],
  "see-through, kept out of captures (must be missing)": [true, (w) => w.setContentProtection(true)],
};

const near = (rgb, hex) => Array.isArray(rgb) && rgb.every((v, i) => Math.abs(v - parseInt(hex.slice(1 + 2 * i, 3 + 2 * i), 16)) < 40);

function verdict(first, then) {
  if (!Array.isArray(first?.middle) || !Array.isArray(then?.middle)) return "not known here";
  if (near(then.middle, THEN)) return "SEEN";
  return near(first.middle, FIRST) || near(then.middle, FIRST) ? "STUCK on its first picture" : "NOT SEEN";
}

async function main(python) {
  const said = process.argv.find((a) => a.startsWith("--draw-test="))?.slice(12);
  app.setPath("userData", fs.mkdtempSync(path.join(app.getPath("temp"), "colleo-draw-")));
  app.on("window-all-closed", () => {});
  quiet();
  await app.whenReady();
  for (const s of [session.defaultSession, session.fromPartition("draw")]) noWordLists(s);
  const file = said || path.join(app.getPath("temp"), "colleo-draw-test.txt");
  const [program, script] = python("drawtest.py");
  const eye = spawn(program, ["-I", "-B", "-X", "utf8", script], { stdio: ["pipe", "pipe", "inherit"], windowsHide: true });
  const answers = [];
  eye.on("error", () => answers.splice(0).forEach((done) => done({})));
  eye.on("exit", () => answers.splice(0).forEach((done) => done({})));
  eye.stdin.on("error", () => {});
  createInterface({ input: eye.stdout }).on("line", (line) => answers.shift()?.(JSON.parse(line)));
  const look = (w) => new Promise((done) => {
    const b = w.getBounds(), at = (x, y) => (process.platform === "win32" ? screen.dipToScreenPoint({ x, y }) : { x, y });
    answers.push(done);
    eye.stdin.write(JSON.stringify({
      window: String(w.getNativeWindowHandle().readUInt32LE(0)),
      middle: at(b.x + SIZE.width / 2, b.y + SIZE.height / 2), corner: at(b.x + 10, b.y + 10),
    }) + "\n");
    setTimeout(() => done({}), 5000);
  });
  await wait(1500); // the graphics process has said by then how it draws
  const card_ = String(app.getGPUFeatureStatus().gpu_compositing), soft = !card_.startsWith("enabled");
  const lines = [
    `Colleo ${app.getVersion()}, Electron ${process.versions.electron}, ${process.getSystemVersion()}, ${process.env.SESSIONNAME || "no session name"}`,
    `gpu_compositing: ${card_}`, `features: ${JSON.stringify(app.getGPUFeatureStatus())}`,
    `card: ${JSON.stringify((await app.getGPUInfo("basic").catch((e) => String(e))).gpuDevice)}`,
    `displays: ${JSON.stringify(screen.getAllDisplays().map((d) => [d.bounds, d.scaleFactor]))}`, "",
  ];
  const area = screen.getPrimaryDisplay().workArea;
  for (const [name, [clear, prepare]] of Object.entries(KINDS)) {
    const w = new BrowserWindow({
      ...SIZE, x: area.x + 80, y: area.y + 80, show: false, frame: false, transparent: clear, hasShadow: false, resizable: false,
      backgroundColor: clear ? "#00000000" : "#202020", skipTaskbar: true, focusable: false, alwaysOnTop: true, roundedCorners: false,
      thickFrame: false, webPreferences: { sandbox: true, contextIsolation: true, backgroundThrottling: false, spellcheck: false, partition: "draw" },
    });
    let first, then;
    try {
      const before = await look(w);
      prepare(w, soft);
      await w.loadURL(`data:text/html,${encodeURIComponent(card)}`);
      w.showInactive();
      await wait(700);
      first = await look(w);
      await w.webContents.executeJavaScript(`document.querySelector("i").style.background = "${THEN}"; 0`);
      await wait(500);
      then = await look(w);
      const visible = verdict(first, then);
      lines.push(`${visible.padEnd(10)} ${name}`, `    opacity ${w.getOpacity()}; before ${JSON.stringify(before)}`, `    first  ${JSON.stringify(first)}`, `    then   ${JSON.stringify(then)}`);
    } catch (e) {
      lines.push(`FAILED     ${name}: ${e.message}`);
    }
    w.destroy();
    fs.writeFileSync(file, lines.join("\n") + "\n");
    await wait(150);
  }
  lines.push("", "done");
  fs.writeFileSync(file, lines.join("\n") + "\n");
  process.stdout.write(lines.join("\n") + "\n");
  eye.stdin.end();
  app.exit(0);
}

module.exports = { main, verdict };
