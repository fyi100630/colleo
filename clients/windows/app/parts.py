"""Where a part of the app works differently on Windows. The parts themselves
are the Ubuntu app's (clients/linux/app); this replaces what reaches the
system. Imported before anything else of the app."""

import os
import queue
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
# Beside this file in the package, in the repository otherwise. This folder comes first: its `desktop.py` counts.
SHARED = next(p for p in (HERE / "shared", HERE.parents[1] / "linux/app") if p.is_dir())
for folder in map(str, (SHARED, HERE)):
    if folder in sys.path:
        sys.path.remove(folder)
    sys.path.insert(0, folder)

import computer  # noqa: E402
import desktop  # noqa: E402
import models  # noqa: E402
import plans  # noqa: E402
import store  # noqa: E402
import win32  # noqa: E402
import words  # noqa: E402

computer.__dict__["DESKTOP"] = ()


def launcher():
    """The client, which also starts the brain's Python (clients/windows/src/run.rs)."""
    return os.environ.get("COLLEO_APPRUN") or str(HERE.parents[3] / "bin" / "colleo-windows.exe")


computer.launcher = launcher
for thing in (computer.Brain.__init__, computer.Client.__init__, computer.SpeechModels.__init__, computer.apps):
    thing.__defaults__ = tuple(launcher if getattr(d, "__name__", "") == "launcher" else d for d in thing.__defaults__)


import voices  # noqa: E402 - it takes the launcher from `computer` as it is loaded

# ---- words: where the Ubuntu app names something Ubuntu has

for code, pairs in {
    "en": (("in your keyring", "in Windows' Credential Manager"), ("on Ubuntu", "on Windows")),
    "zh-Hant": (("你的鑰匙圈", " Windows 認證管理員"), ("鑰匙圈", " Windows 認證管理員"), ("Ubuntu 版", "Windows 版")),
}.items():
    words.COMPUTER[code] = (*pairs, *words.COMPUTER[code])


# ---- the coding tools

plans.INSTALLERS = {
    "claude": "https://claude.ai/install.ps1",
    "codex": "https://chatgpt.com/codex/install.ps1",
    "antigravity": "https://antigravity.google/cli/install.ps1",
}
# What a program needs on Windows to run at all and to open the user's browser. No secret, and no key.
SHOWS = ("SystemRoot", "SystemDrive", "ComSpec", "PATHEXT", "APPDATA", "LOCALAPPDATA", "ProgramData", "ProgramFiles", "TEMP", "TMP", "USERPROFILE")  # fmt: skip


def end_tree(process):
    """The tool and what it started."""
    root = os.environ.get("SystemRoot", r"C:\Windows")
    subprocess.run([rf"{root}\System32\taskkill.exe", "/T", "/F", "/PID", str(process.pid)], capture_output=True)


class SignIn(plans.SignIn):
    """`plans.SignIn` where a pipe can only be read, not asked whether it has something."""

    def __init__(self, cli, page, done, limit=plans.SIGN_IN_S, launch=None):
        self.cli, self.page, self.done, self.limit = cli, page, done, limit
        self.stopped = False
        exe, env = launch
        self.process = subprocess.Popen(
            [exe, "login"],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            env={**env, **{k: os.environ[k] for k in SHOWS if k in os.environ}}, cwd=str(Path.home()),
        )  # fmt: skip
        self.heard = queue.Queue()
        threading.Thread(target=self._listen, daemon=True).start()
        threading.Thread(target=self._read, daemon=True).start()

    def _listen(self):
        for line in self.process.stdout:
            self.heard.put(line)
        self.heard.put(b"")

    def _read(self):
        end, told = time.monotonic() + self.limit, False
        while (left := end - time.monotonic()) > 0:
            try:
                line = self.heard.get(timeout=min(left, 0.5))
            except queue.Empty:
                if self.process.poll() is not None:
                    break  # a browser it opened may hold the pipe
                continue
            if not line:
                break
            if not told and (url := plans.sign_in_page(self.cli, line.decode("utf-8", "replace"))):
                told = True
                self.page(url)
        try:
            self.process.wait(max(0, end - time.monotonic()))
            late = False
        except subprocess.TimeoutExpired:
            late = not self.stopped
        self.cancel()
        self.done(self.process.wait(), late)

    def cancel(self):
        self.stopped = True
        if self.process.poll() is None:
            end_tree(self.process)


def setup_script(cli):
    """Installs what is missing with its maker's installer, then signs in: all of it in a window the user can read."""
    name, link, program = plans.TOOLS[cli], plans.INSTALLERS[cli], plans.BINARY[cli]
    return f"""# Written by Colleo. It installs {name} with its maker's installer, then opens its own sign-in.
$ErrorActionPreference = 'Stop'
$Host.UI.RawUI.WindowTitle = 'Colleo: {name}'
function Find-Tool {{
  $env:Path = @("$HOME\\.local\\bin", "$env:LOCALAPPDATA\\agy\\bin", "$env:LOCALAPPDATA\\Programs\\OpenAI\\Codex\\bin", "$env:APPDATA\\npm",
    [Environment]::GetEnvironmentVariable('Path', 'User'), [Environment]::GetEnvironmentVariable('Path', 'Machine')) -join ';'
  [bool](Get-Command {program} -ErrorAction SilentlyContinue)
}}
if (-not (Find-Tool)) {{
  Write-Host "Installing {name} from {link}`n"
  try {{
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $env:CODEX_NON_INTERACTIVE = '1'
    $text = (Invoke-WebRequest -UseBasicParsing -Uri '{link}').Content
    if ($text -is [byte[]]) {{ $text = [Text.Encoding]::UTF8.GetString($text) }}
    & ([scriptblock]::Create($text))
  }} catch {{ Write-Host $_ }}
}}
if (-not (Find-Tool)) {{
  Write-Host "`n{name} could not be installed. Check your internet connection, then press Set up in Colleo again."
  Set-Content -LiteralPath "$PSCommandPath.ended" -Value 1
  [void](Read-Host 'Press Enter to close this window')
  exit 1
}}
Write-Host "`nSigning in to {name}. Finish on the page that opens in your browser.`n"
{plans.LOGIN[cli]}
$ok = $LASTEXITCODE -eq 0
Set-Content -LiteralPath "$PSCommandPath.ended" -Value $LASTEXITCODE
if ($ok) {{ Write-Host "`nDone. You can close this window and go back to Colleo." }}
[void](Read-Host 'Press Enter to close this window')
"""


def _setup_file(cli, folder):
    return Path(folder) / f"set-up-{plans.BINARY[cli]}.ps1"


_setups = {}  # tool -> the window its setup runs in


def set_up_ended(cli, folder):
    """Whether the window is through, with a sign-in or without one, or was closed."""
    window = _setups.get(cli)
    return Path(f"{_setup_file(cli, folder)}.ended").is_file() or (window is not None and window.poll() is not None)


def set_up(cli, folder):
    """Opens a window on the setup of one tool. "" or why not."""
    path = _setup_file(cli, folder)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        Path(f"{path}.ended").unlink(missing_ok=True)
        path.write_text(setup_script(cli), encoding="utf-8-sig")  # PowerShell 5 reads others in the old code page
    except OSError:
        return "Colleo could not write the setup file. Check that your disk has free space."
    try:
        _setups[cli] = desktop.powershell(path, window=True)
    except OSError:
        return "Terminal did not open. Open it once yourself, then try again."
    return ""


models.memory = lambda: win32.memory()  # noqa: PLW0108 - looked up when it is asked
models.SPEECH = [
    ("windows", "Windows Speech", "Built in", "Part of Windows. The languages you installed speech for, no key. The others hear better."),
    *models.SPEECH,
]  # fmt: skip
models.suggested_speech = lambda: "whisper:small" if models.memory() < 15 << 30 else "parakeet:v3"

os.environ.setdefault("COLLEO_WEBKIT", os.environ.get("COLLEO_APP_EXE") or "")  # Colleo Browser is the same program

# Only Linux has a screen of Colleo's own to work on. Here Background is what it is on the Mac.
store.DEFAULTS["backgroundOn"], store.CHOICES["backgroundOn"] = "app", ("app",)

plans.LOGIN = {"claude": "claude auth login", "codex": "codex login", "antigravity": "agy login"}
plans.SignIn, plans.setup_script, plans.set_up, plans.set_up_ended = SignIn, setup_script, set_up, set_up_ended


# ---- sound, which the shell plays and records (shell/sound.js)


class Speaker:
    """Plays the voice of a Live model as it arrives."""

    def __init__(self, shell):
        self.shell = shell

    def play(self, pcm):
        self.shell.sound("play", computer.b64(pcm))

    def stop(self):
        self.shell.sound("hush")


class Microphone:
    """24 kHz PCM16 mono in 40 ms pieces, while it is open."""

    count = 0

    def __init__(self, shell, source, call, heard, failed):
        Microphone.count += 1
        self.id, self.shell, self.heard, self.failed = Microphone.count, shell, heard, failed
        shell.mic = self
        shell.sound("micOn", self.id, source or "", bool(call))

    def take(self, what):
        if what.get("id") != self.id:
            return  # of one that is closed
        if what["e"] == "pcm":
            self.heard(computer.base64.b64decode(what["pcm"]))
        else:
            self.failed()

    def close(self):
        if self.shell.mic is self:
            self.shell.mic = None
            self.shell.sound("micOff")


class Speech:
    """The computer's own voices, one line after the other. `then` when one is over."""

    def __init__(self, shell):
        self.shell, self.waiting, self.count = shell, {}, 0
        self.voices = []  # [(name, language)]

    def say(self, text, voice="", language="", pitch=1.0, then=lambda: None):
        self.count += 1
        self.waiting[self.count] = then
        self.shell.sound("speak", self.count, text, voice, language, pitch)

    def over(self, n):
        if then := self.waiting.pop(n, None):
            then()

    def stop(self):
        self.waiting.clear()
        self.shell.sound("unspeak")


class Voice(computer.Voice):
    """Reads replies aloud: a voice of Windows, or OpenAI's when the user chose it."""

    def __init__(self, speaker, speech):
        super().__init__(speaker)
        self.speech = speech

    def say(self, text, language="", key=""):
        text = re.sub(r"[`*_#]+", "", text).strip()[:4000]
        if not text:
            return
        self.turn += 1
        if key:
            threading.Thread(target=self._openai, args=(text, key, self.turn), daemon=True).start()
        else:
            self.speech.say(text, language=language)

    def stop(self):
        self.turn += 1
        self.speaker.stop()
        self.speech.stop()


class ColleagueVoices:
    """`speaking(who, text)`: who is heard now, or None (voices.ColleagueVoices)."""

    PITCHES = (1.0, 0.85, 1.15, 0.94, 1.07)

    def __init__(self, speech, speaking):
        self.speech, self.speaking = speech, speaking
        self.lines, self.round = [], 0

    @property
    def busy(self):
        return bool(self.lines)

    def known(self):
        return self.speech.voices

    def say(self, text, who, voice, seat, own):
        text = re.sub(r"[`*_#]+", "", text).strip()[:4000]
        if text:
            self.lines.append((text, who, voice, seat, own))
            if len(self.lines) == 1:
                self._next()

    def _next(self):
        if not self.lines:
            return self.speaking(None, "")
        turn, (text, who, voice, seat, own) = self.round, self.lines[0]
        language = voices.language_of(text, own)
        v = voices.pick(language, voice, seat, self.known()) or ("", language)

        def over():
            if turn == self.round:
                self.lines.pop(0)
                self._next()

        self.speaking(who, text)
        return self.speech.say(text, v[0], v[1], self.PITCHES[seat % 5], over)

    def stop(self):
        if not self.lines:
            return
        self.round += 1
        self.lines = []
        self.speech.stop()
        self.speaking(None, "")
