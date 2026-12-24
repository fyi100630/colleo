"""The programs behind the app: the brain, the client, the microphone, a voice.

Nothing here draws. The client and the brain are the package's own (AppRun
starts both); sound goes through PulseAudio's or PipeWire's `parec` and
`pacat`, spoken replies through Speech Dispatcher.
"""

import array
import base64
import contextlib
import json
import math
import os
import re
import secrets
import shutil
import socket
import subprocess
import threading
import urllib.request
from pathlib import Path

RATE = 24000
CHUNK = RATE * 2 // 25  # 40 ms of 16-bit mono
START_S = 30
HERE = Path(__file__).resolve().parent


def launcher():
    """AppRun of the package, or what COLLEO_APPRUN names (a checkout: scripts/linux-app.sh)."""
    return os.environ.get("COLLEO_APPRUN") or str(HERE.parent / "AppRun")


def inherited(name):
    """A key in the user's shell is not one they gave this app."""
    return name.upper().endswith("_API_KEY") or name.startswith("COLLEO_OWNER_")


def child_env(base, keys, token, extra=()):
    env = {k: v for k, v in base.items() if not inherited(k)}
    env.update({k: v for k, v in keys.items() if v})
    env.update(extra)
    env["COLLEO_APP_KEYS"] = ",".join(sorted(k for k, v in keys.items() if v))
    env["COLLEO_OWNER_TOKEN"] = token
    env["COLLEO_EXIT_WITH_APP"] = "1"  # it ends when its stdin closes, so with this app, however that ends
    env["PYTHONUNBUFFERED"] = "1"
    return env


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def listening(port):
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


def explain(tail):
    """The end of the brain's log as one sentence, its own words when it has some."""
    if "No module named" in tail:
        return "Colleo's built-in brain is damaged. Install the package again."
    errors = [x for x in tail.splitlines() if x.lower().startswith(("error", "colleo:"))]
    return "The brain did not start. " + (errors[-1] if errors else "Its log is in " + str(log_path()))


def log_path():
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local") / "Colleo" / "brain.log"
    return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "colleo" / "brain.log"


class Brain:
    """The brain this app starts: its own port, its own token, its own keys."""

    def __init__(self, run=launcher):
        self.run = run
        self.token = secrets.token_hex(32)
        self.process = None
        self.what = None
        self.port = free_port()  # one address for all of this app's brains: the token counts only there
        self._lock = threading.Lock()

    @property
    def url(self):
        return f"ws://127.0.0.1:{self.port}/v1/session"

    def ensure(self, spec, options, extra, keys):
        """Running with exactly this. Returns "" or why not. Blocks; call it on a thread."""
        with self._lock:
            what = (spec, tuple(options), tuple(sorted(extra.items())), tuple(sorted(keys.items())))
            if self.process and self.process.poll() is None and what == self.what:
                return ""
            self._stop()
            self.what = what
            path = log_path()
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            with contextlib.suppress(OSError):  # none yet, or Windows keeps it while another program reads it
                os.replace(path, path.with_suffix(".1.log"))
            argv = [
                self.run(),
                "brain",
                "--port",
                str(self.port),
                "--only-named-hosted",
                "--app-provider",
                spec,
                *options,
            ]
            with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as log:
                try:
                    self.process = subprocess.Popen(
                        argv,
                        stdin=subprocess.PIPE,
                        stdout=log,
                        stderr=log,
                        env=child_env(os.environ, keys, self.token, extra),
                    )
                except OSError as e:
                    return f"Could not start the brain: {e.strerror}"
            process = self.process
            for _ in range(START_S * 10):
                if listening(self.port):
                    return ""
                try:
                    process.wait(0.1)
                    break
                except subprocess.TimeoutExpired:
                    pass
            tail = path.read_text(encoding="utf-8", errors="replace")[-4000:]
            for key in keys.values():
                tail = tail.replace(key, "…") if key else tail
            self._stop()
            return explain(tail)

    def stop(self):
        with self._lock:
            self._stop()

    def stop_soon(self):
        """Ends the brain that runs now, without waiting. One that `ensure` starts after this stays."""
        old, self.what = self.process, None

        def end():
            with self._lock:
                if self.process is old:
                    self._stop()

        threading.Thread(target=end, daemon=True).start()

    def _stop(self):
        p, self.process = self.process, None
        if p and p.poll() is None:
            p.stdin.close()
            try:
                p.wait(3)
            except subprocess.TimeoutExpired:
                p.terminate()
                try:
                    p.wait(3)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait()


class Client:
    """`colleo-linux app`: JSON lines both ways. `heard` and `gone` are called on a thread."""

    def __init__(self, brain, shortcuts, heard, gone, run=launcher, more=()):
        env = {k: v for k, v in os.environ.items() if not inherited(k)}
        # The proof goes only to the brain this app started.
        env["COLLEO_OWNER_TOKEN"] = brain.token
        env["COLLEO_OWNER_BRAIN"] = brain.url
        argv = [run(), "client", "app", *more]
        for name, keys in shortcuts:
            argv += [f"--{name}", keys]
        self.process = subprocess.Popen(
            argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env
        )
        self._write = threading.Lock()
        self.errors = b""
        threading.Thread(target=self._read, args=(heard, gone), daemon=True).start()
        threading.Thread(target=self._drain, daemon=True).start()

    def _drain(self):
        for line in self.process.stderr:
            self.errors = (self.errors + line)[-2000:]

    def _read(self, heard, gone):
        for line in self.process.stdout:
            try:
                heard(json.loads(line))
            except ValueError:
                continue
        self.process.wait()
        gone(self.errors.decode("utf-8", "replace").strip().splitlines()[-1:] or [""])

    def send(self, op):
        try:
            with self._write:
                self.process.stdin.write(json.dumps(op).encode() + b"\n")
                self.process.stdin.flush()
        except (OSError, ValueError):
            pass  # it ended; `gone` says so

    def close(self):
        """End of input ends the session, releases what it holds and stops capture."""
        try:
            self.process.stdin.close()
            self.process.wait(3)
        except (OSError, subprocess.TimeoutExpired):
            self.process.kill()


# Parts of the desktop that say "active" as apps do; /proc cuts names after 15 characters.
# The last one asks about shortcuts; without its "-" it would be GNOME's Settings.
DESKTOP = ("gnome-shell", "mutter-x11-fram", "xdg-desktop-por", "gsd-", "ibus-", "gnome-control-center-")


def process_name(pid, proc=Path("/proc")):
    """The program's name, whole where /proc's own is cut."""
    name = (proc / str(pid) / "comm").read_text().strip()
    if len(name) == 15:
        whole = os.path.basename((proc / str(pid) / "cmdline").read_bytes().split(b"\0")[0].decode("utf-8", "replace"))
        if whole.startswith(name):
            return whole
    return name


def apps(run=launcher):
    """The running apps: [{"name", "pid", "active"}]."""
    try:
        out = subprocess.run([run(), "client", "apps"], capture_output=True, timeout=5).stdout
        return json.loads(out)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return []


def level(pcm):
    """How loud, 0 to 1, on the scale the Mac app's waveform uses."""
    samples = array.array("h", pcm[: len(pcm) & ~1])
    if not samples:
        return 0.0
    rms = math.sqrt(sum(s * s for s in samples) / len(samples)) / 32768
    return min(1.0, max(0.0, (20 * math.log10(rms + 1e-9) + 50) / 45))


def microphones():
    """[{id, name}] of the connected microphones, without the ones that record what plays."""
    try:
        out = subprocess.run(["pactl", "-f", "json", "list", "sources"], capture_output=True, timeout=3).stdout
        return [
            {"id": s["name"], "name": s.get("description") or s["name"]}
            for s in json.loads(out)
            if not s["name"].endswith(".monitor")
        ]
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired):
        return []


class Microphone:
    """24 kHz PCM16 mono in 40 ms pieces, while it is open."""

    def __init__(self, source, call, heard, failed):
        argv = ["parec", "--raw", "--format=s16le", f"--rate={RATE}", "--channels=1", "--latency-msec=40",
                "--client-name=Colleo"]  # fmt: skip
        argv += [f"--device={source}"] if source else []
        # In a call the reply comes out of the speakers: PulseAudio takes it out of the recording.
        argv += ["--property=media.role=phone", "--property=filter.want=echo-cancel"] if call else []
        self.open = True
        self.process = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        threading.Thread(target=self._read, args=(heard, failed), daemon=True).start()

    def _read(self, heard, failed):
        got = False
        while pcm := self.process.stdout.read(CHUNK):
            got = True
            if self.open:
                heard(pcm)
        if self.open and not got:
            failed()

    def close(self):
        self.open = False
        self.process.terminate()
        self.process.wait()


class Speaker:
    """Plays the voice of a Live model as it arrives."""

    def __init__(self):
        self.process = None
        self._lock = threading.Lock()

    def play(self, pcm):
        with self._lock:
            if self.process is None or self.process.poll() is not None:
                argv = ["pacat", "--playback", "--raw", "--format=s16le", f"--rate={RATE}", "--channels=1",
                        "--latency-msec=60", "--client-name=Colleo", "--property=media.role=phone"]  # fmt: skip
                try:
                    self.process = subprocess.Popen(argv, stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
                except OSError:
                    return
            try:
                self.process.stdin.write(pcm)
                self.process.stdin.flush()
            except OSError:
                self.process = None

    def stop(self):
        with self._lock:
            p, self.process = self.process, None
            if p:
                p.kill()
                p.wait()


class Voice:
    """Reads replies aloud: Speech Dispatcher, or OpenAI's voice when the user chose it."""

    def __init__(self, speaker):
        self.speaker = speaker
        self.turn = 0

    def say(self, text, language="", key=""):
        text = re.sub(r"[`*_#]+", "", text).strip()[:4000]
        if not text:
            return
        self.turn += 1
        if key:
            threading.Thread(target=self._openai, args=(text, key, self.turn), daemon=True).start()
        elif shutil.which("spd-say"):
            lang = ["-l", language.split("-")[0]] if language else []
            subprocess.Popen(["spd-say", "-N", "Colleo", *lang, "--", text], stderr=subprocess.DEVNULL)

    def _openai(self, text, key, turn):
        body = {"model": "gpt-4o-mini-tts", "input": text, "voice": "alloy", "response_format": "pcm"}
        request = urllib.request.Request(
            "https://api.openai.com/v1/audio/speech",
            json.dumps(body).encode(),
            {"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=20) as r:
                while (pcm := r.read(CHUNK * 2)) and turn == self.turn:
                    self.speaker.play(pcm)
        except OSError:
            self.say(text)  # the computer's own voice instead

    def stop(self):
        self.turn += 1
        self.speaker.stop()
        if shutil.which("spd-say"):
            subprocess.Popen(["spd-say", "-C"], stderr=subprocess.DEVNULL)


class SpeechModels:
    """`colleo speech-model`: which ones are here, and one download at a time."""

    def __init__(self, changed, run=launcher):
        self.changed, self.run = changed, run
        self.states = {}
        self.working = None
        self.process = None

    def _tool(self, *args):
        return subprocess.Popen(
            [self.run(), "speech-model", *args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
        )

    def refresh(self):
        def read():
            for line in self._tool("status").stdout:
                name, _, state = line.strip().partition(" ")
                if state in ("ready", "missing") and name != self.working:
                    self.states[name] = state
            self.changed(None)

        threading.Thread(target=read, daemon=True).start()

    def install(self, name):
        if self.working:
            return
        self.working, self.states[name] = name, 0
        self.process = self._tool("install", name)

        def read(p):
            last = ""
            for line in p.stdout:
                last = line.strip() or last
                if m := re.fullmatch(r"progress (\d(?:\.\d+)?)", last):
                    self.states[name] = max(float(m[1]), self.states[name])
                    self.changed(None)
            ok = p.wait() == 0 and last == "ready"
            cancelled, self.working = self.working is None, None
            self.states[name] = "ready" if ok else "missing" if cancelled else "failed: " + last.removeprefix("error ")
            self.changed(name if ok else None)

        threading.Thread(target=read, args=(self.process,), daemon=True).start()

    def cancel(self):
        self.working = None
        self.process.terminate()

    def remove(self, name):
        self._tool("remove", name).wait()
        self.states[name] = "missing"
        self.changed(None)


def b64(pcm):
    return base64.b64encode(pcm).decode()
