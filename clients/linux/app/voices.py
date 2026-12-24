"""The team's ears and voices, on this computer.

`Hearing` turns recorded speech into text with the downloaded model.
`ColleagueVoices` says one line after another, each in the voice of whoever
says it (ColleagueVoice.swift).
"""

import json
import re
import shutil
import subprocess
import threading
from pathlib import Path

import computer

REST_S = 300  # the model leaves the memory when nobody talked for so long


class Hearing:
    """`done` is called on a thread, with "" when nothing was heard or it failed."""

    def __init__(self, run=computer.launcher):
        self.run = run
        self.process, self.what = None, None
        self.waiting = {}
        self.count = 0
        self.rest = None
        self._lock = threading.Lock()

    def hear(self, pcm, model, language, done):
        with self._lock:
            if self.process is None or self.process.poll() is not None or self.what != (model, language):
                self._stop()
                self.what = (model, language)
                script = str(Path(__file__).with_name("hear.py"))
                self.process = subprocess.Popen(
                    [self.run(), "script", script, model, language], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
                )  # fmt: skip
                threading.Thread(target=self._read, args=(self.process,), daemon=True).start()
            self.count += 1
            self.waiting[self.count] = (self.process, done)
            line = json.dumps({"id": self.count, "pcm": computer.b64(pcm)}) + "\n"
            if self.rest:
                self.rest.cancel()
            self.rest = threading.Timer(REST_S, self.stop)
            self.rest.daemon = True
            self.rest.start()
            try:
                self.process.stdin.write(line)
                self.process.stdin.flush()
            except OSError:
                pass  # it ended: _read tells everyone who waits

    def _read(self, process):
        for line in process.stdout:
            try:
                m = json.loads(line)
            except ValueError:
                continue
            _, done = self.waiting.pop(m["id"], (None, None))
            if done:
                done(m["text"])
        for ident, (p, done) in list(self.waiting.items()):
            if p is process and self.waiting.pop(ident, None):
                done("")

    def stop(self):
        with self._lock:
            self._stop()

    def _stop(self):
        if self.process:
            try:
                self.process.stdin.close()
            except OSError:
                pass
            self.process.terminate()
            threading.Thread(target=self.process.wait, daemon=True).start()
            self.process = None


# Which language a text is in, by its letters; Latin ones by their small words.
SCRIPTS = (
    ("ja", r"[\u3040-\u30ff]"), ("ko", r"[\uac00-\ud7af]"), ("zh", r"[\u4e00-\u9fff]"), ("ru", r"[\u0400-\u04ff]"),
    ("ar", r"[\u0600-\u06ff]"), ("he", r"[\u0590-\u05ff]"), ("el", r"[\u0370-\u03ff]"), ("hi", r"[\u0900-\u097f]"),
    ("th", r"[\u0e00-\u0e7f]"),
)  # fmt: skip
SMALL = {
    "en": "the and is are to of you it that this for with we have not", "de": "der die das und ist nicht ich wir mit ein eine zu auf",
    "fr": "le la les et est pas je nous avec un une des pour que", "es": "el la los y es no con una para que por se lo",
    "it": "il la gli e è non con una per che di sono", "pt": "o a os e é não com uma para que do da",
    "nl": "de het een en is niet ik wij met van voor dat",
}  # fmt: skip


def language_of(text, own):
    """`own`: the app's language, for a text that says too little."""
    for code, letters in SCRIPTS:
        if re.search(letters, text):
            return code
    said = set(re.findall(r"[^\W\d_]+", text.lower()))
    score = {code: len(said & set(words.split())) for code, words in SMALL.items()}
    own = own.split("-")[0]
    best = max(score, key=lambda c: (score[c], c == own, c == "en"))
    if score[best]:
        return best
    return own if own in SMALL or own not in dict(SCRIPTS) else "en"


CODES = {"zh": ("cmn", "zh"), "nb": ("nb", "no")}  # what the synthesizers call them
VARIANTS = ("Andy", "Annie", "Steph", "Michael", "Linda", "Denis", "belinda", "Mario")
PITCHES = (0, -8, 8, -3, 4)


def installed():
    """[(name, language)] of Speech Dispatcher's voices, without most of eSpeak's hundred variants of each."""
    try:
        out = subprocess.run(["spd-say", "-L"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.TimeoutExpired):
        return []
    rows = [re.split(r"\s{2,}", line.strip()) for line in out.splitlines()[1:]]
    voices = [(r[0], r[1]) for r in rows if len(r) >= 2]
    return [v for v in voices if "+" not in v[0] or v[0].rpartition("+")[2] in VARIANTS]


def fits(voice, language):
    code = voice[1].lower().split("-")[0]
    return code in CODES.get(language, (language,))


def pick(language, picked, seat, voices):
    """The picked voice when it speaks the language of the text, else one of that language by the seat."""
    pool = sorted(v for v in voices if fits(v, language))
    chosen = next((v for v in pool if v[0] == picked), None)
    return chosen or (pool[seat % len(pool)] if pool else None)


class ColleagueVoices:
    """`speaking(who, text)` is called on a thread: who is heard now, or None."""

    def __init__(self, speaking, list_=installed):
        self.speaking, self.list = speaking, list_
        self.lines = []
        self.process = None
        self.round = 0
        self.voices = None
        self._lock = threading.Lock()

    @property
    def busy(self):
        return bool(self.lines)

    def known(self):
        if self.voices is None:
            self.voices = self.list()
        return self.voices

    def say(self, text, who, voice, seat, own):
        text = re.sub(r"[`*_#]+", "", text).strip()[:4000]
        if not text or not shutil.which("spd-say"):
            return
        with self._lock:
            self.lines.append((text, who, voice, seat, own))
            if len(self.lines) == 1:
                threading.Thread(target=self._talk, args=(self.round,), daemon=True).start()

    def _talk(self, turn):
        while True:
            with self._lock:
                if turn != self.round:
                    return
                text, who, voice, seat, own = self.lines[0]
            language = language_of(text, own)
            v = pick(language, voice, seat, self.known())
            argv = ["spd-say", "-w", "-N", "Colleo team", "-p", str(PITCHES[seat % 5])]
            argv += ["-l", v[1], "-y", v[0]] if v else ["-l", language]
            self.speaking(who, text)
            with self._lock:
                if turn != self.round:
                    return
                self.process = subprocess.Popen([*argv, "--", text], stderr=subprocess.DEVNULL)
            self.process.wait()
            with self._lock:
                if turn != self.round:
                    return
                self.lines.pop(0)
                if self.lines:
                    continue
            return self.speaking(None, "")

    def stop(self):
        with self._lock:
            if not self.lines:
                return
            self.round += 1
            self.lines = []
            if self.process and self.process.poll() is None:
                self.process.kill()
                threading.Thread(target=self.process.wait, daemon=True).start()
        subprocess.Popen(["spd-say", "-C"], stderr=subprocess.DEVNULL)
        self.speaking(None, "")
