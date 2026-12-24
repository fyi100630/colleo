"""What leaves this computer, and to whom, in words (app/Sources/ColleoCore/Disclosure.swift)."""

import models

VOICE_STAYS = "; your voice stays on this Mac"
HINT = "Private mode sends only the windows of one app you pick."
COMPANY = {models.CHATGPT: "OpenAI", models.AGY: "Google", models.HOSTED: "Colleo and OpenRouter"}


def people(names, w):
    """ "OpenAI", "OpenAI and Google", "OpenRouter, Google and OpenAI"."""
    if len(names) < 2:
        return "".join(names)
    return w("{0} and {1}", ", ".join(names[:-1]), names[-1])


def first_run(names, voice_local, memory, w):
    """The first-run screen's sentence, with what memory sends."""
    out = [
        w("Colleo reads your screen, your voice and the text of the app you are using on this Mac only, while it is running.")
        if not names else
        w("Colleo sends your screen and the text of the app you are using to {0}, while it is running. Your voice stays on this Mac.", people(names, w))
        if voice_local else
        w("Colleo sends your screen, your voice and the text of the app you are using to {0}, while it is running.", people(names, w))
    ]  # fmt: skip
    if memory and names:
        out.append(w("Memory is on: your requests also carry a short list of your recent tasks and stated preferences, kept only on this Mac in ~/.colleo."))  # fmt: skip
    elif memory:
        out.append(w("Memory is on: your recent tasks and stated preferences stay on this Mac in ~/.colleo."))
    return ("" if w.code.startswith(("zh", "ja")) else " ").join(out)


def indicator(private, app, names, active, voice_local, w):
    """What is sent and to whom; while idle, that it is shared only when you ask."""
    who, stays = people(names, w), w(VOICE_STAYS) if voice_local else ""
    if private:
        if not app:
            return w("Private mode: pick an app to share in Settings")
        if not names:
            return w("Private: only {0}, and it stays on this Mac", app)
        if active:
            return w("Private: sending only {0} to {1}{2}", app, who, stays)
        return w("Private: {0} only, shared with {1} when you ask{2}", app, who, stays)
    if not names:
        return w("Your screen, voice and app text stay on this Mac")
    if voice_local:
        text = "Sending your screen and app text to {0}{1}"
        return w(text if active else "Shared with {0} when you ask: your screen and app text{1}", who, stays)
    text = "Sending your screen, voice and app text to {0}"
    return w(text if active else "Shared with {0} when you ask: your screen, voice and app text", who)


def notes(name, w):
    """Per-app notes: who gets them, None when the model runs here."""
    if not name:
        return w("Notes for one app stay on this Mac: the model you picked runs here.")
    return w("Notes for one app go to {0} with requests while that app is the one Colleo works in or the one in front.", name)  # fmt: skip
