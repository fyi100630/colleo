"""What the companion says when something goes wrong (app/Sources/ColleoCore/CompanionNotice.swift):
a plain line for the label, and the full reason with the next step for the answer card."""

LIMIT = 40  # characters on the label
SHORT = {
    "timeout": "Took too long, so I stopped", "stuck": "Stuck on the same step, so I stopped",
    "max_turns": "Ran out of steps before finishing", "unverified": "Done, but I could not confirm it",
    "instant": "That command did not run", "insert": "Insert did not run", "agent_acting": "Another agent is acting",
    "acting_lock": "Cannot create the acting lock", "audio": "I could not hear that",
    "audio_busy": "I could not hear that", "audio_empty": "I could not hear that",
    "capture_start": "Screen capture stopped",
}  # fmt: skip
# How a model fails: words in the message, the plain line, and what to do next.
MODEL = [
    (("401", "403", "api key", "unauthorized"), "The model refused the key", "Re-enter the key in Settings > Models."),
    (("429", "quota", "rate limit"), "The model is busy or out of quota", "Wait a minute or pick another model."),
    (("timed out", "took longer", "timeout"), "The model took too long", "Try again, or pick a faster model."),
    (("connect", "network", "offline"), "Could not reach the model", "Check your connection or proxy, then try again."),
]  # fmt: skip
KNOWN = [s for *_, s in MODEL] + [
    "Re-enter the key", "Wait a minute", "Try again in a minute", "Check your connection",
]  # fmt: skip
WHY_LIVE = " Live streams your voice to its model."


def fit(text, limit=LIMIT):
    """`text` on one line of at most `limit` characters: whole words, then "…"."""
    one = " ".join(text.split())
    if len(one) <= limit:
        return one
    cut = one[:limit].rpartition(" ")[0] or one[: limit - 1]
    return cut.rstrip(",;:-") + "…"


def model_problem(text):
    low = text.lower()
    return next(((short, step) for words, short, step in MODEL if any(w in low for w in words)), None)


def error(code, message):
    """(the label, the card) for an `error` event."""
    text = message.strip()
    short = text
    if not text or len(text) > LIMIT:
        short = SHORT.get(code) or (model_problem(text) or ["That did not work"])[0]
    full = text or short
    problem = None if code in SHORT else model_problem(full)
    if problem and not any(k in full for k in KNOWN):
        full += (" " if full.endswith(".") else ". ") + problem[1]
    return short, full


def reconnecting(why, attempt, total):
    why = f" ({why.strip()})" if why.strip() else ""
    return (
        "Lost the brain. Reconnecting",
        f"Colleo lost its connection to the brain{why}. It is reconnecting by itself (try {attempt} of {total}). "
        "Nothing runs until it is back.",
    )


BACK = (
    "Back online",
    "Colleo is connected to the brain again. A task that was running when the connection dropped was stopped; "
    "ask again to run it.",
)


NO_PICTURE = "Colleo got no picture of your screen. Show the window you want it to see, then ask again."


def capture(why, one_app):
    """What to do about a screen that cannot be sent, from the client's reason."""
    if "user_screen" in why:
        return "This app is on your own screen. Move it to another one." if one_app else "All screens are kept for you."
    if "NoTargetWindow" in why or "capture stopped" in why:
        return "Show the shared app's window"
    if "password" in why or "Accessibility" in why:
        return why
    return "Screen capture failed. Try reconnecting."


# What the client says when it cannot begin: words in it, and what the user can do.
START = [
    ("running instances", "More than one {0} is open. Click the one you mean, then try again."),
    ("--private", "{0} is not open. Open it, then try again."),
    ("cancelled the portal", "Colleo sees nothing until you choose what to share and press Share. Try again when you are ready."),
    ("remote interaction", "Your desktop did not let Colleo use the mouse and keyboard. Try again and turn on “Allow Remote Interaction” in its dialog, then press Share."),
    ("started no stream", "Nothing was picked to share. Try again: click the window or screen in your desktop's dialog, then press Share."),
    ("whole screen was picked", "Only {0} is shared in this mode. Try again and pick its window."),
    ("needs a way to stop", "This desktop gives Colleo no shortcut that stops it, so it does not act. Dry run and Guide still work, and so does everything in an X11 session."),
    ("portal", "The desktop did not share the screen. Try again; if it stays like this, log out and in."),
    ("pipewire", "The desktop did not share the screen. Try again; if it stays like this, log out and in."),
]  # fmt: skip


ADD_STOP_KEY = (
    "Colleo has no shortcut that stops it yet, so it does not act. In Settings > General, under Permissions, "
    "press Allow next to Stop shortcut. Dry run and Guide work without it."
)


def start(why, app, can_add_stop_key=False):
    """(the sentence, its parts) for the client's reason, or None: then the reason itself is shown."""
    if can_add_stop_key and "needs a way to stop" in why:
        return ADD_STOP_KEY, app
    return next(((text, app) for words, text in START if words in why), None)


def gave_up(why, tries):
    why = f" ({why.strip()})" if why.strip() else ""
    return (
        "Can't reach the brain",
        f"Colleo could not reach the brain after {tries} tries{why}. "
        "Check Settings > Brain, or ask again to try once more.",
    )


def live_refused(model, voice_local):
    """Live stays off while the voice stays on this computer. Says which setting keeps it off."""
    if model:
        full = (
            "To use Live, in Settings > Voice choose Cloud for Speech recognition and turn off Voice stays on this Mac."
            if voice_local
            else f"To use Live, choose Cloud instead of {model} in Settings > Voice > Speech recognition."
        )
        return fit(f"{model} is picked: Live is off"), full + WHY_LIVE
    if voice_local:
        full = "To use Live, turn off Voice stays on this Mac in Settings > Voice."
        return "Voice stays on this Mac: Live is off", full + WHY_LIVE
    return (
        "The brain keeps voice local: Live is off",
        "To use Live, start the brain with a cloud --stt, or set stt in ~/.config/colleo/config.toml. "
        "If you just changed Settings > Voice, try again in a moment.",
    )
