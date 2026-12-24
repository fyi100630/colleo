"use strict";
// Draws the pictures Windows wants from the app's SVGs: run it again when one
// of them changes, `node clients/windows/packaging/icons.cjs` (needs Playwright).
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require("playwright");

const UI = path.join(__dirname, "../../linux/app/ui");
const OUT = path.join(__dirname, "../app/shell");
const SIZES = [16, 20, 24, 32, 40, 48, 64, 256];

// An .ico of PNGs, which Windows reads since Vista.
function ico(pictures) {
  const head = Buffer.alloc(6 + 16 * pictures.length);
  head.writeUInt16LE(1, 2);
  head.writeUInt16LE(pictures.length, 4);
  let at = head.length;
  pictures.forEach(([size, png], i) => {
    const e = 6 + 16 * i;
    head.writeUInt8(size % 256, e);
    head.writeUInt8(size % 256, e + 1);
    head.writeUInt16LE(1, e + 4);
    head.writeUInt16LE(32, e + 6);
    head.writeUInt32LE(png.length, e + 8);
    head.writeUInt32LE(at, e + 12);
    at += png.length;
  });
  return Buffer.concat([head, ...pictures.map((p) => p[1])]);
}

(async () => {
  const browser = await chromium.launch();
  const page = await browser.newPage();
  const draw = async (svg, size, color) => {
    await page.setViewportSize({ width: size, height: size });
    const text = fs.readFileSync(path.join(UI, svg), "utf8");
    await page.setContent(`<body style="margin:0;color:${color}">${text}</body>`);
    await page.evaluate(([n, c]) => {
      const e = document.querySelector("svg");
      e.setAttribute("width", n); e.setAttribute("height", n); e.style.display = "block";
      // GNOME paints a symbolic icon in one colour, whatever it says itself.
      if (c) for (const x of e.querySelectorAll("*")) for (const k of ["fill", "stroke"]) if (x.getAttribute(k) && x.getAttribute(k) !== "none") x.setAttribute(k, c);
    }, [size, color]);
    return page.screenshot({ omitBackground: true });
  };
  const write = async (name, svg, color) => {
    const all = [];
    for (const size of SIZES) all.push([size, await draw(svg, size, color)]);
    fs.writeFileSync(path.join(OUT, `${name}.ico`), ico(all));
    return all;
  };
  fs.mkdirSync(path.join(OUT, "tray"), { recursive: true });
  const app = await write("icon", "icon.svg", "");
  fs.writeFileSync(path.join(OUT, "icon.png"), app.at(-1)[1]);
  for (const mode of ["auto", "asks"]) {
    for (const [taskbar, color] of [["light", "#1b1b1b"], ["dark", "#ffffff"]]) {
      const all = await write(`tray/${mode}-${taskbar}`, `tray/colleo-${mode}-symbolic.svg`, color);
      fs.writeFileSync(path.join(OUT, `tray/${mode}-${taskbar}.png`), all[3][1]);
    }
  }
  const busy = await write("tray/working", "tray/colleo-working.svg", "");
  fs.writeFileSync(path.join(OUT, "tray/working.png"), busy[3][1]);
  await browser.close();
})();
