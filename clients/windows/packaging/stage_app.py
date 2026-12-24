"""Puts the app together: stage_app.py OUT VERSION [CACHE]. Runs on any system.

OUT gets Electron as Colleo.exe, with Colleo's icon and name in it, and in
resources/app the shell (clients/windows/app/shell), the app's Python and the
Ubuntu app's shared modules and pages. Every download is pinned by its checksum.

Electron: the windows, see-through and above others, with the browser engine
inside, so that Windows 10 needs nothing installed first (WebView2 is not on
every one). MIT; checked against the SHASUMS256.txt of its release.
resedit and pe-library: only here, to write the icon and the name; MIT.
"""

import base64
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

ELECTRON = "45.8.2"
ELECTRON_SHA256 = "995589212d0daceb6e37e828dcc565765c343aba9bf2b7acbc4f912c8b1be3b3"
TOOLS = {
    "resedit": ("3.1.1", "YP6HNcXm2VIZN9Fl2iq8En3RpEfBFtKY2lKd1HLpnwjokr6nk39pnTO5Eby8OeQVjhRI4qZeUt4brWf43K/EGg=="),
    "pe-library": ("2.0.3", "+iR+uRyBpBfhnxgP2ia1hh1rQ2Gu+TzCV75E0nSql/pWGQw/BwY2QUaOWX8/qIsrQiqVdYaOIIYRfrBuRu4PXw=="),
}
ROOT = Path(__file__).resolve().parents[3]
LINUX, WINDOWS = ROOT / "clients/linux/app", ROOT / "clients/windows/app"
# Only the Ubuntu app itself needs these.
NOT_SHARED = {"colleo_app.py", "desktop.py", "light_browser.py"}
# Off: running the program as plain Node, or with someone's Node options or debugger (electronjs.org, "Fuses").
FUSES = {"RunAsNode": 0, "EnableNodeOptionsEnvironmentVariable": 2, "EnableNodeCliInspectArguments": 3}
SENTINEL = b"dL7pKGdnNz796PbbjQWNKmHXBZaB9tsX"
SKIP = shutil.ignore_patterns("__pycache__", "*.pyc")


def fetch(url, digest, to, kind="sha256"):
    if not to.is_file():
        with urllib.request.urlopen(url, timeout=120) as r, to.open("wb") as f:
            shutil.copyfileobj(r, f)
    h = hashlib.new(kind, to.read_bytes())
    if digest not in (h.hexdigest(), base64.b64encode(h.digest()).decode()):
        to.unlink()
        raise SystemExit(f"{url} is not the file that was pinned")
    return to


def fuses(data):
    """The program with its fuses set. A byte each after the sentinel, a version and a count: "0" off, "1" on."""
    at = data.find(SENTINEL)
    if at < 0 or data.find(SENTINEL, at + 1) >= 0:
        raise SystemExit("Electron's fuses are not where they were")
    start = at + len(SENTINEL)
    version, count = data[start], data[start + 1]
    if version != 1 or count <= max(FUSES.values()):
        raise SystemExit("Electron's fuses have another form now")
    out = bytearray(data)
    for n in FUSES.values():
        if out[start + 2 + n] not in b"01":
            raise SystemExit("a fuse of Electron's is gone")
        out[start + 2 + n] = ord("0")
    return bytes(out)


def app(to, version):
    """resources/app: the shell, and below it the Python."""
    shutil.copytree(WINDOWS / "shell", to, ignore=SKIP)
    # What Colleo Browser runs in its pages is the Mac program's, out of its Swift file.
    swift = (ROOT / "app/Sources/colleo-webkit/PageScript.swift").read_text(encoding="utf-8")
    page = swift.split('##"""', 1)[1].rsplit('"""##', 1)[0]
    if "globalThis.colleo = " not in page:
        raise SystemExit("PageScript.swift holds no script")
    (to / "page.js").write_text(page, encoding="utf-8")
    package = json.loads((to / "package.json").read_text(encoding="utf-8"))
    (to / "package.json").write_text(json.dumps({**package, "version": version}, indent=2), encoding="utf-8")
    own = to / "app"
    own.mkdir()
    for f in (*WINDOWS.glob("*.py"), *WINDOWS.glob("*.ps1")):
        shutil.copy(f, own)
    for folder in ("ui", "lang"):
        shutil.copytree(WINDOWS / folder, own / folder)
    shared = own / "shared"
    shared.mkdir()
    for f in LINUX.glob("*.py"):
        if f.name not in NOT_SHARED:
            shutil.copy(f, shared)
    shutil.copytree(LINUX / "ui", shared / "ui", ignore=shutil.ignore_patterns("tray"))
    (shared / "lang").mkdir()
    for f in (ROOT / "src/colleo/lang").glob("*.json"):
        shutil.copy(f, shared / "lang")


def main(out, version, cache):
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise SystemExit("the version is not three numbers")
    cache.mkdir(parents=True, exist_ok=True)
    if out.exists():
        raise SystemExit(f"{out} is there already")
    name = f"electron-v{ELECTRON}-win32-x64.zip"
    url = f"https://github.com/electron/electron/releases/download/v{ELECTRON}/{name}"
    with zipfile.ZipFile(fetch(url, ELECTRON_SHA256, cache / name)) as z:
        z.extractall(out)
    (out / "resources/default_app.asar").unlink(missing_ok=True)
    (out / "LICENSE").rename(out / "LICENSE.electron.txt")
    for f in (out / "locales").iterdir():  # Chromium's own words, which Colleo never shows
        if f.name != "en-US.pak":
            f.unlink()
    app(out / "resources/app", version)
    modules = cache / "node_modules"
    shutil.rmtree(modules, ignore_errors=True)
    for tool, (number, digest) in TOOLS.items():
        file = fetch(
            f"https://registry.npmjs.org/{tool}/-/{tool}-{number}.tgz", digest, cache / f"{tool}-{number}.tgz", "sha512"
        )
        with tarfile.open(file) as t:
            t.extractall(modules / f".{tool}", filter="data")
        (modules / f".{tool}/package").rename(modules / tool)
    plain = out / "electron.exe"
    plain.write_bytes(fuses(plain.read_bytes()))
    script = cache / "brand.mjs"
    shutil.copy(Path(__file__).with_name("brand.mjs"), script)
    subprocess.run(
        ["node", str(script), str(plain), str(WINDOWS / "shell/icon.ico"), version, str(out / "Colleo.exe")], check=True
    )
    plain.unlink()
    print(f"{out}: {sum(f.stat().st_size for f in out.rglob('*') if f.is_file()) / 1e6:.0f} MB")


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3] if len(sys.argv) > 3 else sys.argv[1] + ".cache"))
