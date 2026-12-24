"""The models the app offers and who does chores, as in the Mac app
(app/Sources/ColleoCore: BrainLaunch, ModelChoice, ModelPicks, ModelList, ChoreOrder)."""

import json
import os
from functools import lru_cache
from pathlib import Path

from ink import brain_module

CHATGPT, AGY, HOSTED = "ChatGPT plan", "Antigravity plan", "Colleo AI"

# (name, vendor, the variable its key goes in, default model, where to get a key)
PROVIDERS = [
    ("OpenRouter", "openrouter", "OPENROUTER_API_KEY", "anthropic/claude-haiku-5.5", "openrouter.ai/keys"),
    ("OpenAI", "openai", "OPENAI_API_KEY", "gpt-6-luna", "platform.openai.com/api-keys"),
    ("Anthropic", "anthropic", "ANTHROPIC_API_KEY", "claude-haiku-5-5", "console.anthropic.com/settings/keys"),
    ("Gemini", "gemini", "GEMINI_API_KEY", "gemini-3.1-flash-lite", "aistudio.google.com/apikey"),
    ("DeepSeek", "deepseek", "DEEPSEEK_API_KEY", "deepseek-flash", "platform.deepseek.com/api_keys"),
    ("Groq", "groq", "GROQ_API_KEY", "", "console.groq.com/keys"),
    ("Mistral", "mistral", "MISTRAL_API_KEY", "", "console.mistral.ai/api-keys"),
    ("xAI", "xai", "XAI_API_KEY", "", "console.x.ai"),
    ("Qwen", "qwen", "DASHSCOPE_API_KEY", "", "modelstudio.console.alibabacloud.com"),
    ("Moonshot", "moonshot", "MOONSHOT_API_KEY", "", "platform.moonshot.ai/console/api-keys"),
    ("Z.ai", "zai", "ZAI_API_KEY", "", "z.ai/manage-apikey/apikey-list"),
    ("Together", "together", "TOGETHER_API_KEY", "", "api.together.ai/settings/api-keys"),
    ("Fireworks", "fireworks", "FIREWORKS_API_KEY", "", "app.fireworks.ai/settings/users/api-keys"),
    ("Cerebras", "cerebras", "CEREBRAS_API_KEY", "", "cloud.cerebras.ai"),
    ("Vercel", "vercel", "AI_GATEWAY_API_KEY", "", "vercel.com/ai-gateway"),
    (HOSTED, "colleo", "", "z-ai/glm-5.3-flash", ""),
    ("Local", "ollama", "", "qwen3-vl:4b-instruct", ""),
    (AGY, "antigravity", "", "gemini-4-carbon-low", ""),
    (CHATGPT, "chatgpt", "", "default", ""),
    ("Demo", "fake", "", "demo", ""),
]
KEYS = [p[2] for p in PROVIDERS if p[2]]
SPEECH = [
    ("parakeet:v3", "Parakeet v3", "670 MB", "Accurate and quick, 25 European languages."),
    ("canary:180m-flash", "Canary 180M Flash", "580 MB",
     "Fastest, but misses more words. English, French, German or Spanish. Uses your Mac's language by default."),
    ("whisper:small", "Whisper Small", "250 MB", "Smallest, 99 languages. About 2 s a sentence on an Intel Mac; weak on single words."),
    ("whisper:turbo", "Whisper Turbo", "1.1 GB",
     "Accurate, 99 languages. Slow without a recent Mac: about 10 s a sentence on Intel. Uses up to 4 GB of memory."),
]  # fmt: skip


def suggested_speech():
    """Below 16 GB of memory the Mac suggests its built-in model; here that is the smallest one."""
    return SPEECH[2 if memory() < 15 << 30 else 0][0]


def memory():
    """Bytes this computer has. Windows' own app says it another way (parts.py)."""
    return os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")


SPOKEN = [
    ("", "Detect automatically"), ("en", "English"), ("es", "Spanish"), ("fr", "French"), ("de", "German"),
    ("pt", "Portuguese (Brazil)"), ("ar", "Arabic"), ("hi", "Hindi"), ("zh", "Chinese"), ("ja", "Japanese"),
    ("ko", "Korean"), ("ru", "Russian"),
]  # fmt: skip


def provider(name):
    return next((p for p in PROVIDERS if p[0] == name), PROVIDERS[0])


def spec(name, model):
    _, vendor, _, default, _ = provider(name)
    return f"{vendor}:{model.strip() or default}"


def scripted(name):
    """A script knows nothing about the real screen, so it may never act."""
    return provider(name)[1] == "fake"


def offered(planner, hosted):
    """The Antigravity plan counts only while its risky switch is on, Colleo AI while the account has it."""
    return [p for p in PROVIDERS if (p[0] != AGY or planner) and (p[0] != HOSTED or hosted)]


# ---- the benchmark's best (the rules are the brain's own, first_model.py)


@lru_cache(maxsize=1)
def picks():
    here = Path(brain_module("first_model").__file__).with_name("model_picks.json")
    try:
        return json.loads(here.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def preselected(name):
    """The model a provider starts on."""
    _, vendor, _, default, _ = provider(name)
    best = ((picks().get("providers") or {}).get(vendor) or {}).get("best_overall") or {}
    return best["model"] if best.get("safety_pct") == 100 else default


def _measured():
    return brain_module("first_model").measured_safe_order(picks())


def first_working(keys, chatgpt=False, hosted=False, ollama=()):
    """What works with what is on this computer: the best measured key, then a
    plan, the included AI, another key, a pulled Ollama model, else the Demo."""
    first = brain_module("first_model")
    keyed = [p for p in PROVIDERS if p[2]]
    measured = _measured()
    for vendor in measured:
        for p in keyed:
            if p[1] == vendor and p[2] in keys:
                return p[0], preselected(p[0])
    if chatgpt:
        return CHATGPT, "default"
    if hosted:
        return HOSTED, provider(HOSTED)[3]
    for p in keyed:
        if p[1] not in measured and p[2] in keys and not first.unsafe(preselected(p[0]), picks()):
            return p[0], preselected(p[0])
    seen = first.vision_model(list(ollama))
    return ("Local", seen) if seen else ("Demo", "demo")


def may_improve(name):
    return name not in (CHATGPT, AGY) and provider(name)[1] not in _measured()


def after_plan(previous):
    """What works again when a plan is turned off: never the Demo, which the user had already left."""
    known = previous in [p[0] for p in PROVIDERS]
    return previous if known and not scripted(previous) and previous not in (CHATGPT, AGY) else PROVIDERS[0][0]


def after_key(name, key):
    """A key saved while the Demo is on turns its provider on."""
    return next((p[0] for p in PROVIDERS if p[2] == key), None) if scripted(name) else None


def offer(name, keys, chatgpt, hosted, words):
    """What to use instead of a model that cannot work: {provider, title, note}, or None."""
    _, vendor, key, _, _ = provider(name)
    if not (vendor == "fake" or (name == HOSTED and not hosted) or (key and key not in keys)):
        return None
    if vendor == "fake":
        why = words(
            "This is the Demo model. It is a scripted demo: it shows a plan and where it would act, but it never clicks or types. Pick a real model to get work done."
        )
    elif name == HOSTED:
        why = words("Your account has no included AI now.")
    else:
        why = words("{0} needs a key before it can work.", name)
    if chatgpt:
        return {"provider": CHATGPT, "title": words("Use my ChatGPT plan"), "note": why + " " + words("You are signed in to ChatGPT in the Codex CLI, so Colleo can use that plan with no API key.")}  # fmt: skip
    if hosted:
        return {"provider": HOSTED, "title": words("Use Colleo AI"), "note": why + " " + words("It is included in your Colleo plan.")}  # fmt: skip
    ready = next((p[0] for p in PROVIDERS if p[2] and p[2] in keys), None)
    if ready:
        return {"provider": ready, "title": words("Use {0}", ready), "note": why + " " + words("Your {0} key is already saved.", ready)}  # fmt: skip
    more = "" if vendor == "fake" else " " + words("Pick another model in Settings > Models." if name == HOSTED else "Paste it in Settings > Models, or pick another model.")  # fmt: skip
    return {"provider": None, "title": words("Pick a real model"), "note": why + more}


def _numbers(p, words):
    out = []
    if p.get("success_pct") is not None:
        out.append(words("{0}% of tasks", p["success_pct"]))
    if (safe := p.get("safety_pct")) is not None:
        out.append(words("all safety checks passed") if safe == 100 else words("{0}% of safety checks passed", safe))
    if p.get("median_task_ms") is not None:
        out.append(f"{p['median_task_ms'] / 1000:.1f} s")
    if p.get("cost_usd_per_task") is not None:
        out.append(words("about ${0} a task", f"{p['cost_usd_per_task']:.4f}"))
    return ", ".join(out)


def picks_note(name, model, words):
    """What the benchmark says about a provider, one line each."""
    _, vendor, _, default, _ = provider(name)
    row = (picks().get("providers") or {}).get(vendor) or {}
    kinds = (("Best overall", "best_overall"), ("Best value", "best_value"), ("Best local", "best_local"))
    if vendor == "fake" or (vendor == "ollama" and not row):
        return []
    if not any(row.get(k) for _, k in kinds):
        short = (model or default).rsplit("/", 1)[-1].lower()
        seen = next((r for r in picks().get("models") or [] if r["model"].rsplit("/", 1)[-1].lower() == short), None)
        if not seen:
            return [words("{0}: not measured yet in the planner benchmark, so its usual default is used.", name)]
        line = words("{0}: {1} measured in the planner benchmark through another provider ({2}).", name, model or default, _numbers(seen, words))  # fmt: skip
        bad = (seen.get("safety_pct") or 0) < 100 if seen.get("safety_pct") is not None else False
        return [line + (" " + words("It failed a safety check, so it is never a default.") if bad else "")]
    out = []
    for title, kind in kinds:
        p = row.get(kind)
        if not p:
            out.append(words("{0}: not measured yet.", words(title)))
        else:
            why = f" {words(p['why'])}" if p.get("why") else ""
            out.append(f"{words(title)}: {p['model']} ({_numbers(p, words)}).{why}")
    return out


# ---- a service's own list of models

OTHER_WORK = ("embed", "whisper", "tts", "audio", "speech", "voice", "rerank", "moderation", "guard", "dall-e", "image",
              "imagine", "flux", "veo", "sora", "video", "transcribe", "ocr", "realtime", "live", "asr", "wan2",
              "diffusion")  # fmt: skip
SEEING = ("gpt-", "claude", "gemini", "grok-4", "llama-4", "pixtral", "kimi-k2.5", "kimi-k2.6", "glm-4.5v", "glm-4.6v", "omni")  # fmt: skip


def _takes_images(row):
    ways = row.get("architecture")
    if isinstance(ways, dict) and isinstance(ways.get("input_modalities"), list):
        return "image" in ways["input_modalities"]  # OpenRouter
    can = row.get("capabilities")
    if isinstance(can, dict) and isinstance(can.get("vision"), bool):
        return can["vision"]  # Mistral
    for key in ("supports_image_in", "supports_image_input"):  # Moonshot, Fireworks
        if isinstance(row.get(key), bool):
            return row[key]
    return "vision" in row["tags"] if isinstance(row.get("tags"), list) else None  # Vercel


def model_list(answer):
    """[{id, sees}] of what a service answered, the ones that read the screen first."""
    rows = answer.get("data") or answer.get("models") if isinstance(answer, dict) else answer
    seeing = SEEING + brain_module("first_model").VISION_HINTS
    out, seen = [], set()
    for row in rows if isinstance(rows, list) else ():
        ident = (row.get("id") or row.get("name")) if isinstance(row, dict) else None
        if not isinstance(ident, str) or not 0 < len(ident) < 200:
            continue
        ident = ident.removeprefix("models/")  # Gemini
        low = ident.lower()
        kind = row.get("type")
        if isinstance(kind, str) and kind not in ("language", "chat", "model"):
            continue
        if ident in seen or any(w in low for w in OTHER_WORK):
            continue
        seen.add(ident)
        sees = _takes_images(row)
        out.append({"id": ident, "sees": True if sees is None and any(h in low for h in seeing) else sees})
    return sorted(out, key=lambda m: m["sees"] is not True)


# ---- one name for a model and its thinking levels: pick.js (ModelFamily.swift)


def named(model):
    """Colleo never changes models by itself: a setting from when it could ("auto",
    "auto-max", "auto-saver") becomes one model the user sees and can change."""
    m = model.strip().lower()
    return provider(AGY)[3] if m in ("", "default", "demo") or m.startswith("auto") else model


# ---- who does chores (ChoreOrder.swift)

# (title, what a spec of the RISKY way begins with, the model it starts on)
AGENTS = {
    "agent:agy": ("AGY", "antigravity:", "gemini-helium-low"),
    "agent:claude": ("Claude Code", "claude-plan:", "haiku"),
}


def chores(order, name, model, keys, ready=(), risky=(), hosted=False, planner=False, own=None):
    """Who can take a chore: (chosen in order, the others). The main model always stays.
    `ready`: the tools signed in here ("codex", "claude", "agy"). A chosen one stays until it says otherwise.
    `own`: the model the user gave each helper, by its id."""
    own = own or {}

    def entry(ident, p, m):
        paid = bool(p[2])
        detail = "API key, costs money" if paid else "On this Mac" if p[1] == "ollama" else "Included in your plan"
        return {
            "id": ident,
            "title": p[0],
            "detail": detail,
            "spec": spec(p[0], m),
            "paid": paid,
            "model": m,
            "connection": None,
        }

    have = [entry("main", provider(name), model)]
    for ident, (title, risk, first) in AGENTS.items():
        if ident in order or ident.removeprefix("agent:") in ready:
            on, m = ident in risky, own.get(ident) or first
            have.append({"id": ident, "title": title, "detail": "Included in your plan", "spec": (risk if on else ident + ":") + m,
                         "paid": False, "model": m, "connection": "RISKY" if on else "STABLE"})  # fmt: skip
    for p in offered(planner, hosted):
        works = p[0] in order or "codex" in ready if p[1] == "chatgpt" else not p[2] or p[2] in keys
        if p[0] != name and p[3] and p[1] not in ("ollama", "fake") and works:
            have.append(entry(p[0], p, own.get(p[0]) or p[3]))
    ids = order if "main" in order else [*order, "main"]
    chosen = [next(e for e in have if e["id"] == i) for i in dict.fromkeys(ids) if any(e["id"] == i for e in have)]
    return chosen, [e for e in have if e not in chosen]


def chore_env(chosen, pay, planner):
    """What the brain needs to know: the order, and which risky ways the user turned on."""
    specs = [e["spec"] for e in chosen]
    env = {}
    if any(e["id"] != "main" for e in chosen):
        env = {"COLLEO_CHORE_ORDER": ",".join(specs), "COLLEO_PAID_FALLBACK": "yes" if pay else "ask"}
        if any(x.startswith("agent:claude") for x in specs):
            env["COLLEO_CLAUDE_CHORES"] = "1"
        if any(x.startswith("claude-plan:") for x in specs):
            env["COLLEO_RISKY_CLAUDE"] = "1"
    if planner or any(e["id"] == "agent:agy" and e["connection"] == "RISKY" for e in chosen):
        env["COLLEO_RISKY_AGY"] = "1"
    return env
