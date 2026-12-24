"""The app's words in the person's language, as in the Mac app (app/Sources/ColleoCore/Words.swift).

The code is written in English; a sentence is looked up when it is shown. The
lists are the Mac app's own (`src/colleo/lang/<code>.json`, English to
translation, `{0}` for a part that changes), so both say the same thing. Where
such a sentence says "Mac", this one says "computer".
"""

import json
import locale
import os
import re
import time
from pathlib import Path

NAMES = [
    ("en", "English"), ("zh-Hant", "繁體中文"), ("zh-Hans", "简体中文"), ("ja", "日本語"), ("ko", "한국어"),
    ("es", "Español"), ("pt-BR", "Português (Brasil)"), ("fr", "Français"), ("de", "Deutsch"), ("it", "Italiano"),
    ("nl", "Nederlands"), ("sv", "Svenska"), ("da", "Dansk"), ("nb", "Norsk"), ("fi", "Suomi"), ("pl", "Polski"),
    ("cs", "Čeština"), ("hu", "Magyar"), ("ro", "Română"), ("el", "Ελληνικά"), ("tr", "Türkçe"), ("ru", "Русский"),
    ("uk", "Українська"), ("ar", "العربية"), ("he", "עברית"), ("fa", "فارسی"), ("hi", "हिन्दी"), ("bn", "বাংলা"),
    ("id", "Bahasa Indonesia"), ("ms", "Bahasa Melayu"), ("vi", "Tiếng Việt"), ("th", "ไทย"), ("fil", "Filipino"),
]  # fmt: skip
RIGHT_TO_LEFT = ("ar", "he", "fa")
# What the Mac app calls the computer it runs on. Other languages say "PC",
# which bends like "Mac" does.
COMPUTER = {
    "en": (("this Mac", "this computer"), ("your Mac", "your computer"), ("the Mac", "the computer"), ("Mac", "computer")),
    "zh-Hant": (("這台 Mac ", "這台電腦"), ("這台 Mac", "這台電腦"), ("你的 Mac ", "你的電腦"), ("你的 Mac", "你的電腦"), (" Mac ", "電腦"), (" Mac", "電腦"), ("Mac ", "電腦"), ("Mac", "電腦")),
    "zh-Hans": (("这台 Mac ", "这台电脑"), ("这台 Mac", "这台电脑"), ("你的 Mac ", "你的电脑"), ("你的 Mac", "你的电脑"), (" Mac ", "电脑"), (" Mac", "电脑"), ("Mac ", "电脑"), ("Mac", "电脑")),
}  # fmt: skip


def computer(code):
    return COMPUTER.get(code, (("Mac", "PC"),))


def for_team_page(script, code):
    """The phone app's script for this computer: in the app's language, and saying what it runs on."""
    look = "function tr(text) {"
    if look not in script:
        return script
    script = script.replace(look, "function trMac(text) {", 1)
    return (
        script
        + f"""
function tr(text) {{
  const out = trMac(text);
  return typeof out === "string" ? {json.dumps(computer(code))}.reduce((t, [mac, own]) => t.replaceAll(mac, own), out) : out;
}}
"""
    ).replace('"use strict";', f'"use strict";\nlocalStorage.lang = {json.dumps(code)};', 1)


def pick(chosen, preferred, have):
    """The person's choice when there is a list for it, or the first of the system's languages that has one."""
    for want in [*filter(None, [chosen]), *preferred]:
        w = want.replace("_", "-").split(".")[0].lower()
        two = w.split("-")[0]
        if two == "zh":
            code = "zh-Hant" if any(x in w for x in ("hant", "tw", "hk", "mo")) else "zh-Hans"
        else:
            code = {"no": "nb", "nn": "nb", "iw": "he", "in": "id", "tl": "fil", "pt": "pt-BR"}.get(two, two)
        if code == "en" or code in have:
            return code
    return "en"


def system_languages(env=os.environ):
    out = [x for x in env.get("LANGUAGE", "").split(":") if x]
    out += [env[k] for k in ("LC_ALL", "LC_MESSAGES", "LANG") if env.get(k)]
    try:
        out.append(locale.getlocale()[0] or "")
    except ValueError:
        pass
    return [x for x in out if x and x not in ("C", "POSIX") and not x.startswith("C.")]


class Words:
    def __init__(self, code="en", folders=()):
        """`folders`: where `<code>.json` lists are; a later folder adds to the earlier ones."""
        self.code = code
        self.exact = {}
        for folder in folders if code != "en" else ():
            try:
                self.exact.update(json.loads((Path(folder) / f"{code}.json").read_text(encoding="utf-8")))
            except (OSError, ValueError):
                pass
        self._patterns, self._seen = [], {}
        for english, own in self.exact.items():
            if "{0}" not in english:
                continue
            # A pattern needs words of its own, or it would catch text that somebody else wrote.
            parts = re.split(r"\{\d\}", english)
            letters = sum(c.isalpha() for c in "".join(parts))
            if letters >= 2:
                pattern = "(.+?)".join(map(re.escape, parts[:-1])) + ("(.+)" if parts[-1] else "(.*)")
                self._patterns.append((parts, re.compile(pattern + re.escape(parts[-1]), re.S), own, letters < 8))
        self._patterns.sort(key=lambda p: (-len("".join(p[0])), "".join(p[0])))

    def here(self, text):
        for mac, own in computer(self.code):
            text = text.replace(mac, own)
        return text

    def known(self, text):
        """A fixed sentence of Colleo's own in the user's language; text a model wrote stays as it is."""
        return self.here(self.exact[text]) if text in self.exact else text

    def look(self, text):
        """The translation, still naming the Mac; None when there is none."""
        core = text.strip(" ")
        if self.code == "en" or not core:
            return None
        if core not in self._seen:
            if len(self._seen) > 2000:
                self._seen.clear()
            self._seen[core] = self._look(core)
        out = self._seen[core]
        return out and text.replace(core, out, 1)

    def _look(self, text):
        if text in self.exact:
            return self.exact[text]
        # "Included in your plan · 580 MB": each side on its own.
        if " · " in text and self._whole(text) is None:
            return " · ".join(self._whole(x) or x for x in text.split(" · "))
        # "Works with: Codex": a label and its value.
        label, colon, value = text.partition(": ")
        if colon and label in self.exact and self._whole(text) is None and self._pieces(text) is None:
            gap = "：" if self.code.startswith(("zh", "ja")) else ": "
            return self.exact[label] + gap + (self._whole(value) or self._pieces(value) or value)
        return self._whole(text) or self._pieces(text) or self._whole(text, loose=True)

    def _whole(self, text, loose=False):
        """`loose`: a part that changes may hold more than one sentence, such as an error a tool reported."""
        if text in self.exact:
            return self.exact[text]
        if len(text) > 600:
            return None
        for _, pattern, own, short in self._patterns:
            if not (m := pattern.fullmatch(text)):
                continue
            parts = m.groups()
            if short and any(len(p.split()) > 3 for p in parts):
                continue  # "Use {0}" is for "Use Parakeet v3", not for a sentence that somebody wrote
            if not loose and any(". " in p or " · " in p for p in parts):
                continue
            return re.sub(
                r"\{(\d)\}",
                lambda n, p=parts: self.exact.get(p[int(n[1])], p[int(n[1])]) if int(n[1]) < len(p) else "",
                own,
            )
        return None

    def _pieces(self, text):
        """Sentences that the code put together: each one translated, or all of it stays in English,
        so that nobody reads half of what they agree to."""
        ends = [m.end() for m in re.finditer(r"[.?!:](?= )", text)]
        if not ends or len(ends) > 12:
            return None
        out, at = [], 0
        while at < len(text):
            for end in [len(text)] * bool(at) + [e for e in reversed(ends) if e > at]:
                if made := self._whole(text[at:end]):
                    out.append(made)
                    at = end + 1
                    break
            else:
                return None
        return ("" if self.code.startswith(("zh", "ja")) else " ").join(out)

    def __call__(self, text, *parts):
        """`text` in the person's language, its `{0}`, `{1}` filled with `parts`."""
        out = self.exact.get(text, text) if parts else (self.look(text) or text)
        out = self.here(out)
        return re.sub(r"\{(\d)\}", lambda n: str(parts[int(n[1])]) if int(n[1]) < len(parts) else n[0], out)

    def day(self, when):
        """A day without its year, "30 Dec"."""
        t = time.localtime(when)
        if self.code in ("zh-Hant", "zh-Hans", "ja"):
            return f"{t.tm_mon}月{t.tm_mday}日"
        if self.code == "ko":
            return f"{t.tm_mon}월 {t.tm_mday}일"
        return f"{t.tm_mday} {time.strftime('%b', t)}"

    def table(self):
        """English to what is shown, for the pages. Only sentences that change."""
        return {k: self.here(v) for k, v in self.exact.items()}
