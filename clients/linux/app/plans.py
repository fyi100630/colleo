"""The coding tools on this computer, their sign-ins and plans, and API keys.

As the Mac app does it (app/Sources: AgentAccounts, ChatGPTPlan, AntigravityPlan,
ToolSetup, KeyCheck). A tool is run only when nobody else could have replaced it,
with a trimmed environment that has no key in it. Colleo never opens a tool's own
sign-in file: it asks the tool, and keeps one word of the answer.

Everything here blocks; call it on a thread.
"""

import json
import os
import re
import select
import shlex
import shutil
import signal
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from ink import brain_module

TOOLS = {"claude": "Claude Code", "codex": "Codex", "antigravity": "AGY"}
BINARY = {"claude": "claude", "codex": "codex", "antigravity": "agy"}
INSTALLERS = {
    "claude": "https://claude.ai/install.sh",
    "codex": "https://chatgpt.com/codex/install.sh",
    "antigravity": "https://antigravity.google/cli/install.sh",
}
# As the brain runs agy (providers/antigravity.py): its sign-in then goes to a file of its own, where a
# colleague finds it too. The browser is opened by a script that has the session bus again.
NO_KEYRING = "unix:path=/dev/null"
OPENER = Path(__file__).resolve().parent / "open"
LOGIN = {
    "claude": "claude auth login",
    "codex": "codex login",
    "antigravity": f"""env COLLEO_BUS="${{DBUS_SESSION_BUS_ADDRESS:-}}" DBUS_SESSION_BUS_ADDRESS={NO_KEYRING} PATH={shlex.quote(str(OPENER))}:"$PATH" agy login""",
}
PAGES = {"codex": ("auth.openai.com",), "antigravity": ("accounts.google.com", "antigravity.google")}
SIGN_IN_S = 180
FINDS = {
    "unchecked": ("Checking for the Codex CLI", "Checking for the Antigravity CLI (agy)"),
    "missing": (
        "Codex CLI not found. Install it, then run codex login in Terminal.",
        "Antigravity CLI (agy) not found. Install it, then run agy login in Terminal.",
    ),
    "signed-in": ("Codex CLI found, signed in with ChatGPT.", "Antigravity CLI found, signed in."),
    "api-key-only": (
        "Codex is signed in with an API key, not a ChatGPT plan. Sign in with ChatGPT to use the plan.",
        "",
    ),
    "signed-out": (
        "Codex CLI found but not signed in. Sign in with ChatGPT to use the plan.",
        "Antigravity CLI found but not signed in. Sign in to use your Antigravity plan.",
    ),
    "unknown": (
        "Codex CLI found; could not tell if it is signed in.",
        "Antigravity CLI found; could not verify sign-in status.",
    ),
}
FINDS["timed-out"] = FINDS["unknown"]


def summary(cli, state):
    return FINDS[state or "unchecked"][cli == "antigravity"]


def accounts():
    """{"codex": "signed-in", …} from each tool's own status command."""
    try:
        return brain_module("accounts").detect()
    except Exception:  # noqa: BLE001 - whatever a tool does, it only counts as not found
        return dict.fromkeys(TOOLS, "missing")


def _launch(cli):
    """(program, environment) of a tool that may be run, or None."""
    a = brain_module("accounts")
    tool = next(c for c in a.CLIS if c.id == cli)
    exe = a.find(tool)
    if not exe:
        return None
    module = brain_module("providers.antigravity") if cli == "antigravity" else a.chatgpt
    return exe, module.child_env(exe)


def sign_in_page(cli, output):
    """The maker's own sign-in page in what its tool printed; no other address counts."""
    for word in re.split(r"[\s\"'<>]+", output):
        if not word.startswith("https://"):
            continue
        try:
            url = urlsplit(word.rstrip(".,;)"))
            if url.hostname in PAGES[cli] and url.username is None and url.port is None:
                return url.geturl()
        except ValueError:
            pass
    return None


class SignIn:
    """`codex login` or `agy login`: `page(url)` when it prints its page, `done(code, timed_out)` at the end."""

    def __init__(self, cli, page, done, limit=SIGN_IN_S, launch=None):
        self.cli, self.page, self.done, self.limit = cli, page, done, limit
        self.stopped = False
        exe, env = launch
        env = {**env, **{k: os.environ[k] for k in SHOWS if k in os.environ}}
        if cli == "antigravity":
            env.update(COLLEO_BUS=env.get("DBUS_SESSION_BUS_ADDRESS", ""), DBUS_SESSION_BUS_ADDRESS=NO_KEYRING)
            env["PATH"] = f"{OPENER}:{env['PATH']}"
        self.process = subprocess.Popen(
            [exe, "login"],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            env=env,
            cwd=str(Path.home()), start_new_session=True,
        )  # fmt: skip
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        end, seen, told, out = time.monotonic() + self.limit, b"", False, self.process.stdout.fileno()
        while (left := end - time.monotonic()) > 0:
            if not select.select([out], [], [], min(left, 0.5))[0]:
                if self.process.poll() is not None:
                    break  # a browser it opened may hold the pipe
                continue
            chunk = os.read(out, 4096)
            seen = (seen + chunk)[-8192:]
            # Only whole lines: half an address is another address.
            whole = seen if not chunk else seen[: seen.rfind(b"\n") + 1]
            url = None if told else sign_in_page(self.cli, whole.decode("utf-8", "replace"))
            if url:
                told = True
                self.page(url)
            if not chunk:
                break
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
            try:
                os.killpg(self.process.pid, signal.SIGTERM)
                self.process.wait(2)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    os.killpg(self.process.pid, signal.SIGKILL)
                except OSError:
                    pass


# What a program needs on Linux to open the user's browser. Not a secret, and not a key.
SHOWS = ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "XDG_RUNTIME_DIR", "XDG_CURRENT_DESKTOP", "DBUS_SESSION_BUS_ADDRESS", "XDG_DATA_DIRS")  # fmt: skip


def sign_in(cli, page, done):
    """A running SignIn, or None when the tool is not here."""
    launch = _launch(cli)
    if not launch:
        return None
    try:
        return SignIn(cli, page, done, launch=launch)
    except OSError:
        return None


def failure(cli, code, late, cancelled, after):
    """Why a sign-in did not work, as (sentence, argument); None when it did."""
    codex = cli == "codex"
    if after == "signed-in":
        return None
    if cancelled:
        return ("Sign-in cancelled.",)
    if late:
        return ("Sign-in took longer than 3 minutes, so it stopped. Try again.",)
    if codex and after == "api-key-only":
        return ('Codex is still signed in with an API key. Pick "Sign in with ChatGPT" on the page.',)
    if code:
        name = "Codex" if codex else "Antigravity"
        return (name + " could not finish signing in (exit {0}). Try again.", code)
    if codex:
        return ("Codex did not report a ChatGPT sign-in. Try again.",)
    return ("Antigravity did not report an active sign-in. Try again.",)


def quota():
    """What is left of the Antigravity plan: {"5h": 0.8, "weekly": 0.4}, or None."""
    launch = _launch("antigravity")
    if not launch:
        return None
    out = brain_module("accounts").run_status(
        [launch[0], "usage", "--output-format", "json"], launch[1], str(Path.home()), 12
    )
    left = brain_module("providers.antigravity").parse_usage_json(out[1]) if out and out[0] == 0 else None
    return left and {"5h": left.gemini_5h, "weekly": left.gemini_weekly}


# ---- setting a tool up


def setup_script(cli):
    """Installs what is missing with its maker's installer, then signs in: all of it in a window the user can read."""
    name, link, program = TOOLS[cli], INSTALLERS[cli], BINARY[cli]
    return f"""#!/bin/bash
# Written by Colleo. It installs {name} with its maker's installer, then opens its own sign-in.
shopt -s nullglob
ended() {{ printf %s "$1" > "$0.ended"; }}
trap 'exit 1' HUP TERM
trap '[ -e "$0.ended" ] || ended 1' EXIT
for d in "$HOME/.local/bin" /usr/local/bin "$HOME"/.nvm/versions/node/*/bin; do PATH="$d:$PATH"; done
wait_here() {{ read -rsn1 -p "Press a key to close this window."; echo; }}
clear
if ! command -v {program} >/dev/null 2>&1; then
  printf 'Installing {name} from {link}\\n\\n'
  installer=$(mktemp) && {{ curl -fsSL "{link}" -o "$installer" || wget -qO "$installer" "{link}"; }} && /bin/bash "$installer" </dev/null
  rm -f "$installer"
  hash -r
fi
if ! command -v {program} >/dev/null 2>&1; then
  printf '\\n{name} could not be installed. Check your internet connection, then press Set up in Colleo again.\\n'
  wait_here
  exit 1
fi
printf '\\nSigning in to {name}. Finish on the page that opens in your browser.\\n\\n'
if {LOGIN[cli]}; then
  ended 0
  printf '\\nDone. You can close this window and go back to Colleo.\\n'
else
  ended 1
fi
wait_here
"""


TERMINALS = (("x-terminal-emulator", "-e"), ("ptyxis", "--"), ("kgx", "-e"), ("gnome-terminal", "--"),
             ("konsole", "-e"), ("xfce4-terminal", "-x"), ("xterm", "-e"))  # fmt: skip


def open_terminal(path):
    """True when a terminal window runs the script."""
    env = {k: v for k, v in os.environ.items() if not k.upper().endswith("_API_KEY") and not k.startswith("COLLEO_")}
    for program, flag in TERMINALS:
        if shutil.which(program):
            try:
                subprocess.Popen([program, flag, "/bin/bash", str(path)], env=env, start_new_session=True)
                return True
            except OSError:
                pass
    return False


def _setup_file(cli, folder):
    return Path(folder) / f"set-up-{BINARY[cli]}.sh"


def set_up_ended(cli, folder):
    """Whether the terminal is through, with a sign-in or without one."""
    return Path(f"{_setup_file(cli, folder)}.ended").is_file()


def set_up(cli, folder):
    """Opens a terminal on the setup of one tool. "" or why not."""
    path = _setup_file(cli, folder)
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        path.unlink(missing_ok=True)
        Path(f"{path}.ended").unlink(missing_ok=True)
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o700), "w") as f:
            f.write(setup_script(cli))
    except OSError:
        return "Colleo could not write the setup file. Check that your disk has free space."
    return "" if open_terminal(path) else "Terminal did not open. Open it once yourself, then try again."


# ---- API keys

BEARER = lambda k: {"Authorization": "Bearer " + k}  # noqa: E731
# vendor: (address, what to ask for to check a key). Kept in step with KeyCheck.swift.
ROUTES = {
    "openai": ("https://api.openai.com/v1", "/models"),
    "anthropic": ("https://api.anthropic.com/v1", "/models"),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta", "/models"),
    "openrouter": ("https://openrouter.ai/api/v1", "/key"),
    "deepseek": ("https://api.deepseek.com", "/models"),
    "groq": ("https://api.groq.com/openai/v1", "/models"),
    "mistral": ("https://api.mistral.ai/v1", "/models"),
    "xai": ("https://api.x.ai/v1", "/models"),
    "qwen": ("https://dashscope-intl.aliyuncs.com/compatible-mode/v1", "/models"),
    "moonshot": ("https://api.moonshot.ai/v1", "/models"),
    "zai": ("https://api.z.ai/api/paas/v4", "/models"),
    "together": ("https://api.together.xyz/v1", "/models"),
    "fireworks": ("https://api.fireworks.ai/inference/v1", "/models"),
    "cerebras": ("https://api.cerebras.ai/v1", "/models"),
    "vercel": ("https://ai-gateway.vercel.sh/v1", "/credits"),  # its model list needs no key
}
VERDICTS = {
    "valid": "Key checked and saved in your keyring.",
    "limited": "Key accepted and saved, but the company says it is over its limit or out of credit.",
    "refused": "The company refused this key. Check it and paste it again.",
    "unreachable": "Could not check the key (no connection?). Save it anyway, or try again.",
    "notVerified": "Saved in your keyring, not verified: your custom base URL could not confirm the key.",
}
SAVES = ("valid", "limited", "notVerified")


class _Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_):
        return None  # a key goes to the address we name and nowhere else


def _headers(vendor, key):
    if vendor == "anthropic":
        return {"x-api-key": key, "anthropic-version": "2023-06-01"}
    return {"x-goog-api-key": key} if vendor == "gemini" else BEARER(key)


def base_url(vendor, env=os.environ):
    return (env.get(f"COLLEO_{vendor.upper()}_BASE_URL") or "").strip().rstrip("/")


def allowed(url, env=os.environ):
    """What the brain would send a key to as well (config.py)."""
    try:
        u = urlsplit(url)
        host = (u.hostname or "").rstrip(".")
        if not host or u.username is not None or u.password is not None or "@" in u.netloc:
            return False
    except ValueError:
        return False
    local = host == "localhost" or host == "::1" or re.fullmatch(r"127(\.\d{1,3}){3}", host)
    return u.scheme == "https" or (
        u.scheme == "http" and bool(local or env.get("COLLEO_ALLOW_CLEARTEXT_BASE_URL") == "1")
    )


def _get(url, headers):
    """(status or None, body)"""
    request = urllib.request.Request(url, headers={"User-Agent": "Colleo", **headers})
    try:
        with urllib.request.build_opener(_Stay).open(request, timeout=10) as r:
            return r.status, r.read(8 << 20)
    except urllib.error.HTTPError as e:
        return e.code, b""
    except (OSError, ValueError):
        return None, b""


def verdict(status, custom):
    if status is not None and 200 <= status < 300:
        return "valid"
    if status in (401, 403) or (status == 400 and not custom):  # Gemini answers 400 to a wrong key
        return "refused"
    if status in (402, 429):
        return "limited"
    return "notVerified" if custom else "unreachable"


def check_key(vendor, key, env=os.environ, get=_get):
    base, path = ROUTES[vendor]
    own = base_url(vendor, env)
    custom = bool(own) and own != base
    if custom and not allowed(own, env):
        return "notVerified"
    return verdict(get((own if custom else base) + path, _headers(vendor, key))[0], custom)


def models_of(vendor, key, env=os.environ, get=_get):
    """The service's own list of models, or None."""
    base = base_url(vendor, env) or ROUTES[vendor][0]
    if not allowed(base, env):
        return None
    status, body = get(base + "/models", _headers(vendor, key))
    try:
        return json.loads(body) if status == 200 else None
    except ValueError:
        return None


def ollama(env=os.environ):
    """The names of the models Ollama has on this computer; [] when it does not run here."""
    base = base_url("ollama", env) or "http://127.0.0.1:11434/v1"
    if urlsplit(base).hostname not in ("127.0.0.1", "localhost", "::1"):
        return []
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _Stay)
        with opener.open(base + "/models", timeout=1) as r:
            return [m["id"] for m in json.load(r)["data"] if isinstance(m.get("id"), str)]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return []
